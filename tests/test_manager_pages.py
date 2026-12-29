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
    assert b'Assigned 1 tasks' in resp.content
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
