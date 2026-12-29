import base64
from urllib.parse import unquote

from django.db.models import TextField
from django.db.models.functions import Cast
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
    'data_manager.api.ProjectActionsAPI': READ,
    'data_manager.api.ViewAPI': READ,
    'ml.api.MLBackendListAPI': READ,
    'labels_manager.api.LabelLinkAPI': READ,  # the labeling screen reads the project's label library  # the Data Manager page reads it; holds no task data
    'data_import.api.UploadedFileResponse': READ,
    'io_storages.proxy_api.TaskResolveStorageUri': READ,
    'users.api.UserWhoAmIAPI': READ,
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


def _api_user(request):
    """The user DRF will authenticate (session, legacy token or JWT); middleware alone only sees sessions."""
    if request.user.is_authenticated:
        return request.user
    try:
        return Request(request, authenticators=[a() for a in api_settings.DEFAULT_AUTHENTICATION_CLASSES]).user
    except APIException:
        return request.user


def _referenced_by(tasks, value):
    """Whether any of `tasks` names `value` (a file path or URI) in its data."""
    # shortcut: substring match on the JSON text; a non-ASCII name is stored \u-escaped and is denied
    return bool(value) and tasks.annotate(_t=Cast('data', TextField())).filter(_t__contains=value).exists()


def _decode_uri(fileuri):
    try:
        return base64.urlsafe_b64decode(fileuri.encode()).decode()
    except Exception:
        return unquote(fileuri)


def _forbidden():
    return JsonResponse({'detail': 'annocrew: not available to annotators'}, status=403)


class AnnotatorGate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        view = getattr(view_func, 'view_class', None) or getattr(view_func, 'cls', None)
        is_api = isinstance(view, type) and issubclass(view, APIView)
        view = view if is_api else view_func
        name = f'{view.__module__}.{getattr(view, "__name__", "")}'
        # other Django pages only render the app shell; their data comes from the API
        if not (is_api or name == 'io_storages.localfiles.views.localfiles_data'):
            return None
        user = _api_user(request)
        if not is_annotator(user):
            return None
        if name == 'data_manager.api.ViewAPI' and request.method == 'POST' and getattr(view_func, 'actions', {}).get('post') == 'create':
            # the Data Manager creates the first tab itself; tabs are shared, so only when there is none yet
            from data_manager.models import View

            project = request.GET.get('project')
            return None if project and not View.objects.filter(project_id=project).exists() else _forbidden()
        if is_api and request.method not in ANNOTATOR_VIEWS.get(name, ()):
            return _forbidden()
        from tasks.models import Task

        if name == 'io_storages.localfiles.views.localfiles_data':
            mine = Task.objects.filter(annocrew_assignments__user=user)
            if not _referenced_by(mine, 'd=' + request.GET.get('d', '')):
                return _forbidden()
        if name == 'data_import.api.UploadedFileResponse':
            mine = Task.objects.filter(annocrew_assignments__user=user)
            if not _referenced_by(mine, 'upload/' + view_kwargs.get('filename', '')):
                return _forbidden()
        if name == 'io_storages.proxy_api.TaskResolveStorageUri':
            task = Task.objects.filter(pk=view_kwargs.get('task_id'), annocrew_assignments__user=user)
            if not _referenced_by(task, _decode_uri(request.GET.get('fileuri', ''))):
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
