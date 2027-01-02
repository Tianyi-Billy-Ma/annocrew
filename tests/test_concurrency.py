"""Requests at the same moment, each on its own database connection: what SQLite, with one writer at a
time, hides. Runs on PostgreSQL (CI); on SQLite it is skipped."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.conf import settings as django_settings

from tests.fixtures import RESULT, World, client_for, make_user

pytestmark = pytest.mark.skipif(
    'sqlite' in django_settings.DATABASES['default']['ENGINE'], reason='SQLite allows one writer at a time'
)
ROUNDS = 5  # each race is run several times, so the requests interleave in more than one way


@pytest.fixture
def world(transactional_db, settings, tmp_path):
    """The usual world, committed, so that other connections see it."""
    settings.MEDIA_ROOT = str(tmp_path)
    w = World()
    w.c, _ = make_user('c@example.com', w.project.organization)
    w.d, _ = make_user('d@example.com', w.project.organization)
    w.annotators = [w.a, w.b, w.c, w.d]
    w.manager2, _ = make_user('manager2@example.com', w.project.organization)
    from annocrew.models import Manager

    Manager.objects.create(user=w.manager2)
    return w


def at_once(*calls):
    """Runs the calls in threads released together, each thread on its own database connection; returns what
    each returned, or the exception it raised (the test client raises a view's exception instead of a 500)."""
    from django.db import connections

    barrier, results = threading.Barrier(len(calls)), [None] * len(calls)

    def run(i, call):
        try:
            barrier.wait()
            results[i] = call()
        except Exception as e:  # noqa: BLE001 - reported by the test
            results[i] = e
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run, args=(i, call)) for i, call in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def statuses(results):
    return [r if isinstance(r, Exception) else r.status_code for r in results]


def new_project(world, n_tasks):
    from projects.models import Project
    from tasks.models import Task

    from tests.fixtures import CONFIG

    project = Project.objects.create(title='race', label_config=CONFIG, created_by=world.manager,
                                     organization=world.project.organization)  # fmt: skip
    Task.objects.bulk_create([Task(project=project, data={'text': str(i)}) for i in range(n_tasks)])
    return project


def made(response):
    return int(re.search(rb'Made (\d+) assignment', response.content).group(1))


def per_task(project, users):
    from annocrew.models import Assignment

    ids = {u.id for u in users}
    counts = {t: 0 for t in project.tasks.values_list('id', flat=True)}
    for task_id, user_id in Assignment.objects.filter(task__project=project).values_list('task_id', 'user_id'):
        counts[task_id] += user_id in ids
    return counts


def evenly(client, project, users, n):
    form = {'action': 'distribute', 'per_task': n, 'annotators': [u.id for u in users]}
    return lambda: client.post(f'/annocrew/projects/{project.id}/', form)


def author(annotation):
    by = annotation['completed_by']
    return by['id'] if isinstance(by, dict) else by


def no_duplicates():
    from annocrew.models import Assignment

    pairs = list(Assignment.objects.values_list('task_id', 'user_id'))
    assert len(pairs) == len(set(pairs))


@pytest.mark.parametrize('n1, n2', [(2, 2), (2, 3)])
def test_two_managers_press_evenly_at_once(world, n1, n2):
    """Never more than N of the ticked annotators per task, however many Evenly runs overlap; no 500."""
    m1, m2 = client_for(world.manager, 'session'), client_for(world.manager2, 'session')
    for _ in range(ROUNDS):
        project = new_project(world, 30)
        results = at_once(evenly(m1, project, world.annotators, n1), evenly(m2, project, world.annotators, n2))
        assert statuses(results) == [200, 200], results
        assert set(per_task(project, world.annotators).values()) == {max(n1, n2)}
        assert sum(made(r) for r in results) == 30 * max(n1, n2)  # every assignment counted once
        no_duplicates()


def test_evenly_while_assigning_and_unassigning_by_hand(world):
    from annocrew.assignment import assign

    # a test client is not thread-safe: one for each request
    m1, m2, m3 = (client_for(u, 'session') for u in (world.manager, world.manager2, world.manager2))
    for _ in range(ROUNDS):
        project = new_project(world, 30)
        tasks = list(project.tasks.values_list('id', flat=True))
        assign(project.tasks.filter(id__in=tasks[:15]), [world.a])
        url = f'/annocrew/projects/{project.id}/'
        by_hand = {'tasks': tasks, 'annotators': [world.a.id]}
        results = at_once(
            evenly(m1, project, world.annotators, 2),
            lambda: m2.post(url, {**by_hand, 'action': 'assign'}),
            lambda: m3.post(url, {**by_hand, 'action': 'unassign'}),
        )
        assert statuses(results) == [200, 200, 200], results
        no_duplicates()
        # By hand puts A on every task or on none. So if A is on some, Evenly ran last, and every task has its 2
        if len(set(per_task(project, [world.a]).values())) > 1:
            counts = per_task(project, world.annotators)
            assert set(counts.values()) == {2}, counts


def waits_for_us(future):
    """True once the other connection waits for a lock this one holds; False if it finishes without waiting."""
    from django.db import connection

    with connection.cursor() as cursor:
        for _ in range(3000):  # 30 seconds
            cursor.execute('SELECT 1 FROM pg_locks WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid))')
            if cursor.fetchone():
                return True
            if future.done():
                return False
            threading.Event().wait(0.01)
    pytest.fail('the other connection neither finished nor waited for a lock')


@pytest.mark.parametrize('first, second, changed, a_has', [
    ('assign', 'unassign', 2, 0), ('unassign', 'assign', 2, 2), ('assign', 'assign', 0, 2),
    ('evenly', 'unassign', 2, 0), ('evenly', 'evenly', 0, 2),
])  # fmt: skip
def test_a_change_waits_for_the_one_before_it(world, first, second, changed, a_has):
    """The first change is made but not committed while the second runs: the second must wait and then see all of
    it. Does not depend on timing: if the second takes no lock, it always misses what the first did."""
    from django.db import connections, transaction

    from annocrew.assignment import assign, distribute, unassign
    from annocrew.models import Assignment

    project = new_project(world, 2)
    assign(project.tasks.filter(id=project.tasks.earliest('id').id), [world.a])  # A has one of the two tasks
    changes = {
        'assign': lambda: assign(project.tasks.all(), [world.a]),
        'unassign': lambda: unassign(project.tasks.all(), [world.a])[0],
        'evenly': lambda: distribute(project.tasks.all(), [world.a, world.b, world.c], 2),  # gives A the other task
    }

    def run_second():
        try:
            return changes[second]()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(1) as pool:
        with transaction.atomic():
            changes[first]()
            future = pool.submit(run_second)
            waited = waits_for_us(future)
        result = future.result()
    # A ends on both tasks or on neither, never on one, and the second reports what it really changed
    assert (Assignment.objects.filter(task__project=project, user=world.a).count(), result) == (a_has, changed)
    assert waited


def test_two_annotators_take_and_submit_the_shared_task_at_once(world):
    from annocrew.assignment import progress
    from annocrew.models import Assignment

    a, b = client_for(world.a, 'token'), client_for(world.b, 'token')
    for _ in range(ROUNDS):
        project = new_project(world, 1)
        task = project.tasks.get()
        Assignment.objects.bulk_create([Assignment(task=task, user=u) for u in (world.a, world.b)])
        url = f'/api/dm/actions?id=next_task&project={project.id}'
        results = at_once(lambda: a.post(url, {}, format='json'), lambda: b.post(url, {}, format='json'))
        assert statuses(results) == [200, 200], results
        assert [r.json()['id'] for r in results] == [task.id, task.id]
        submit = f'/api/tasks/{task.id}/annotations/'
        results = at_once(*(lambda c=c: c.post(submit, {'result': RESULT}, format='json') for c in (a, b)))
        assert statuses(results) == [201, 201], results
        for client, user in ((a, world.a), (b, world.b)):
            mine = client.get(submit).json()
            assert [author(x) for x in mine] == [user.id]  # only their own, never the other's
            assert client.post(url, {}, format='json').status_code == 404  # their queue is done
        assert [p['done'] for p in progress(project, [world.a, world.b])] == [1, 1]


def test_one_annotator_submits_twice_at_once(world):
    from annocrew.assignment import progress
    from annocrew.models import Assignment

    a, a_again = client_for(world.a, 'token'), client_for(world.a, 'token')  # a test client is not thread-safe
    for _ in range(ROUNDS):
        project = new_project(world, 1)
        task = project.tasks.get()
        Assignment.objects.create(task=task, user=world.a)
        submit = f'/api/tasks/{task.id}/annotations/'
        results = at_once(*(lambda c=c: c.post(submit, {'result': RESULT}, format='json') for c in (a, a_again)))
        assert set(statuses(results)) <= {201, 400, 403, 409}, results  # a second copy, or refused; never a 500
        assert {author(x) for x in a.get(submit).json()} == {world.a.id}
        assert progress(project, [world.a])[0]['done'] == 1  # a double click counts once
        assert progress(project, [world.a])[0]['remaining'] == 0
