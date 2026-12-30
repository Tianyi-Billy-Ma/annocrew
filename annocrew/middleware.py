import base64
import json
from urllib.parse import parse_qs, unquote, urlsplit

from django.conf import settings
from django.http import JsonResponse
from rest_framework.exceptions import APIException
from rest_framework.request import Request
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from annocrew.roles import is_annotator, is_manager

READ = {'GET', 'HEAD', 'OPTIONS'}
WRITE = READ | {'POST', 'PATCH', 'PUT', 'DELETE'}

# The only API views an annotator may call: what the labeling screen and Data Manager need.
# Everything else (project settings, import, export, storages, webhooks, ML, members, ...) is 403,
# so routes upstream adds later stay closed until they are reviewed and listed here.
ANNOTATOR_VIEWS = {
    'projects.api.ProjectListAPI': READ,
    'projects.api.ProjectCountsListAPI': READ,
    'projects.api.ProjectAPI': READ,
    'projects.api.ProjectNextTaskAPI': READ,
    'projects.api.LabelStreamHistoryAPI': READ,
    'tasks.api.TaskListAPI': READ,
    'tasks.api.TaskAPI': READ,
    'tasks.api.AnnotationsListAPI': READ | {'POST'},
    'tasks.api.AnnotationAPI': WRITE,
    'tasks.api.AnnotationConvertAPI': WRITE,
    'tasks.api.AnnotationDraftListAPI': READ | {'POST'},
    'tasks.api.AnnotationDraftAPI': WRITE,
    'data_manager.api.ProjectColumnsAPI': READ,
    'data_manager.api.ProjectStateAPI': READ,
    'data_manager.api.ProjectActionsAPI': READ | {'POST'},  # POST: only the next_task action (Label All Tasks)
    'data_manager.api.ViewAPI': WRITE,  # only their own tabs (patches.py); body checked in process_view
    'ml.api.MLBackendListAPI': READ,
    'labels_manager.api.LabelLinkAPI': READ,  # the labeling screen reads the project's label library
    'data_import.api.UploadedFileResponse': READ,
    'io_storages.localfiles.views.localfiles_data': READ,
    'io_storages.proxy_api.TaskResolveStorageUri': READ,
    'users.api.UserWhoAmIAPI': READ,
    'users.api.UserAPI.list': READ,  # GET /api/users only, reduced to the requester (see process_view)
    'users.api.UserHotkeysAPI': WRITE,
    'users.api.UserGetTokenAPI': READ,
    'users.api.UserResetTokenAPI': WRITE,
    'users.api.UserStepUpAPI': WRITE,
    'users.product_tours.api.ProductTourAPI': WRITE,
    'organizations.api.OrganizationAPI': READ,
    'session_policy.api.SessionTimeoutPolicyView': READ,
    'jwt_auth.views.JWTSettingsAPI': READ,
    'jwt_auth.views.LSAPITokenView': WRITE,
    'jwt_auth.views.LSAPITokenRotateView': WRITE,
    'jwt_auth.views.LSTokenBlacklistView': WRITE,
    'jwt_auth.views.DecoratedTokenRefreshView': WRITE,
}


# What annotators may send when they write an annotation or a draft. Anything else is dropped, so
# fields upstream adds later cannot be used to attribute or place work. Fields that say whose work it
# is and where it belongs (completed_by, user, updated_by, task, project) may only carry their true
# value; on create, completed_by is always the requester.
ANNOTATION_BODY = {'result', 'lead_time', 'was_cancelled', 'draft_id', 'started_at', 'parent_prediction',
                   'parent_annotation', 'unique_id'}  # fmt: skip
DRAFT_BODY = {'result', 'lead_time', 'was_postponed', 'started_at'}
VIEW_BODY = {'data', 'ordering', 'order', 'selected_items', 'filter_group', 'project'}  # a tab, never its owner
WORK_VIEWS = {
    'tasks.api.AnnotationsListAPI': 'annotation-create',
    'tasks.api.AnnotationAPI': 'annotation',
    'tasks.api.AnnotationDraftListAPI': 'draft-create',
    'tasks.api.AnnotationDraftAPI': 'draft',
}
# Response fields an annotator does not get (organization: the invite token and member ids)
ORGANIZATION_FIELDS = {'id', 'title', 'created_at', 'updated_at'}
PROJECT_SECRETS = {'task_data_login', 'task_data_password'}
NEXT_TASK_VIEWS = {'projects.api.ProjectNextTaskAPI', 'data_manager.api.ProjectActionsAPI'}


def _api_user(request):
    """The user DRF will authenticate (session, legacy token or JWT); middleware alone only sees sessions."""
    if request.user.is_authenticated:
        return request.user
    try:
        return Request(request, authenticators=[a() for a in api_settings.DEFAULT_AUTHENTICATION_CLASSES]).user
    except APIException:
        return request.user


def _strings(value):
    """Every string in a task's data, however deeply nested."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _file_refs(value):
    """What a task data value points to: itself as a storage URI, its decoded URL path (an upload) and,
    for a local-files URL, its decoded d= parameter. Free text that mentions a path points to nothing."""
    url, prefix = urlsplit(value), settings.FORCE_SCRIPT_NAME or ''
    path = unquote(url.path)
    path = path[len(prefix):] if prefix and path.startswith(prefix + '/') else path  # served under a subpath
    yield 'uri', value
    yield 'path', path
    if path == '/data/local-files/':
        yield from (('local', d) for d in parse_qs(url.query).get('d', []))


def _referenced_by(tasks, kind, ref):
    """Whether any of `tasks` has a data value that points exactly at `ref`."""
    # shortcut: reads every assigned task's data per file request; add a file-reference index if
    #   annotators get tens of thousands of tasks each
    refs = (r for data in tasks.values_list('data', flat=True).iterator() for v in _strings(data) for r in _file_refs(v))
    return bool(ref) and (kind, ref) in refs


def _decode_uri(fileuri):
    try:
        return base64.urlsafe_b64decode(fileuri.encode()).decode()
    except Exception:
        return unquote(fileuri)


def _forbidden(detail='not available to annotators'):
    return JsonResponse({'detail': f'annocrew: {detail}'}, status=403)


def _json_body(request):
    """The request's JSON object, {} when empty, or None when it is not a JSON object."""
    if not request.body:
        return {}
    if request.content_type != 'application/json':
        return None
    try:
        body = json.loads(request.body)
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _check_work(request, user, kind, kwargs):
    """Annotation and draft routes: the annotator's own work on their own tasks, attributed to them."""
    from tasks.models import Annotation, AnnotationDraft, Prediction, Task

    if kind.endswith('-create'):
        task = Task.objects.filter(pk=kwargs.get('pk'), annocrew_assignments__user=user).first()
        if task is None:
            return _forbidden('task not assigned to you')
        link = kwargs.get('annotation_id')  # /api/tasks/<id>/annotations/<id>/drafts
        if link and not Annotation.objects.filter(pk=link, task=task, completed_by=user).exists():
            return _forbidden('not your annotation')
    else:
        model, author = (Annotation, 'completed_by') if kind == 'annotation' else (AnnotationDraft, 'user')
        obj = model.objects.filter(pk=kwargs.get('pk'), **{author: user}).select_related('task').first()
        if obj is None:
            return _forbidden('not your work')
        task = obj.task
    if request.method not in ('POST', 'PUT', 'PATCH'):
        return None
    body = _json_body(request)
    if body is None:
        return _forbidden('send a JSON object')
    draft = kind.startswith('draft')
    true = {'task': task.id, 'project': task.project_id, 'updated_by': user.id, 'user' if draft else 'completed_by': user.id}
    if kind == 'annotation-create':
        body.pop('completed_by', None)  # upstream then sets the requester
    for key, value in true.items():
        if key in body and str(body[key]) != str(value):  # the labeling screen sends "project": "1"
            return _forbidden(f'"{key}" cannot be set')
    if body.get('ground_truth'):
        return _forbidden('"ground_truth" is for managers')
    own = Annotation.objects.filter(task=task, completed_by=user)
    for key, allowed in (('parent_annotation', own), ('annotation', own), ('parent_prediction', Prediction.objects.filter(task=task))):
        if body.get(key) is not None and not allowed.filter(pk=body[key]).exists():
            return _forbidden(f'"{key}" must be on the same task and yours')
    keep = DRAFT_BODY if draft else ANNOTATION_BODY
    request._body = json.dumps({k: v for k, v in body.items() if k in keep}).encode()
    request.META['CONTENT_LENGTH'] = str(len(request._body))
    return None


NO_TAB = 2147483647  # the largest id an integer key holds: a tab that never exists


def _tab_id(value):
    try:
        return int(value) > 0  # upstream reads 0 or less as "no tab"
    except (TypeError, ValueError):
        return False


def _hide_tabs(request, user):
    """A tab id the annotator cannot list becomes one that does not exist, in the query or the JSON body,
    so upstream answers exactly as for a missing tab and does not reveal that it exists. Other bodies
    never reach a view that reads a tab id: refused on GET in process_view, and by the views that take
    a POST (only JSON is let through to them)."""
    from data_manager.models import View

    body = _json_body(request) or {}  # parsed, so an escaped key ("vi\u0065w") is seen as upstream sees it
    if not any(_tab_id(v) for v in request.GET.getlist('view')) and not _tab_id(body.get('view')):
        return
    listed = {str(i) for i in View.objects.filter(user=user, project__organization=user.active_organization).values_list('id', flat=True)}
    if any(_tab_id(v) and v not in listed for v in request.GET.getlist('view')):
        request.GET = request.GET.copy()
        request.GET.setlist('view', [str(NO_TAB)])
    if _tab_id(body.get('view')) and str(body['view']) not in listed:
        body['view'] = NO_TAB
        request._body = json.dumps(body).encode()
        request.META['CONTENT_LENGTH'] = str(len(request._body))


def _check_tab(request, user, kwargs, body):
    """A tab is created in, and stays in, a project of the annotator's organization; it is always theirs."""
    from data_manager.models import View
    from projects.models import Project

    if body is None:
        return _forbidden('send a JSON object')
    if 'pk' in kwargs:
        project = View.objects.filter(pk=kwargs['pk'], user=user).values_list('project_id', flat=True).first()
        if project is None:
            return None  # not their tab: upstream answers 404 (patches.py narrows the tab list)
    else:
        project = request.GET.get('project')
        if not Project.objects.filter(pk=project or 0, organization=user.active_organization).exists():
            return _forbidden('"project" must be a project of your organization')
        body.setdefault('project', project)
    if str(body.get('project', project)) != str(project):
        return _forbidden('"project" cannot be changed')
    request._body = json.dumps({k: v for k, v in body.items() if k in VIEW_BODY}).encode()
    request.META['CONTENT_LENGTH'] = str(len(request._body))
    return None


def _strip(data, view, user):
    """The response as the annotator may see it; None when it must not be sent at all."""
    if view in NEXT_TASK_VIEWS:
        from tasks.models import Task

        from annocrew.patches import own_row

        task = Task.objects.filter(pk=data.get('id'), annocrew_assignments__user=user).first() if isinstance(data, dict) else None
        return None if task is None else own_row(data, task, user)
    if view == 'users.api.UserAPI':  # the member list, reduced to the annotator themselves
        return [u for u in data if isinstance(u, dict) and u.get('id') == user.id] if isinstance(data, list) else []
    if view == 'organizations.api.OrganizationAPI' and isinstance(data, dict):
        return {k: v for k, v in data.items() if k in ORGANIZATION_FIELDS}
    projects = data.get('results', [data]) if isinstance(data, dict) else data
    for p in projects if isinstance(projects, list) else ():
        for key in PROJECT_SECRETS & set(p if isinstance(p, dict) else ()):
            p[key] = None
    return data


class AnnotatorGate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        view = getattr(request, '_annocrew_strip', None)
        if view and response.status_code == 200 and response.get('Content-Type', '').startswith('application/json'):
            data = _strip(json.loads(response.content), view, request._annocrew_user)
            if data is None:
                return _forbidden('task not assigned to you')
            response.content = json.dumps(data)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        view = getattr(view_func, 'view_class', None) or getattr(view_func, 'cls', None)
        # other Django pages only render the app shell; their data comes from the API
        if not (isinstance(view, type) and issubclass(view, APIView)):
            return None
        name = f'{view.__module__}.{view.__name__}'  # function views: DRF's api_view names the class after them
        user = _api_user(request)
        if not is_annotator(user):
            return None
        if name == 'users.api.UserAPI' and request.method == 'GET' and 'pk' not in view_kwargs:
            name = 'users.api.UserAPI.list'  # the Data Manager reads it for avatars; answered with only themselves
        if request.method not in ANNOTATOR_VIEWS.get(name, ()):
            return _forbidden()
        if request.method in READ and request.body:  # upstream reads a body on GET too; the front end never sends one
            return _forbidden('a GET request carries no body')
        _hide_tabs(request, user)
        if request.method not in READ:
            body = _json_body(request)
            # the view reads the project from the query, a serializer may read it from the body: they must agree
            if body and 'project' in body and 'project' in request.GET and str(body['project']) != request.GET['project']:
                return _forbidden('"project" differs from the open project')
        if name == 'data_manager.api.ViewAPI' and getattr(view_func, 'actions', {}).get(request.method.lower()) in ('create', 'update', 'partial_update'):
            return _check_tab(request, user, view_kwargs, body)
        if name == 'data_manager.api.ProjectActionsAPI' and request.method == 'POST':
            if request.GET.getlist('id') != ['next_task'] or body is None or body.get('id', 'next_task') != 'next_task':
                return _forbidden('only the next_task action is open to annotators')
            request._annocrew_strip, request._annocrew_user = name, user
        if name in WORK_VIEWS:
            return _check_work(request, user, WORK_VIEWS[name], view_kwargs)
        if name in ('organizations.api.OrganizationAPI', 'projects.api.ProjectAPI', 'projects.api.ProjectListAPI',
                    'users.api.UserAPI.list', 'projects.api.ProjectNextTaskAPI'):  # fmt: skip
            request._annocrew_strip, request._annocrew_user = name.removesuffix('.list'), user
        from tasks.models import Task

        if name == 'io_storages.localfiles.views.localfiles_data':
            mine = Task.objects.filter(annocrew_assignments__user=user)
            if not _referenced_by(mine, 'local', request.GET.get('d', '')):
                return _forbidden()
        if name == 'data_import.api.UploadedFileResponse':
            mine = Task.objects.filter(annocrew_assignments__user=user)
            if not _referenced_by(mine, 'path', '/data/upload/' + view_kwargs.get('filename', '')):
                return _forbidden()
        if name == 'io_storages.proxy_api.TaskResolveStorageUri':
            task = Task.objects.filter(pk=view_kwargs.get('task_id'), annocrew_assignments__user=user)
            if not _referenced_by(task, 'uri', _decode_uri(request.GET.get('fileuri', ''))):
                return _forbidden()
        return None


class ManagerLink:
    """Adds a link to the annocrew pages on Label Studio's own pages, for managers."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            not request.path.startswith('/annocrew/')
            and response.get('Content-Type', '').startswith('text/html')
            and not getattr(response, 'streaming', False)
            and is_manager(request.user)
            and b'</body>' in response.content
        ):
            link = (
                # the onclick is a full page load: Label Studio's client-side router would swallow the click
                '<a href="/annocrew/" onclick="window.location.assign(this.href); return false;" style="position:fixed;right:16px;bottom:16px;z-index:9999;'
                'background:#1f2937;color:#fff;padding:8px 14px;border-radius:6px;font:14px sans-serif;'
                'text-decoration:none">Team: assign &amp; agreement</a></body>'
            )
            response.content = response.content.replace(b'</body>', link.encode(), 1)
        return response
