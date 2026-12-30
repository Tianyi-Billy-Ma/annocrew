"""Stage 1: annotator B cannot read or change what is assigned to annotator A; managers see everything.

Every `leak` test fails on plain Community (run with --ds=tests.settings_off, where they are strict xfail).
"""

import json

import pytest

from tests.fixtures import RESULT, client_for, world  # noqa: F401

AUTHS = ['session', 'token', 'jwt']
leak = pytest.mark.leak


@pytest.fixture(params=AUTHS)
def b(request, world):
    return client_for(world.b, request.param)


@pytest.fixture(params=AUTHS)
def mgr(request, world):
    return client_for(world.manager, request.param)


@pytest.fixture
def owner(world):
    """Annotator A, who owns the work B is denied: the same request must succeed for them."""
    return client_for(world.a, 'session')


@pytest.fixture
def boss(world):
    return client_for(world.manager, 'session')


def task_ids(resp):
    assert resp.status_code == 200, resp.content
    body = resp.json()
    return {t['id'] for t in body['tasks']}, body


# --- tasks ---------------------------------------------------------------------------------------


@leak
def test_task_detail(world, b, owner):
    assert b.get(f'/api/tasks/{world.t_a.id}/').status_code == 403
    assert owner.get(f'/api/tasks/{world.t_a.id}/').status_code == 200
    assert b.get(f'/api/tasks/{world.t_b.id}/').status_code == 200


@leak
def test_task_change_and_delete(world, b, boss):
    assert b.patch(f'/api/tasks/{world.t_a.id}/', {'data': {'text': 'x'}}, format='json').status_code == 403
    assert b.delete(f'/api/tasks/{world.t_a.id}/').status_code == 403
    world.t_a.refresh_from_db()
    assert world.t_a.data['text'] == 'A only'
    assert boss.patch(f'/api/tasks/{world.t_a.id}/', {'data': {'text': 'x'}}, format='json').status_code == 200
    assert boss.delete(f'/api/tasks/{world.t_a.id}/').status_code == 204


@leak
def test_data_manager_list_and_counts(world, b):
    ids, body = task_ids(b.get(f'/api/tasks/?project={world.project.id}'))
    assert ids == world.b_ids
    assert body['total'] == 2
    assert body['total_annotations'] == 0  # A's annotation on the shared task is not counted for B


@leak
def test_project_task_list(world, b, boss):
    resp = b.get(f'/api/projects/{world.project.id}/tasks/')
    assert resp.status_code == 403
    assert {t['id'] for t in boss.get(f'/api/projects/{world.project.id}/tasks/').json()} == world.all_ids


@leak
def test_data_manager_list_hides_other_annotations(world, b):
    _, body = task_ids(b.get(f'/api/tasks/?project={world.project.id}&fields=all'))
    shared = next(t for t in body['tasks'] if t['id'] == world.t_ab.id)
    assert shared['total_annotations'] == 0
    assert world.a.email not in json.dumps(shared)


@leak
def test_task_response_does_not_reveal_others_submitted(world):
    """Two identical projects where A submitted in only one: B gets the very same task, field for field."""
    import datetime

    from annocrew.models import Assignment
    from projects.models import Project
    from tasks.models import Task

    a, b = client_for(world.a, 'session'), client_for(world.b, 'session')
    tasks = []
    for title in ('X', 'Y'):
        project = Project.objects.create(title=title, label_config=world.project.label_config, created_by=world.manager,
                                         organization=world.project.organization)  # fmt: skip
        task = Task.objects.create(project=project, data={'text': 'same'})
        Assignment.objects.bulk_create([Assignment(task=task, user=world.a), Assignment(task=task, user=world.b)])
        tasks.append(task)
    when = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    Task.objects.filter(pk__in=[t.pk for t in tasks]).update(created_at=when, updated_at=when)
    resp = a.post(f'/api/tasks/{tasks[0].id}/annotations/', {'result': RESULT}, format='json')
    assert resp.status_code == 201, resp.content

    def seen(task):
        rows = b.get(f'/api/tasks?project={task.project_id}&fields=all').json()['tasks']
        nxt = b.get(f'/api/projects/{task.project_id}/next/').json()
        for row in (*rows, nxt):
            row.pop('id'), row.pop('project', None)
        return rows, nxt

    assert seen(tasks[0]) == seen(tasks[1])


@leak
@pytest.mark.parametrize('column', ['annotations_results', 'annotators', 'total_annotations'])
def test_data_manager_filters_cannot_probe_others_work(world, b, column):
    from urllib.parse import quote

    value = {'annotations_results': 'pos', 'annotators': [world.a.id], 'total_annotations': 1}[column]
    op = {'annotations_results': 'contains', 'annotators': 'contains', 'total_annotations': 'greater_or_equal'}[column]
    kind = {'annotations_results': 'String', 'annotators': 'List', 'total_annotations': 'Number'}[column]
    query = {'filters': {'conjunction': 'and', 'items': [
        {'filter': f'filter:tasks:{column}', 'operator': op, 'type': kind, 'value': value}
    ]}, 'ordering': [f'-tasks:{column}']}
    ids, _ = task_ids(b.get(f'/api/tasks/?project={world.project.id}&query={quote(json.dumps(query))}'))
    assert ids == world.b_ids  # the filter is ignored for annotators, so it reveals nothing


def _queue(b, world, take):
    """Walk an annotator's labeling queue to its end, submitting each task; returns the task bodies."""
    from tasks.models import Task

    # A's work on the shared task, which must not show in B's copy of it
    Task.objects.filter(pk=world.t_ab.pk).update(updated_by=world.a, total_annotations=1)
    bodies = []
    for _ in range(5):
        resp = take()
        if resp.status_code == 404:
            break
        assert resp.status_code == 200, resp.content
        bodies.append(resp.json())
        b.post(f'/api/tasks/{resp.json()["id"]}/annotations/', {'result': RESULT}, format='json')
    assert resp.status_code == 404
    return bodies


def _filtered(b, world, *items):
    from urllib.parse import quote

    query = {'filters': {'conjunction': 'and', 'items': list(items)}}
    return task_ids(b.get(f'/api/tasks/?project={world.project.id}&query={quote(json.dumps(query))}'))[0]


def test_data_manager_filters_on_data_and_id(world, b):
    """An annotator's own filters on task data and ID work (they returned 500 on 1.23.2)."""
    text = {'filter': 'filter:tasks:data.text', 'operator': 'contains', 'type': 'String', 'value': 'A and'}
    task_id = {'filter': 'filter:tasks:id', 'operator': 'equal', 'type': 'Number', 'value': world.t_b.id}
    assert _filtered(b, world, text) == {world.t_ab.id}
    assert _filtered(b, world, task_id) == {world.t_b.id}
    assert _filtered(b, world, {**text, 'child_filter': task_id}) == set()  # parent and child both apply
    assert _filtered(b, world, {**task_id, 'child_filter': {**text, 'value': 'B only'}}) == {world.t_b.id}


@leak
def test_data_manager_hidden_column_in_child_filter_is_dropped(world, b):
    from data_manager.prepare_params import PrepareParams

    task_id = {'filter': 'filter:tasks:id', 'operator': 'greater', 'type': 'Number', 'value': 0}
    probe = {'filter': 'filter:tasks:total_annotations', 'operator': 'greater_or_equal', 'type': 'Number', 'value': 1}
    assert _filtered(b, world, {**task_id, 'child_filter': probe}) == world.b_ids
    deeper = {**task_id, 'child_filter': {**task_id, 'child_filter': probe}}
    try:
        PrepareParams(project=world.project.id, filters={'conjunction': 'and', 'items': [deeper]})
    except ValueError:  # upstream develop refuses a child inside a child outright (1.23.2 accepts it)
        return
    assert _filtered(b, world, deeper) == world.b_ids


@leak
def test_next_task(world, b):
    bodies = _queue(b, world, lambda: b.get(f'/api/projects/{world.project.id}/next/'))
    assert {t['id'] for t in bodies} == world.b_ids
    shared = next(t for t in bodies if t['id'] == world.t_ab.id)
    assert shared['updated_by'] == [] and shared['total_annotations'] == 0
    assert shared['annotations'] == [] and shared['drafts'] == []


@leak
def test_label_all_tasks(world, b):
    """The Data Manager's Label All Tasks button: POST /api/dm/actions?id=next_task."""
    url = f'/api/dm/actions?id=next_task&project={world.project.id}'
    bodies = _queue(b, world, lambda: b.post(url, {}, format='json'))
    assert {t['id'] for t in bodies} == world.b_ids
    shared = next(t for t in bodies if t['id'] == world.t_ab.id)
    assert shared['updated_by'] == [] and shared['total_annotations'] == 0 and shared['annotations'] == []


@leak
@pytest.mark.parametrize('query, body', [
    ('id=delete_tasks', {}),
    ('id=next_task&id=delete_tasks', {}),
    ('id=delete_tasks&id=next_task', {}),
    ('id=next_task', {'id': 'delete_tasks'}),
    ('', {'id': 'delete_tasks'}),
    ('id=next_task', {'project': 'P2'}),
])  # fmt: skip
def test_other_actions_stay_closed(world, b, query, body):
    body = {**body, 'selectedItems': {'all': True, 'excluded': []}}
    if body.get('project') == 'P2':
        body['project'] = world.p2.id
    resp = b.post(f'/api/dm/actions?{query}&project={world.project.id}', body, format='json')
    assert resp.status_code == 403, resp.content
    assert world.project.tasks.count() == 4
    boss = client_for(world.manager, 'session')
    resp = boss.post(f'/api/dm/actions?id=delete_tasks&project={world.project.id}', body, format='json')
    assert resp.status_code == 200 and world.project.tasks.count() == 0


@leak
def test_queue_includes_shared_tasks_others_finished(world, b):
    """With one annotation per task (upstream's default), B still gets the shared task A already finished."""
    assert world.project.maximum_annotations == 1
    bodies = _queue(b, world, lambda: b.get(f'/api/projects/{world.project.id}/next/'))
    assert world.t_ab.id in {t['id'] for t in bodies}


@leak
@pytest.mark.parametrize('how', ['skipped', 'postponed'])
def test_requeued_task_does_not_reveal_others_finished_it(world, b, how):
    """B's skipped (requeue for me) or postponed shared task comes back to B whether or not A finished it;
    upstream requeues it only while nobody has finished it."""
    from tasks.models import Task

    world.project.skip_queue = 'REQUEUE_FOR_ME'
    world.project.save()
    if how == 'skipped':
        resp = b.post(f'/api/tasks/{world.t_ab.id}/annotations/', {'result': [], 'was_cancelled': True}, format='json')
    else:
        resp = b.post(f'/api/tasks/{world.t_ab.id}/drafts', {'result': RESULT, 'was_postponed': True}, format='json')
    assert resp.status_code == 201, resp.content
    assert b.post(f'/api/tasks/{world.t_b.id}/annotations/', {'result': RESULT}, format='json').status_code == 201
    Task.objects.filter(pk=world.t_ab.pk).update(is_labeled=True)  # A finished it
    for take in (lambda: b.get(f'/api/projects/{world.project.id}/next/'),
                 lambda: b.post(f'/api/dm/actions?id=next_task&project={world.project.id}', {}, format='json')):  # fmt: skip
        resp = take()
        assert resp.status_code == 200 and resp.json()['id'] == world.t_ab.id, resp.content


def _requeue(world, how):
    """B skips (requeue for me) or postpones the shared task; returns B's client and the id of the skip or draft."""
    b = client_for(world.b, 'session')
    world.project.skip_queue = 'REQUEUE_FOR_ME'
    world.project.save()
    if how.startswith('skip'):
        resp = b.post(f'/api/tasks/{world.t_ab.id}/annotations/', {'result': [], 'was_cancelled': True}, format='json')
    else:
        resp = b.post(f'/api/tasks/{world.t_ab.id}/drafts', {'result': RESULT, 'was_postponed': True}, format='json')
    assert resp.status_code == 201, resp.content
    return b, resp.json()['id']


def _takes(b, world):
    return [b.get(f'/api/projects/{world.project.id}/next/'),
            b.post(f'/api/dm/actions?id=next_task&project={world.project.id}', {}, format='json')]  # fmt: skip


@leak
@pytest.mark.parametrize('labeled', [False, True])  # whether someone else finished it must not matter
@pytest.mark.parametrize('how', ['skip, new annotation', 'skip, skip submitted', 'skip, unassigned',
                                 'postpone, new annotation', 'postpone, draft submitted', 'postpone, unassigned'])  # fmt: skip
def test_requeue_never_offers_a_task_they_completed(world, how, labeled):
    """A skipped or postponed task B has since completed, or is no longer assigned, does not come back."""
    from annocrew.models import Assignment
    from tasks.models import Task

    b, first = _requeue(world, how)
    assert b.post(f'/api/tasks/{world.t_b.id}/annotations/', {'result': RESULT}, format='json').status_code == 201
    if how.endswith('unassigned'):
        Assignment.objects.filter(task=world.t_ab, user=world.b).delete()
    elif how == 'skip, skip submitted':
        resp = b.patch(f'/api/annotations/{first}/', {'result': RESULT, 'was_cancelled': False}, format='json')
        assert resp.status_code == 200, resp.content
    else:
        body = {'result': RESULT, **({'draft_id': first} if how == 'postpone, draft submitted' else {})}
        assert b.post(f'/api/tasks/{world.t_ab.id}/annotations/', body, format='json').status_code == 201
    Task.objects.filter(pk=world.t_ab.pk).update(is_labeled=labeled)
    for resp in _takes(b, world):
        assert resp.status_code == 404, resp.content


@leak
@pytest.mark.parametrize('how', ['skip', 'postpone'])
def test_requeue_of_their_only_task(world, how):
    """B's only task comes back after a skip or postpone, and not once B has completed it."""
    from annocrew.models import Assignment

    Assignment.objects.filter(task=world.t_b, user=world.b).delete()
    b, first = _requeue(world, how)
    for resp in _takes(b, world):
        assert resp.status_code == 200 and resp.json()['id'] == world.t_ab.id, resp.content
    assert b.post(f'/api/tasks/{world.t_ab.id}/annotations/', {'result': RESULT}, format='json').status_code == 201
    for resp in _takes(b, world):
        assert resp.status_code == 404, resp.content


# --- annotations, drafts, predictions --------------------------------------------------------


@leak
def test_annotation_list(world, b, owner):
    assert b.get(f'/api/tasks/{world.t_a.id}/annotations/').status_code == 403
    assert len(owner.get(f'/api/tasks/{world.t_a.id}/annotations/').json()) == 1
    resp = b.get(f'/api/tasks/{world.t_ab.id}/annotations/')
    assert resp.status_code == 200 and resp.json() == []
    assert len(owner.get(f'/api/tasks/{world.t_ab.id}/annotations/').json()) == 1


@leak
def test_shared_task_detail_hides_other_annotations(world, b, owner):
    body = b.get(f'/api/tasks/{world.t_ab.id}/').json()
    assert body['annotations'] == [] and body.get('drafts', []) == []
    assert not body.get('draft_exists')  # only A has a draft here
    assert owner.get(f'/api/tasks/{world.t_ab.id}/').json()['draft_exists'] is True


@leak
def test_task_rows_carry_only_listed_fields(world, b):
    """Fields outside annocrew's allow-list are blanked, so fields upstream adds later stay closed."""
    from annocrew.patches import TASK_FIELDS

    for body in (b.get(f'/api/tasks/{world.t_ab.id}/').json(),
                 task_ids(b.get(f'/api/tasks/?project={world.project.id}&fields=all'))[1]['tasks'][0]):  # fmt: skip
        assert {k for k, v in body.items() if v not in (None, [], '', 0, False)} <= set(TASK_FIELDS), body


@leak
def test_annotation_detail_and_change(world, b, owner):
    for ann in (world.ann_a, world.ann_a_shared):
        assert b.get(f'/api/annotations/{ann.id}/').status_code == 403
        assert b.patch(f'/api/annotations/{ann.id}/', {'result': []}, format='json').status_code == 403
        assert b.delete(f'/api/annotations/{ann.id}/').status_code == 403
    world.ann_a.refresh_from_db()
    assert world.ann_a.result == RESULT
    for ann in (world.ann_a, world.ann_a_shared):
        assert owner.get(f'/api/annotations/{ann.id}/').status_code == 200
        assert owner.patch(f'/api/annotations/{ann.id}/', {'result': []}, format='json').status_code == 200
        assert owner.delete(f'/api/annotations/{ann.id}/').status_code == 204


@leak
def test_create_annotation_on_others_task(world, b, owner):
    resp = b.post(f'/api/tasks/{world.t_a.id}/annotations/', {'result': RESULT}, format='json')
    assert resp.status_code == 403
    assert world.t_a.annotations.count() == 1
    assert owner.post(f'/api/tasks/{world.t_a.id}/annotations/', {'result': RESULT}, format='json').status_code == 201


# --- authorship cannot be forged -------------------------------------------------------------

ANNOTATION_FIELDS = ['completed_by', 'updated_by', 'task', 'project', 'ground_truth', 'parent_annotation', 'parent_prediction']


def _forged(world, field):
    return {
        'completed_by': world.a.id, 'updated_by': world.a.id, 'task': world.t_a.id, 'project': world.p2.id,
        'ground_truth': True, 'parent_annotation': world.ann_a.id, 'parent_prediction': world.pred_a.id,
        'user': world.a.id, 'annotation': world.ann_a.id,
    }[field]  # fmt: skip


def _bs_annotations_are_honest(world):
    from tasks.models import Annotation

    old = {world.ann_a.id, world.ann_a_shared.id}
    for ann in Annotation.objects.exclude(id__in=old):
        assert ann.completed_by_id == world.b.id and ann.updated_by_id in (None, world.b.id)
        assert (ann.task_id, ann.project_id) == (world.t_b.id, world.project.id)
        assert not ann.ground_truth and ann.parent_annotation_id is None and ann.parent_prediction_id is None


@leak
@pytest.mark.parametrize('field', ANNOTATION_FIELDS)
def test_create_annotation_cannot_forge(world, b, field):
    resp = b.post(f'/api/tasks/{world.t_b.id}/annotations/', {'result': RESULT, field: _forged(world, field)}, format='json')
    assert resp.status_code == (201 if field == 'completed_by' else 403), resp.content  # completed_by: forced to B
    _bs_annotations_are_honest(world)


@leak
@pytest.mark.parametrize('field', ANNOTATION_FIELDS)
def test_change_annotation_cannot_forge(world, b, field):
    from tasks.models import Annotation

    own = Annotation.objects.create(task=world.t_b, project=world.project, completed_by=world.b, result=RESULT)
    resp = b.patch(f'/api/annotations/{own.id}/', {field: _forged(world, field)}, format='json')
    assert resp.status_code == 403, resp.content
    _bs_annotations_are_honest(world)
    assert b.patch(f'/api/annotations/{own.id}/', {'result': [], 'was_cancelled': True}, format='json').status_code == 200


@leak
def test_draft_on_others_task_or_annotation(world, b, owner):
    from tasks.models import AnnotationDraft

    for url in (f'/api/tasks/{world.t_a.id}/drafts',
                f'/api/tasks/{world.t_ab.id}/annotations/{world.ann_a_shared.id}/drafts'):  # fmt: skip
        assert b.post(url, {'result': RESULT}, format='json').status_code == 403
        assert owner.post(url, {'result': RESULT}, format='json').status_code == 201
    assert not AnnotationDraft.objects.filter(user=world.b).exists()


@leak
@pytest.mark.parametrize('field', ['user', 'task', 'annotation'])
def test_draft_cannot_forge(world, b, field):
    from tasks.models import AnnotationDraft

    assert b.post(f'/api/tasks/{world.t_b.id}/drafts', {'result': RESULT, field: _forged(world, field)}, format='json').status_code == 403
    own = AnnotationDraft.objects.create(task=world.t_b, user=world.b, result=RESULT)
    assert b.patch(f'/api/drafts/{own.id}/', {field: _forged(world, field)}, format='json').status_code == 403
    for d in AnnotationDraft.objects.filter(id__gt=world.draft_a_shared.id):
        assert (d.user_id, d.task_id, d.annotation_id) == (world.b.id, world.t_b.id, None)
    assert b.patch(f'/api/drafts/{own.id}/', {'result': []}, format='json').status_code == 200


@leak
def test_drafts(world, b, owner):
    for draft in (world.draft_a, world.draft_a_shared):
        assert b.get(f'/api/drafts/{draft.id}/').status_code == 403
        assert b.patch(f'/api/drafts/{draft.id}/', {'result': []}, format='json').status_code == 403
        assert owner.get(f'/api/drafts/{draft.id}/').status_code == 200
        assert owner.patch(f'/api/drafts/{draft.id}/', {'result': []}, format='json').status_code == 200
    assert b.get(f'/api/tasks/{world.t_a.id}/drafts').status_code == 403
    assert len(owner.get(f'/api/tasks/{world.t_a.id}/drafts').json()) == 1
    resp = b.get(f'/api/tasks/{world.t_ab.id}/drafts')
    assert resp.status_code == 200 and resp.json() == []
    assert len(owner.get(f'/api/tasks/{world.t_ab.id}/drafts').json()) == 1


@leak
def test_convert_annotation_to_draft(world, b, owner):
    assert b.post(f'/api/annotations/{world.ann_a.id}/convert-to-draft', {}, format='json').status_code == 403
    assert world.t_a.annotations.count() == 1
    assert owner.post(f'/api/annotations/{world.ann_a.id}/convert-to-draft', {}, format='json').status_code == 201
    assert world.t_a.annotations.count() == 0


@leak
def test_predictions(world, b, boss):
    for url in (f'/api/predictions/{world.pred_a.id}/', f'/api/predictions/?task={world.t_a.id}',
                f'/api/predictions/?project={world.project.id}'):  # fmt: skip
        resp = b.get(url)
        assert resp.status_code == 403
        assert boss.get(url).status_code == 200 and boss.get(url).json()


# --- bulk actions, export, files -------------------------------------------------------------


@leak
def test_bulk_actions(world, b):
    body = {'selectedItems': {'all': True, 'excluded': []}}
    for action in ('delete_tasks', 'delete_tasks_annotations', 'delete_tasks_predictions'):
        b.post(f'/api/dm/actions?id={action}&project={world.project.id}', body, format='json')
    assert world.project.tasks.count() == 4
    assert world.t_a.annotations.count() == 1 and world.t_a.predictions.count() == 1


@leak
def test_export(world, b, boss):
    for url in (f'/api/projects/{world.project.id}/export?exportType=JSON', f'/api/projects/{world.project.id}/export/files'):
        assert b.get(url).status_code == 403
        assert boss.get(url).status_code == 200


@leak
def test_export_snapshots(world, b):
    from data_export.models import Export

    snap = Export.objects.create(project=world.project, created_by=world.manager, title='s')
    assert b.get(f'/api/projects/{world.project.id}/exports/').status_code == 403
    assert b.post(f'/api/projects/{world.project.id}/exports/', {}, format='json').status_code == 403
    assert b.get(f'/api/projects/{world.project.id}/exports/{snap.id}').status_code == 403
    assert b.get(f'/api/projects/{world.project.id}/exports/{snap.id}/download').status_code == 403
    assert Export.objects.count() == 1
    boss = client_for(world.manager, 'session')
    assert boss.get(f'/api/projects/{world.project.id}/exports/').status_code == 200
    assert boss.get(f'/api/projects/{world.project.id}/exports/{snap.id}').status_code == 200
    assert boss.post(f'/api/projects/{world.project.id}/exports/', {}, format='json').status_code == 201


DECOYS = ('{ref}.orig', 'see {ref} for the original', 'x{ref}', '{ref}/')  # B's task mentions A's file


def _mention(task, refs):
    task.data['decoys'] = [d.format(ref=r) for r in refs for d in DECOYS]
    task.data['note'] = {'nested': [f'compare with {refs[0]}']}
    task.save()


@leak
def test_uploaded_files(world, b, owner):
    _mention(world.t_b, ['/data/' + world.files['a'], world.files['a']])
    assert b.get('/data/' + world.files['a']).status_code == 403
    assert owner.get('/data/' + world.files['a']).status_code == 200
    assert b.get('/data/' + world.files['b']).status_code == 200


def test_uploaded_file_with_non_ascii_name(world, b):
    from data_import.models import FileUpload
    from django.core.files.base import ContentFile

    upload = FileUpload(user=world.manager, project=world.project)
    upload.file.save('b_Überprüfung_名前.txt', ContentFile('b'), save=True)
    world.t_b.data['file2'] = upload.url  # as upstream's import writes it: percent-encoded
    world.t_b.save()
    assert '%' in upload.url
    assert b.get(upload.url).status_code == 200


@leak
def test_local_storage_files(world, b, owner, settings, tmp_path):
    from io_storages.localfiles.models import LocalFilesImportStorage

    settings.LOCAL_FILES_SERVING_ENABLED = True
    settings.LOCAL_FILES_DOCUMENT_ROOT = str(tmp_path)
    (tmp_path / 'local').mkdir()
    for who, task in (('a', world.t_a), ('b', world.t_b)):
        (tmp_path / 'local' / f'{who}.txt').write_text(who)
        (tmp_path / 'local' / f'{who}.txt.orig').write_text(who)
        task.data['local'] = f'/data/local-files/?d=local/{who}.txt'
        task.save()
    world.t_b.data['local2'] = 'http://localhost:8080/data/local-files/?d=local%2Fb.txt.orig'
    world.t_b.save()
    _mention(world.t_b, ['/data/local-files/?d=local/a.txt', 'local/a.txt', 'd=local/a.txt'])
    LocalFilesImportStorage.objects.create(project=world.project, path=str(tmp_path / 'local'))
    assert b.get('/data/local-files/?d=local/a.txt').status_code == 403
    assert owner.get('/data/local-files/?d=local/a.txt').status_code == 200
    assert b.get('/data/local-files/?d=local/b.txt').status_code == 200
    assert b.get('/data/local-files/?d=local/b.txt.orig').status_code == 200  # absolute, encoded URL


@leak
def test_cloud_storage_files(world, b, owner):
    import base64

    from io_storages.s3.models import S3ImportStorage

    S3ImportStorage.objects.create(project=world.project, bucket='bkt', presign=True, region_name='us-east-1',
                                   aws_access_key_id='test', aws_secret_access_key='test')  # fmt: skip
    for who, task in (('a', world.t_a), ('b', world.t_b), ('a', world.t_ab)):
        task.data['image'] = f's3://bkt/{who}.jpg'
        task.save()
    _mention(world.t_b, ['s3://bkt/a.jpg'])

    def resolve(client, task, uri):
        return client.get(f'/tasks/{task.id}/resolve/?fileuri={base64.urlsafe_b64encode(uri.encode()).decode()}')

    assert resolve(b, world.t_b, 's3://bkt/a.jpg').status_code == 403
    assert resolve(owner, world.t_a, 's3://bkt/a.jpg').status_code in (302, 303)
    assert resolve(b, world.t_b, 's3://bkt/b.jpg').status_code in (302, 303)
    assert resolve(b, world.t_ab, 's3://bkt/a.jpg').status_code in (302, 303)  # shared task: both may see it


@leak
def test_webhooks_closed(world, b, boss):
    hook = {'url': 'https://example.com/hook', 'send_payload': True, 'project': world.project.id}
    assert b.post('/api/webhooks/', hook, format='json').status_code == 403
    assert boss.post('/api/webhooks/', hook, format='json').status_code == 201


@leak
def test_project_settings_closed(world, b, boss):
    assert b.patch(f'/api/projects/{world.project.id}/', {'title': 'mine'}, format='json').status_code == 403
    assert boss.patch(f'/api/projects/{world.project.id}/', {'title': 'mine'}, format='json').status_code == 200


@leak
def test_project_hides_task_data_credentials(world, b, boss):
    world.project.task_data_login, world.project.task_data_password = 'reader', 'secret'
    world.project.save()
    assert 'secret' not in json.dumps(b.get(f'/api/projects/{world.project.id}/').json())
    assert 'secret' not in json.dumps(b.get('/api/projects/').json())
    assert boss.get(f'/api/projects/{world.project.id}/').json()['task_data_password'] == 'secret'


@leak
def test_member_list_is_only_themselves(world, b, boss):
    assert [u['id'] for u in b.get(f'/api/users/?project={world.project.id}').json()] == [world.b.id]
    assert b.get(f'/api/users/{world.a.id}/').status_code == 403
    assert boss.get(f'/api/users/{world.a.id}/').status_code == 200
    assert len(boss.get('/api/users/').json()) == 3


@leak
def test_organization_hides_invite_token_and_members(world, b, boss):
    url = f'/api/organizations/{world.project.organization_id}'
    body = b.get(url).json()
    assert 'token' not in body and 'users' not in body and 'created_by' not in body
    assert body['title'] == 'Demo org'
    assert boss.get(url).json()['token']


@leak
def test_api_token_settings_are_for_managers(world, b, boss):
    off = {'api_tokens_enabled': False, 'legacy_api_tokens_enabled': True}
    assert b.post('/api/jwt/settings', off, format='json').status_code == 403
    world.project.organization.jwt.refresh_from_db()
    assert world.project.organization.jwt.api_tokens_enabled  # upstream's default: personal access tokens on
    assert boss.post('/api/jwt/settings', off, format='json').status_code in (200, 201)
    world.project.organization.jwt.refresh_from_db()
    assert not world.project.organization.jwt.api_tokens_enabled


@leak
def test_data_manager_tabs(world):
    """Each annotator has their own tabs (the Data Manager saves filters into the open tab); they
    cannot see, change or remove anyone else's, and managers' tab bars do not fill up with theirs."""
    from data_manager.models import View

    b, boss = client_for(world.b, 'session'), client_for(world.manager, 'session')
    q = f'?project={world.project.id}'
    shared = boss.post('/api/dm/views' + q, {'project': world.project.id, 'data': {'title': 'M'}}, format='json')
    assert shared.status_code == 201
    shared = shared.json()['id']
    mine = b.post('/api/dm/views' + q, {'project': world.project.id, 'data': {'title': 'B'}}, format='json')
    assert mine.status_code == 201
    mine = mine.json()['id']
    assert b.post('/api/dm/views' + q, {'project': world.project.id, 'data': {}}, format='json').status_code == 201
    assert {v['id'] for v in b.get('/api/dm/views' + q).json()} == set(View.objects.filter(user=world.b).values_list('id', flat=True))
    assert [v['id'] for v in boss.get('/api/dm/views' + q).json()] == [shared]
    # B filters in their own tab; the body cannot hand the tab to someone else or move it
    tab = {'data': {'title': 'B', 'filters': {'conjunction': 'and', 'items': []}}, 'user': world.manager.id}
    assert b.patch(f'/api/dm/views/{mine}{q}', tab, format='json').status_code == 200
    assert View.objects.get(pk=mine).user_id == world.b.id
    assert b.patch(f'/api/dm/views/{mine}', {'project': world.p2.id}, format='json').status_code == 403
    assert View.objects.get(pk=mine).project_id == world.project.id
    # the manager's tab: not B's to change, remove or reset (404: B's tab list does not contain it)
    assert b.get(f'/api/dm/views/{shared}{q}').status_code == 404
    assert b.patch(f'/api/dm/views/{shared}{q}', {'data': {'title': 'x'}}, format='json').status_code == 404
    assert b.delete(f'/api/dm/views/{shared}{q}').status_code == 404
    assert b.delete('/api/dm/views/reset' + q).status_code == 204
    assert View.objects.get(pk=shared).data == {'title': 'M'} and not View.objects.filter(user=world.b).exists()
    assert boss.patch(f'/api/dm/views/{shared}{q}', {'data': {'title': 'x'}}, format='json').status_code == 200


def _tab_answer(resp):
    body = resp.json() if resp.get('Content-Type', '').startswith('application/json') else resp.content
    if isinstance(body, dict):
        body.pop('id', None)  # upstream's error id, different every time
        body.pop('version', None)  # the Label Studio version, which differs on develop
    return resp.status_code, body


MISSING_TAB = (404, {'status_code': 404, 'detail': 'No View matches the given query.', 'exc_info': None})


def _bodies(v):
    """The tab id in a form body, a multipart body, and a JSON body whose key is written with an escape."""
    from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

    return [(f'view={v}', 'application/x-www-form-urlencoded'), (encode_multipart(BOUNDARY, {'view': v}), MULTIPART_CONTENT),
            ('{"vi\\u0065w": %d}' % v, 'application/json')]  # fmt: skip


@leak
@pytest.mark.parametrize('auth', ['session', 'jwt'])
def test_tab_ids_they_cannot_list_answer_as_missing(world, auth):
    """A tab id the annotator cannot list gets the same answer as a tab that does not exist, wherever a
    tab id is accepted (query or body, of any type); their own tab works, and the manager's own tab works
    for the manager."""
    from data_manager.models import View

    b, boss = client_for(world.b, auth), client_for(world.manager, auth)
    p = world.project.id
    mine = View.objects.create(project=world.project, user=world.b, data={})
    managers = View.objects.create(project=world.project, user=world.manager, data={})
    as_a = View.objects.create(project=world.project, user=world.a, data={})
    missing = max(mine.id, managers.id, as_a.id) + 1000
    actions = f'/api/dm/actions?id=next_task&project={p}'
    escaped = '{"vi\\u0065w": %d}'
    uses = [
        lambda c, v: c.get(f'/api/tasks?project={p}&view={v}'),
        lambda c, v: c.get(f'/api/tasks?view={v}'),
        lambda c, v: c.get(f'/api/projects/{p}/next/?view={v}'),
        lambda c, v: c.post(f'{actions}&view={v}', {}, format='json'),
        lambda c, v: c.post(actions, {'view': v}, format='json'),
        lambda c, v: c.post(actions, escaped % v, content_type='application/json'),
        lambda c, v: c.get(f'/api/dm/views/{v}?project={p}'),
    ]
    for use in uses:
        expected = _tab_answer(use(b, missing))
        assert expected == MISSING_TAB
        for other in (managers.id, as_a.id):
            assert _tab_answer(use(b, other)) == expected
        assert use(b, mine.id).status_code == 200
        assert use(boss, managers.id).status_code == 200
    resp = b.get(f'/api/tasks?project={p}&view={mine.id}&view={managers.id}')
    assert _tab_answer(resp) == _tab_answer(b.get(f'/api/tasks?project={p}&view={missing}'))
    # the tab id in a body, also on GET (which the labeling screen never sends with one)
    for method, url in (('GET', f'/api/tasks?project={p}'), ('GET', '/api/tasks'), ('GET', f'/api/projects/{p}/next/'),
                        ('POST', actions)):  # fmt: skip
        for i in range(3):
            expected = _tab_answer(b.generic(method, url, *_bodies(missing)[i]))
            if method == 'GET':
                assert expected == (403, {'detail': 'annocrew: a GET request carries no body'})
            else:  # actions: form and multipart bodies are refused, the JSON one is read
                refused = (403, {'detail': 'annocrew: only the next_task action is open to annotators'})
                assert expected == (refused if i < 2 else MISSING_TAB)
            for other in (managers.id, as_a.id):
                assert _tab_answer(b.generic(method, url, *_bodies(other)[i])) == expected, (method, url, i)


@leak
def test_data_manager_tab_cannot_be_planted_in_another_project(world):
    """The tab is created in the project the body names; the query only says which project is open."""
    from data_manager.models import View

    b = client_for(world.b, 'session')
    resp = b.post(f'/api/dm/views?project={world.project.id}', {'project': world.p2.id, 'data': {}}, format='json')
    assert resp.status_code == 403, resp.content
    assert not View.objects.exists()
    resp = b.post(f'/api/dm/views?project={world.project.id}', {'project': world.project.id, 'data': {}}, format='json')
    assert resp.status_code == 201 and View.objects.get().project_id == world.project.id


# --- every other API route -------------------------------------------------------------------


def _api_routes():
    from django.urls import get_resolver
    from rest_framework.views import APIView

    out = []

    def walk(patterns, prefix=''):
        for p in patterns:
            if hasattr(p, 'url_patterns'):
                walk(p.url_patterns, prefix + str(p.pattern))
                continue
            view = getattr(p.callback, 'view_class', None) or getattr(p.callback, 'cls', None)
            if isinstance(view, type) and issubclass(view, APIView):
                out.append((prefix + str(p.pattern), f'{view.__module__}.{view.__name__}'))

    walk(get_resolver().url_patterns)
    return out


def _fill(pattern, world):
    import re

    route = pattern.replace('^', '').replace('$', '').replace('\\Z', '')
    route = re.sub(r'\(\?P<[^>]+>[^)]*\)', '1', route)
    route = re.sub(r'<int:\w+>', str(world.t_a.id if 'tasks' in route else world.project.id), route)
    route = re.sub(r'<(str|path):\w+>', 'x', route)
    return '/' + route


@leak
def test_every_unlisted_api_route_is_closed(world):
    """Any API view not on the annotator allow-list answers 403 to an annotator, for every method.
    Exactly 403, from a URL that resolves to that view: a 404 for another reason would prove nothing."""
    from django.urls import resolve

    from annocrew.middleware import ANNOTATOR_VIEWS

    client = client_for(world.b, 'token')
    open_routes, tested = [], 0
    for pattern, name in _api_routes():
        if name in ANNOTATOR_VIEWS or name in ('core.views.TriggerAPIError', 'projects.api.LabelConfigValidateAPI'):
            continue
        if 'format' in pattern:  # DRF's format-suffix copies of routes tested here anyway
            continue
        url = _fill(pattern, world)
        view = resolve(url.split('?')[0]).func
        view = getattr(view, 'view_class', None) or getattr(view, 'cls', None)
        assert f'{view.__module__}.{view.__name__}' == name, url
        tested += 1
        for method in ('get', 'post', 'patch', 'delete'):
            if (name, method, url) == ('users.api.UserAPI', 'get', '/api/users/'):
                continue  # listed, reduced to the requester: test_member_list_is_only_themselves
            status = getattr(client, method)(url, {}, format='json').status_code
            if status != 403:
                open_routes.append((method, url, name, status))
    assert tested > 50 and open_routes == []


# --- managers --------------------------------------------------------------------------------


def test_manager_sees_everything(world, mgr):
    ids, body = task_ids(mgr.get(f'/api/tasks/?project={world.project.id}'))
    assert ids == world.all_ids and body['total'] == 4
    assert mgr.get(f'/api/tasks/{world.t_a.id}/').status_code == 200
    assert len(mgr.get(f'/api/tasks/{world.t_ab.id}/annotations/').json()) == 1
    assert mgr.get(f'/api/annotations/{world.ann_a.id}/').status_code == 200
    assert mgr.get(f'/api/drafts/{world.draft_a.id}/').status_code == 200
    assert mgr.get(f'/api/predictions/{world.pred_a.id}/').status_code == 200
    assert mgr.get('/data/' + world.files['a']).status_code == 200
    resp = mgr.get(f'/api/projects/{world.project.id}/export?exportType=JSON&download_all_tasks=true')
    assert resp.status_code == 200 and len(json.loads(b''.join(resp.streaming_content) if resp.streaming else resp.content)) == 4


def test_annotator_keeps_own_work(world):
    a = client_for(world.a, 'session')
    ids, _ = task_ids(a.get(f'/api/tasks/?project={world.project.id}'))
    assert ids >= {world.t_a.id, world.t_ab.id}
    assert a.get(f'/api/annotations/{world.ann_a.id}/').status_code == 200
    assert a.get(f'/api/drafts/{world.draft_a.id}/').status_code == 200
    assert a.get('/data/' + world.files['a']).status_code == 200
    resp = a.post(f'/api/tasks/{world.t_a.id}/annotations/', {'result': RESULT}, format='json')
    assert resp.status_code == 201
    # what the 1.23.2 labeling screen sends, as captured in the browser
    body = {'lead_time': 153.0, 'result': RESULT, 'draft_id': 0, 'parent_prediction': None, 'parent_annotation': None,
            'started_at': '2026-12-30T01:13:20.032Z', 'project': str(world.project.id)}  # fmt: skip
    resp = a.post(f'/api/tasks/{world.t_ab.id}/annotations?project={world.project.id}', body, format='json')
    assert resp.status_code == 201, resp.content
