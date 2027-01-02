"""Stage 2: assignment and the manager pages."""

import csv
import io

from tests.fixtures import RESULT, client_for, make_user, world  # noqa: F401


def test_distribute_evenly_and_tops_up(world):
    from annocrew.assignment import distribute
    from annocrew.models import Assignment

    c, _ = make_user('c@example.com', world.project.organization)
    users = [world.a, world.b, c]
    made = distribute(world.project.tasks.all(), users, per_task=2)
    per_task = {t.id: t.annocrew_assignments.count() for t in world.project.tasks.all()}
    assert set(per_task.values()) == {2}
    assert made == 8 - 4  # 4 assignments existed already (t_a, t_b, t_ab x2)
    load = [Assignment.objects.filter(user=u).count() for u in users]
    assert max(load) - min(load) <= 1
    assert distribute(world.project.tasks.all(), users, per_task=2) == 0  # idempotent
    assert distribute(world.project.tasks.all(), users, per_task=9) == 4  # capped at 3 annotators


def test_pages_are_for_managers_only(world):
    a = client_for(world.a, 'session')
    for url in ('/annocrew/', f'/annocrew/projects/{world.project.id}/',
                f'/annocrew/projects/{world.project.id}/agreement/',
                f'/annocrew/projects/{world.project.id}/agreement.csv'):  # fmt: skip
        assert a.get(url).status_code == 403
    assert client_for(world.a, None).get('/annocrew/').status_code == 302  # anonymous: to login


def test_assign_by_hand_and_progress(world):
    m = client_for(world.manager, 'session')
    url = f'/annocrew/projects/{world.project.id}/'
    resp = m.post(url, {'action': 'assign', 'tasks': [world.t_none.id], 'annotators': [world.b.id]})
    assert resp.status_code == 200 and world.t_none.annocrew_assignments.filter(user=world.b).exists()
    assert b'Made 1 assignment.' in resp.content
    m.post(url, {'action': 'unassign', 'tasks': [world.t_none.id], 'annotators': [world.b.id]})
    assert not world.t_none.annocrew_assignments.exists()
    page = m.get(url).content.decode()
    assert 'a@example.com' in page and 'b@example.com' in page


def test_roles_page(world):
    m = client_for(world.manager, 'session')
    m.post('/annocrew/', {'user': world.b.id, 'role': 'manager'})
    from annocrew.models import Manager

    assert Manager.objects.filter(user=world.b).exists()
    b = client_for(world.b, 'token')
    assert b.get(f'/api/tasks/{world.t_a.id}/').status_code == 200  # managers see everything
    m.post('/annocrew/', {'user': world.b.id, 'role': 'annotator'})
    assert not Manager.objects.filter(user=world.b).exists()


def test_agreement_page_and_csv(world):
    from tasks.models import Annotation

    Annotation.objects.create(task=world.t_ab, project=world.project, completed_by=world.b, result=RESULT)
    m = client_for(world.manager, 'session')
    page = m.get(f'/annocrew/projects/{world.project.id}/agreement/').content.decode()
    assert 'sentiment' in page and 'Percent agreement' in page
    resp = m.get(f'/annocrew/projects/{world.project.id}/agreement.csv')
    rows = list(csv.DictReader(io.StringIO(resp.content.decode())))
    pair = next(r for r in rows if r['scope'] == 'pair' and r['metric'] == 'percent')
    assert {pair['annotator_a'], pair['annotator_b']} == {'a@example.com', 'b@example.com'}
    assert pair['value'] == '1.0000' and pair['n'] == '1'
    kappa = next(r for r in rows if r['scope'] == 'pair' and r['metric'] == 'kappa')
    assert kappa['value'] == '' and 'undefined' in kappa['note']  # one shared item: no variance


def test_state_changes_need_a_csrf_token(world):
    """Upstream turns Django's CSRF check off for every view; annocrew's pages turn it back on."""
    from annocrew.models import Manager

    m = client_for(world.manager, 'session')
    m.defaults.pop('HTTP_X_CSRFTOKEN')
    m.handler.enforce_csrf_checks = True
    foreign = {'HTTP_ORIGIN': 'https://evil.example', 'HTTP_REFERER': 'https://evil.example/'}
    resp = m.post('/annocrew/', {'user': world.b.id, 'role': 'manager'}, **foreign)
    assert resp.status_code == 403 and not Manager.objects.filter(user=world.b).exists()
    url = f'/annocrew/projects/{world.project.id}/'
    resp = m.post(url, {'action': 'assign', 'tasks': [world.t_none.id], 'annotators': [world.b.id]}, **foreign)
    assert resp.status_code == 403 and not world.t_none.annocrew_assignments.exists()
    m.get('/annocrew/')  # with the token from the cookie it works
    token = m.cookies['csrftoken'].value
    assert m.post('/annocrew/', {'user': world.b.id, 'role': 'manager'}, HTTP_X_CSRFTOKEN=token).status_code == 302
    assert Manager.objects.filter(user=world.b).exists()


def test_bad_annotations_do_not_break_the_agreement_page(world):
    from tasks.models import Annotation

    bad = [{'from_name': 'sentiment', 'type': 'choices', 'value': None}]
    Annotation.objects.create(task=world.t_ab, project=world.project, completed_by=world.b, result=bad)
    Annotation.objects.filter(id=world.ann_a.id).update(result={'not': 'a list'})  # upstream's save() refuses it
    m = client_for(world.manager, 'session')
    page = m.get(f'/annocrew/projects/{world.project.id}/agreement/')
    assert page.status_code == 200 and b'skipped' in page.content.lower()
    resp = m.get(f'/annocrew/projects/{world.project.id}/agreement.csv')
    assert resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(resp.content.decode())))
    assert {(r['annotator_a'], r['scope']) for r in rows if r['scope'] == 'skipped'} == {('a@example.com', 'skipped'), ('b@example.com', 'skipped')}


def test_unassigning_keeps_the_work_out_of_every_count_and_says_so(world):
    from annocrew import agreement
    from annocrew.assignment import progress
    from tasks.models import Annotation

    Annotation.objects.create(task=world.t_ab, project=world.project, completed_by=world.b, result=RESULT)
    report = agreement.project_report(world.project)[0]
    assert report['overall']['n_tasks'] == 1  # A and B on the shared task
    m = client_for(world.manager, 'session')
    url = f'/annocrew/projects/{world.project.id}/'
    resp = m.post(url, {'action': 'unassign', 'tasks': [world.t_ab.id], 'annotators': [world.a.id]})
    assert b'1 submitted annotation' in resp.content and b'kept' in resp.content
    assert world.ann_a_shared.__class__.objects.filter(id=world.ann_a_shared.id).exists()  # the work is kept
    assert agreement.project_report(world.project)[0]['overall'] == {}  # agreement no longer counts it...
    assert progress(world.project, [world.a])[0]['done'] == 1  # ...nor does progress (only t_a is left)
    resp = m.post(url, {'action': 'unassign', 'tasks': [world.t_ab.id], 'annotators': [world.a.id]})
    assert b'Removed 0 assignments.' in resp.content and b'submitted annotation' not in resp.content  # not again
    m.post(url, {'action': 'assign', 'tasks': [world.t_ab.id], 'annotators': [world.a.id]})
    assert agreement.project_report(world.project)[0]['overall']['n_tasks'] == 1  # reassigning brings it back


def test_unassigning_counts_only_the_work_of_the_assignments_it_removes(world):
    from annocrew.assignment import unassign

    shared = world.project.tasks.filter(id=world.t_ab.id)
    assert unassign(shared, [world.b]) == (1, 0)  # A's annotation there is not B's
    assert unassign(shared, [world.a]) == (1, 1)
    assert unassign(world.project.tasks.all(), [world.a, world.b]) == (2, 1)  # A on t_a, B on t_b; A's t_ab is gone


def test_evenly_counts_only_ticked_annotators_toward_n(world):
    from annocrew.assignment import distribute

    c, _ = make_user('c@example.com', world.project.organization)
    # t_a already has A, who is not ticked: N=1 of the ticked (B, C) still gives t_a one of them
    distribute(world.project.tasks.filter(id=world.t_a.id), [world.b, c], per_task=1)
    users = set(world.t_a.annocrew_assignments.values_list('user_id', flat=True))
    assert world.a.id in users and len(users & {world.b.id, c.id}) == 1


def test_bad_form_input_is_refused_not_a_crash(world):
    m = client_for(world.manager, 'session')
    url = f'/annocrew/projects/{world.project.id}/'
    resp = m.post(url, {'action': 'distribute', 'per_task': 'abc', 'annotators': [world.a.id]})
    assert resp.status_code == 400 and b'whole number' in resp.content
    for action in ('assign', 'unassign'):
        resp = m.post(url, {'action': action, 'tasks': [world.t_a.id, 'abc'], 'annotators': [world.a.id]})
        assert resp.status_code == 400 and b'Task ids must be whole numbers' in resp.content
    assert world.t_a.annocrew_assignments.filter(user=world.a).exists()
    for form in ({'role': 'manager'}, {'user': 'nobody', 'role': 'manager'}, {'user': 999999, 'role': 'manager'}):
        assert m.post('/annocrew/', form).status_code == 400
    resp = m.post(url, {'action': 'assign', 'tasks': [world.t_none.id], 'annotators': [world.manager.id]})
    assert resp.status_code == 400 and b'not an annotator' in resp.content
    assert not world.t_none.annocrew_assignments.exists()
    resp = m.post(url, {'action': 'assign', 'tasks': [world.t_none.id, world.t_a.id], 'annotators': [world.a.id]})
    assert b'Made 1 assignment' in resp.content  # A already had t_a
