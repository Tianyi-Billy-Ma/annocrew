"""The README walkthrough in a real browser, on a running demo (`annocrew demo`, then `annocrew start`).

    pip install playwright && playwright install chromium
    python browser/walkthrough.py [http://localhost:8080]   # or the HTTPS address of deploy/ (self-signed is fine)

An annotator signs in, presses Label All Tasks, submits, moves on, updates an earlier annotation,
reaches the end of the queue and filters by ID; then the manager's agreement page must show the
numbers computed from the manager's own export. Run it on a fresh demo: it changes the data.
"""

import os
import sys
from decimal import ROUND_HALF_UP, Decimal

from playwright.sync_api import expect, sync_playwright

from annocrew.agreement import compute, controls_from_config

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8080'
PROJECT = 1
SUBMIT = 'button[aria-label="Submit current annotation"]'


def sign_in(browser, email):
    page = browser.new_context(viewport={'width': 1400, 'height': 900}, ignore_https_errors=True).new_page()
    finished = []
    page.on('requestfinished', lambda r: finished.append(r.url))
    # Label Studio sets the session cookie again on every response, from the cookie the request carried. The login
    # page's analytics beacon, sent 2 s after it loads, outlives the page: answered after the login, it puts the
    # signed-out cookie back. So sign in only once it has been answered.
    page.goto(f'{BASE}/user/login/')
    if page.evaluate('window.APP_SETTINGS.collect_analytics') and not any('/__lsa/' in u for u in finished):
        page.wait_for_event('requestfinished', lambda r: '/__lsa/' in r.url)
    page.fill('input[name=email]', email)
    page.fill('input[name=password]', 'annocrew-demo')
    page.click('button.login-button')
    page.wait_for_url(lambda url: '/user/login' not in url)
    who = page.request.get(f'{BASE}/api/current-user/whoami')
    assert who.status == 200, (email, who.status, who.text())  # a 401 body also has an "id"
    return page


def is_next_task(r):
    return '/api/dm/actions?id=next_task' in r.url and r.request.method == 'POST'


def is_saved(r):
    return '/api/annotations/' in r.url and r.request.method == 'PATCH'


def annotate(page, choice):
    """Pick `choice`, submit, and return the next-task response that follows."""
    page.locator(f'input[name={choice}]').check()
    with page.expect_response(lambda r: '/annotations' in r.url and r.request.method == 'POST') as saved:
        with page.expect_response(is_next_task) as following:
            page.click(SUBMIT)
    assert saved.value.status == 201, saved.value.text()
    return following.value


def annotator(browser):
    page = sign_in(browser, 'annotator1@example.com')
    me = page.request.get(f'{BASE}/api/current-user/whoami').json()['id']
    page.goto(f'{BASE}/projects/{PROJECT}/data')
    with page.expect_response(is_next_task) as first:
        page.get_by_role('button', name='Label All Tasks').click()
    assert first.value.status == 200, first.value.text()  # was 403 ("No More Tasks Left in Queue")
    first = first.value.json()['id']
    second = annotate(page, 'positive')
    assert second.status == 200, second.text()
    assert second.json()['id'] != first

    # back to the first task: change the answer and update it
    page.get_by_role('button', name='Previous task').click()
    page.locator('input[name=negative]').check()
    page.locator('input[name=positive]').uncheck()
    with page.expect_response(is_saved) as updated:
        page.click('xpath=//button[normalize-space(.)="Update"]')  # its aria-label is "submit"
    assert updated.value.status == 200, updated.value.text()

    # forward again and through to the end of the queue
    page.get_by_role('button', name='Next task').click()
    for _ in range(12):
        response = annotate(page, 'positive')
        if response.status == 404:
            break
        assert response.status == 200, response.text()
    else:
        raise AssertionError('the queue did not end')
    expect(page.get_by_text('No More Tasks Left in Queue')).to_be_visible()

    # the Data Manager: filter by ID
    page.goto(f'{BASE}/projects/{PROJECT}/data')
    page.get_by_role('button', name='Filters', exact=True).click()
    page.get_by_role('button', name='Add Filter').click()
    page.get_by_role('button', name='text data').click()  # the new filter's column: the first data column
    page.get_by_role('option', name='ID', exact=True).click()
    with page.expect_response(lambda r: '/api/tasks?' in r.url and 'interaction=filter' in r.url) as rows:
        page.get_by_role('spinbutton').fill(str(first))
    assert rows.value.status == 200, rows.value.text()
    assert [t['id'] for t in rows.value.json()['tasks']] == [first]
    return me, first


def manager(browser, annotator_id, updated_task):
    page = sign_in(browser, 'manager@example.com')
    expect(page.get_by_text('Team: assign & agreement')).to_be_visible()
    config = page.request.get(f'{BASE}/api/projects/{PROJECT}').json()['label_config']
    export = page.request.get(f'{BASE}/api/projects/{PROJECT}/export?exportType=JSON&download_all_tasks=true').json()
    annotations = sorted((a['id'], t['id'], a['completed_by'], a['result'])
                         for t in export for a in t['annotations'] if not a['was_cancelled'])  # fmt: skip
    mine = [r for _, t, who, r in annotations if t == updated_task and who == annotator_id]
    assert mine and mine[-1][0]['value']['choices'] == ['negative'], mine  # the update is what counts
    report = next(r for r in compute([a[1:] for a in annotations], controls_from_config(config)) if r['control'] == 'sentiment')

    page.goto(f'{BASE}/annocrew/projects/{PROJECT}/agreement/')
    cells = page.locator('xpath=//h2[starts-with(normalize-space(.), "sentiment")]/following-sibling::table[1]//tr[2]/td')
    shown = cells.all_inner_texts()
    for i, key in ((0, 'n_tasks'), (1, 'percent'), (3, 'alpha')):
        value = report['overall'][key]
        want = str(value) if key == 'n_tasks' else str(Decimal(repr(value)).quantize(Decimal('0.001'), ROUND_HALF_UP))
        assert shown[i].split()[0] == want, (key, shown, report['overall'])
    print('agreement shown:', shown)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get('BROWSER_CHANNEL'))  # e.g. "chrome": no download
        try:
            annotator_id, task = annotator(browser)
            manager(browser, annotator_id, task)
        except Exception:
            for i, page in enumerate(pg for c in browser.contexts for pg in c.pages):
                page.screenshot(path=f'walkthrough-failure-{i}.png', full_page=True)
            raise
        finally:
            browser.close()
    print('walkthrough passed')


if __name__ == '__main__':
    main()
