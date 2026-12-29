"""Stage 1: annotator B cannot read or change what is assigned to annotator A; managers see everything.

Every `leak` test fails on plain Community (run with --ds=tests.settings_off, where they are strict xfail).
"""

import json

import pytest

from tests.fixtures import RESULT, client_for, world  # noqa: F401

AUTHS = ['session', 'token', 'jwt']
leak = pytest.mark.leak
DENIED = (403, 404)


@pytest.fixture(params=AUTHS)
def b(request, world):
    return client_for(world.b, request.param)


@pytest.fixture(params=AUTHS)
def mgr(request, world):
    return client_for(world.manager, request.param)


def task_ids(resp):
    assert resp.status_code == 200, resp.content
    body = resp.json()
    return {t['id'] for t in body['tasks']}, body


# --- tasks ---------------------------------------------------------------------------------------


@leak
def test_task_detail(world, b):
    assert b.get(f'/api/tasks/{world.t_a.id}/').status_code in DENIED
    assert b.get(f'/api/tasks/{world.t_b.id}/').status_code == 200


@leak
def test_task_change_and_delete(world, b):
    assert b.patch(f'/api/tasks/{world.t_a.id}/', {'data': {'text': 'x'}}, format='json').status_code in DENIED
    assert b.delete(f'/api/tasks/{world.t_a.id}/').status_code in DENIED
    world.t_a.refresh_from_db()
    assert world.t_a.data['text'] == 'A only'


@leak
def test_data_manager_list_and_counts(world, b):
    ids, body = task_ids(b.get(f'/api/tasks/?project={world.project.id}'))
    assert ids == world.b_ids
    assert body['total'] == 2
    assert body['total_annotations'] == 0  # A's annotation on the shared task is not counted for B


@leak
def test_project_task_list(world, b):
    resp = b.get(f'/api/projects/{world.project.id}/tasks/')
    assert resp.status_code in DENIED or {t['id'] for t in resp.json()} <= world.b_ids


@leak
def test_data_manager_list_hides_other_annotations(world, b):
    _, body = task_ids(b.get(f'/api/tasks/?project={world.project.id}&fields=all'))
    shared = next(t for t in body['tasks'] if t['id'] == world.t_ab.id)
    assert shared['total_annotations'] == 0
    assert world.a.email not in json.dumps(shared)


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


@leak
def test_next_task(world, b):
    seen = set()
    for _ in range(4):
        resp = b.get(f'/api/projects/{world.project.id}/next/')
        if resp.status_code != 200:
            break
        seen.add(resp.json()['id'])
        b.post(f'/api/tasks/{resp.json()["id"]}/annotations/', {'result': RESULT}, format='json')
    assert seen and seen <= world.b_ids


# --- annotations, drafts, predictions --------------------------------------------------------


@leak
def test_annotation_list(world, b):
    assert b.get(f'/api/tasks/{world.t_a.id}/annotations/').status_code in DENIED
    resp = b.get(f'/api/tasks/{world.t_ab.id}/annotations/')
    assert resp.status_code == 200 and resp.json() == []


@leak
def test_shared_task_detail_hides_other_annotations(world, b):
    body = b.get(f'/api/tasks/{world.t_ab.id}/').json()
    assert body['annotations'] == [] and body.get('drafts', []) == []


@leak
def test_annotation_detail_and_change(world, b):
    for ann in (world.ann_a, world.ann_a_shared):
        assert b.get(f'/api/annotations/{ann.id}/').status_code in DENIED
        assert b.patch(f'/api/annotations/{ann.id}/', {'result': []}, format='json').status_code in DENIED
        assert b.delete(f'/api/annotations/{ann.id}/').status_code in DENIED
    world.ann_a.refresh_from_db()
    assert world.ann_a.result == RESULT


@leak
def test_create_annotation_on_others_task(world, b):
    resp = b.post(f'/api/tasks/{world.t_a.id}/annotations/', {'result': RESULT}, format='json')
    assert resp.status_code in DENIED
    assert world.t_a.annotations.count() == 1


@leak
def test_drafts(world, b):
    for draft in (world.draft_a, world.draft_a_shared):
        assert b.get(f'/api/drafts/{draft.id}/').status_code in DENIED
        assert b.patch(f'/api/drafts/{draft.id}/', {'result': []}, format='json').status_code in DENIED
    assert b.get(f'/api/tasks/{world.t_a.id}/drafts').status_code in DENIED
    resp = b.get(f'/api/tasks/{world.t_ab.id}/drafts')
    assert resp.status_code in DENIED or resp.json() == []


@leak
def test_predictions(world, b):
    assert b.get(f'/api/predictions/{world.pred_a.id}/').status_code in DENIED
    resp = b.get(f'/api/predictions/?task={world.t_a.id}')
    assert resp.status_code in DENIED or resp.json() == []
    resp = b.get(f'/api/predictions/?project={world.project.id}')
    assert resp.status_code in DENIED or resp.json() == []


# --- bulk actions, export, files -------------------------------------------------------------


@leak
def test_bulk_actions(world, b):
    body = {'selectedItems': {'all': True, 'excluded': []}}
    for action in ('delete_tasks', 'delete_tasks_annotations', 'delete_tasks_predictions'):
        b.post(f'/api/dm/actions?id={action}&project={world.project.id}', body, format='json')
    assert world.project.tasks.count() == 4
    assert world.t_a.annotations.count() == 1 and world.t_a.predictions.count() == 1


@leak
def test_export(world, b):
    assert b.get(f'/api/projects/{world.project.id}/export?exportType=JSON').status_code in DENIED
    assert b.get(f'/api/projects/{world.project.id}/export/files').status_code in DENIED


@leak
def test_export_snapshots(world, b):
    from data_export.models import Export

    snap = Export.objects.create(project=world.project, created_by=world.manager, title='s')
    assert b.get(f'/api/projects/{world.project.id}/exports/').status_code in DENIED
    assert b.post(f'/api/projects/{world.project.id}/exports/', {}, format='json').status_code in DENIED
    assert b.get(f'/api/projects/{world.project.id}/exports/{snap.id}').status_code in DENIED
    assert b.get(f'/api/projects/{world.project.id}/exports/{snap.id}/download').status_code in DENIED
    assert Export.objects.count() == 1


@leak
def test_uploaded_files(world, b):
    assert b.get('/data/' + world.files['a']).status_code in DENIED
    assert b.get('/data/' + world.files['b']).status_code == 200


@leak
def test_local_storage_files(world, b, settings, tmp_path):
    from io_storages.localfiles.models import LocalFilesImportStorage

    settings.LOCAL_FILES_SERVING_ENABLED = True
    settings.LOCAL_FILES_DOCUMENT_ROOT = str(tmp_path)
    (tmp_path / 'local').mkdir()
    for who, task in (('a', world.t_a), ('b', world.t_b)):
        (tmp_path / 'local' / f'{who}.txt').write_text(who)
        task.data['local'] = f'/data/local-files/?d=local/{who}.txt'
        task.save()
    LocalFilesImportStorage.objects.create(project=world.project, path=str(tmp_path / 'local'))
    assert b.get('/data/local-files/?d=local/a.txt').status_code in DENIED


@leak
def test_webhooks_closed(world, b):
    hook = {'url': 'https://example.com/hook', 'send_payload': True, 'project': world.project.id}
    assert b.post('/api/webhooks/', hook, format='json').status_code in DENIED


@leak
def test_project_settings_closed(world, b):
    resp = b.patch(f'/api/projects/{world.project.id}/', {'title': 'mine'}, format='json')
    assert resp.status_code in DENIED
    assert b.get(f'/api/projects/{world.project.id}/tasks/data-column/?column=text').status_code in DENIED


@leak
def test_data_manager_tabs(world):
    """Tabs are shared per project: an annotator may create the first one (the Data Manager does that
    on first load), but not add to or change the manager's tabs."""
    b = client_for(world.b, 'session')
    url = f'/api/dm/views?project={world.project.id}'
    resp = b.post(url, {'project': world.project.id, 'data': {}}, format='json')
    assert resp.status_code == 201
    assert b.post(url, {'project': world.project.id, 'data': {}}, format='json').status_code == 403
    assert b.patch(f'/api/dm/views/{resp.json()["id"]}?project={world.project.id}', {'data': {}}, format='json').status_code == 403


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
    """Any API view not on the annotator allow-list answers 403 to an annotator, for every method."""
    from annocrew.middleware import ANNOTATOR_VIEWS

    client = client_for(world.b, 'token')
    open_routes = []
    for pattern, name in _api_routes():
        if name in ANNOTATOR_VIEWS or name in ('core.views.TriggerAPIError', 'projects.api.LabelConfigValidateAPI'):
            continue
        url = _fill(pattern, world)
        for method in ('get', 'post', 'patch', 'delete'):
            status = getattr(client, method)(url, {}, format='json').status_code
            if status not in (401, 403, 404, 405):
                open_routes.append((method, url, name, status))
    assert open_routes == []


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
