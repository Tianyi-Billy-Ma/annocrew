"""The only upstream code annocrew replaces (wraps, calling the original). Counted in the README.

Upstream has no per-user hook at these seven points, so an annotator would otherwise see tasks
assigned to others, or other annotators' work on a task they share, or miss tasks assigned to them, or share one
set of Data Manager tabs (and so filters) with everyone.
"""

import inspect
import os
import re

import data_manager.actions.next_task as next_task_action
import projects.api
import projects.functions.next_task as next_task_functions
from data_manager.api import TaskPagination, ViewAPI
from data_manager.managers import PreparedTaskManager
from data_manager.prepare_params import Filters
from data_manager.serializers import DataManagerTaskSerializer
from django.core.exceptions import ImproperlyConfigured
from tasks.api import AnnotationDraftListAPI, AnnotationsListAPI

from annocrew.roles import is_annotator, visible_tasks

TARGETS = [
    (PreparedTaskManager, 'only_filtered'),
    (DataManagerTaskSerializer, 'to_representation'),
    (TaskPagination, 'paginate_totals_queryset'),
    (AnnotationsListAPI, 'get_queryset'),
    # 1.23.2 narrows drafts in filter_queryset (get_queryset is inherited); develop moved it to get_queryset
    (AnnotationDraftListAPI, next((a for a in ('filter_queryset', 'get_queryset') if a in AnnotationDraftListAPI.__dict__), 'filter_queryset')),
    (next_task_functions, 'get_next_task'),
    (ViewAPI, 'get_queryset'),
]
SUPPORTED = '1.23.2'
# The one override: try another release anyway (the hook checks below still run). The daily develop job sets it.
OVERRIDE = 'ANNOCREW_ALLOW_UNTESTED_LABEL_STUDIO'
# modules that imported get_next_task by name, so the wrapper is bound there too
NEXT_TASK_USERS = (next_task_functions, projects.api, next_task_action)

# Data Manager fields an annotator may filter and sort by: task data and predictions, never fields
# computed from other people's annotations (filtering on those would reveal them).
_SAFE_FIELDS = {
    'id', 'inner_id', 'created_at', 'file_upload', 'storage_filename',
    'total_predictions', 'predictions_score', 'predictions_results', 'predictions_model_versions',
}  # fmt: skip
# Task fields an annotator gets (own work only where it is work). Every other field is blanked, so
# fields upstream adds later stay closed until they are reviewed and listed here. updated_at is not
# listed: anyone's annotation moves it.
TASK_FIELDS = (
    'id', 'inner_id', 'data', 'meta', 'created_at', 'project', 'file_upload', 'storage_filename',
    'overlap', 'queue', 'unique_lock_id', 'predictions', 'total_predictions', 'predictions_results',
    'predictions_score', 'predictions_model_versions',
    # recomputed or filtered below to the annotator's own work:
    'annotations', 'drafts', 'annotators', 'total_annotations', 'cancelled_annotations', 'is_labeled', 'draft_exists',
)  # fmt: skip
_KEEP = ('project', 'view_data', 'request')


def _safe(column):
    name = re.sub(r'^-?(filter:)?(tasks:)?', '', column)
    return name.startswith('data.') or name in _SAFE_FIELDS


def _safe_filter(f):
    """The filter and every filter nested in it (child_filter on 1.23.2, a child_filters list on develop)."""
    children = getattr(f, 'child_filters', None) or [c for c in [getattr(f, 'child_filter', None)] if c]
    return _safe(f.filter) and all(_safe_filter(c) for c in children)


def _own_view(prepare_params):
    """The same view with filters and orderings on annotation-derived fields dropped."""
    update = {'ordering': [o for o in prepare_params.ordering if _safe(o)]}
    if prepare_params.filters:
        items = [f for f in prepare_params.filters.items if _safe_filter(f)]
        update['filters'] = Filters(conjunction=prepare_params.filters.conjunction, items=items) if items else None
    return prepare_params.model_copy(update=update)


def _user(request):
    return getattr(request, 'user', None)


def _author(annotation):
    by = annotation.get('completed_by')
    return by.get('id') if isinstance(by, dict) else by


def own_row(ret, task, user):
    """A serialized task as annotator `user` may see it: listed fields only, and only their own work.
    Used for Data Manager rows (patch 2) and the next-task responses (middleware)."""
    for key, value in ret.items():
        if key not in TASK_FIELDS:  # the blank must not depend on the value (completed_at "" vs null told
            ret[key] = [] if isinstance(value, list) else None  # who submitted); lists stay lists: the front end maps over them
    # shortcut: two queries per row (pages are at most 100 rows); fine for the Data Manager page
    own = list(task.annotations.filter(completed_by=user).values_list('was_cancelled', flat=True))
    if 'annotations' in ret:
        ret['annotations'] = [a for a in ret['annotations'] if _author(a) == user.id]
    if 'annotators' in ret:
        ret['annotators'] = [a for a in ret['annotators'] if (a.get('user_id') if isinstance(a, dict) else a) == user.id]
    if 'draft_exists' in ret:
        ret['draft_exists'] = task.drafts.filter(user=user).exists()
    ret['total_annotations'] = own.count(False)
    ret['cancelled_annotations'] = own.count(True)
    ret['is_labeled'] = False in own
    return ret


REQUEUED = ('Postponed draft queue', 'Skipped queue')  # upstream's queue_info for its two requeues


def _requeued(user, prepared_tasks, project):
    """Upstream's requeue of an annotator's postponed, then skipped (requeue for me) tasks, oldest first,
    without its "nobody has finished it" condition (task.is_labeled), which would reveal others' work."""
    done = user.annotations.filter(was_cancelled=False).values('task')
    queues = [(user.drafts.filter(task__project=project, was_postponed=True), REQUEUED[0])]
    if project.skip_queue == project.SkipQueue.REQUEUE_FOR_ME:
        queues.append((user.annotations.filter(project=project, was_cancelled=True), REQUEUED[1]))
    for rows, queue_info in queues:
        ids = list(rows.exclude(task__in=done).order_by('updated_at').values_list('task_id', flat=True))
        tasks = {t.id: t for t in prepared_tasks.filter(pk__in=ids)}
        task = next((tasks[i] for i in ids if i in tasks), None)
        if task is not None:
            if queue_info == REQUEUED[0]:
                task.allow_postpone = False  # as upstream: a postponed task cannot be postponed again
            return task, queue_info
    return None


def check():
    """Refuses to run on a Label Studio other than the supported release, or one that lacks what isolation needs."""
    import label_studio
    from data_manager import actions
    from tasks.models import Annotation, Task

    from annocrew import mixins

    if label_studio.__version__ != SUPPORTED and not os.environ.get(OVERRIDE):
        raise ImproperlyConfigured(
            f'annocrew supports label-studio {SUPPORTED} only, found {label_studio.__version__}. Install '
            f'label-studio=={SUPPORTED}, or set {OVERRIDE}=1 to try this release at your own risk (see README).'
        )
    # defined by the class or module itself: an inherited method is not the code the wrapper replaces
    missing = [f'{c.__name__}.{a}' for c, a in TARGETS if not callable(c.__dict__.get(a))]
    missing += [f'{m.__name__}.get_next_task' for m in NEXT_TASK_USERS if 'get_next_task' not in m.__dict__]
    if 'assigned_flag' not in inspect.signature(next_task_functions.get_next_task).parameters:
        missing.append('get_next_task(assigned_flag)')
    if not issubclass(Task, mixins.TaskMixin):
        missing.append('settings.TASK_MIXIN (tasks.models.Task does not use it)')
    if not issubclass(Annotation, mixins.AnnotationMixin):
        missing.append('settings.ANNOTATION_MIXIN (tasks.models.Annotation does not use it)')
    if 'DATA_MANAGER_CHECK_ACTION_PERMISSION' not in inspect.getsource(actions):
        missing.append('settings.DATA_MANAGER_CHECK_ACTION_PERMISSION (data_manager.actions does not read it)')
    if missing:
        raise ImproperlyConfigured(
            'annocrew cannot isolate annotators on this Label Studio; missing: ' + ', '.join(missing)
            + f'. Supported: label-studio {SUPPORTED} (see README).'
        )


def apply():
    if getattr(PreparedTaskManager.only_filtered, '_annocrew', False):
        return
    check()

    # 1. The Data Manager list, its counts, next task, label stream history, bulk actions and tab
    #    exports all start from only_filtered: keep only the annotator's assigned tasks.
    only_filtered = PreparedTaskManager.only_filtered

    def only_filtered_assigned(self, prepare_params=None):
        user = _user(getattr(prepare_params, 'request', None))
        if not is_annotator(user):
            return only_filtered(self, prepare_params=prepare_params)
        queryset = only_filtered(self, prepare_params=_own_view(prepare_params))
        restricted = visible_tasks(queryset, user)
        for attr in _KEEP:  # upstream hangs these on the queryset; .filter() clones drop them
            if hasattr(queryset, attr):
                setattr(restricted, attr, getattr(queryset, attr))
        return restricted

    only_filtered_assigned._annocrew = True
    PreparedTaskManager.only_filtered = only_filtered_assigned

    # 2. Task rows (Data Manager list, task detail, next task): show an annotator only their own work.
    to_representation = DataManagerTaskSerializer.to_representation

    def to_representation_own(self, obj):
        ret = to_representation(self, obj)
        user = _user(self.context.get('request'))
        if not is_annotator(user):
            return ret
        return own_row(ret, obj, user)

    DataManagerTaskSerializer.to_representation = to_representation_own

    # 3. The Data Manager header totals: count only the annotator's own annotations.
    paginate_totals = TaskPagination.paginate_totals_queryset

    def paginate_totals_own(self, queryset, request, view=None):
        result = paginate_totals(self, queryset, request, view)
        user = _user(request)
        if is_annotator(user) and getattr(self, 'include_annotation_totals', True):  # absent before 1.24
            from tasks.models import Annotation

            own = Annotation.objects.filter(task__in=queryset.values('id'), completed_by=user, was_cancelled=False)
            self.total_annotations = own.count()
        return result

    TaskPagination.paginate_totals_queryset = paginate_totals_own

    # 4, 5. The annotation and draft lists of a task: only the annotator's own. (The middleware already
    #    refuses tasks not assigned to them; on a shared task upstream 1.23 lists everyone's.)
    def own_only(method, author):
        def own(self, *args):
            queryset = method(self, *args)
            return queryset.filter(**{author: self.request.user}) if is_annotator(self.request.user) else queryset

        return own

    for cls, attr, author in ((AnnotationsListAPI, 'get_queryset', 'completed_by'), (AnnotationDraftListAPI, TARGETS[4][1], 'user')):
        setattr(cls, attr, own_only(getattr(cls, attr), author))

    # 6. The labeling queue (next task, Label All Tasks): an annotator works through every task
    #    assigned to them, even one others already finished. This is upstream's own manual-assignment
    #    mode (assigned_flag), which no Community caller turns on. Their postponed and skipped tasks
    #    come back whether or not someone else finished them (_requeued).
    get_next_task = next_task_functions.get_next_task

    def get_next_task_assigned(user, prepared_tasks, project, dm_queue, assigned_flag=None):
        if not is_annotator(user):
            return get_next_task(user, prepared_tasks, project, dm_queue, assigned_flag)
        task, queue_info = get_next_task(user, prepared_tasks, project, dm_queue, True)
        if task is None or queue_info in REQUEUED:  # nothing fresh left: the requeues are ours alone, since
            # upstream's offer one while nobody has finished it, even a task this annotator then completed
            task, queue_info = _requeued(user, prepared_tasks, project) or (None, queue_info)
        return task, queue_info

    for module in NEXT_TASK_USERS:
        module.get_next_task = get_next_task_assigned

    # 7. Data Manager tabs: each annotator has their own (the Data Manager saves filters into the open
    #    tab); managers keep the shared ones, without every annotator's tabs in their tab bar.
    views = ViewAPI.get_queryset

    def views_by_role(self):
        from django.db.models import Q

        queryset, user = views(self), self.request.user
        if is_annotator(user):
            return queryset.filter(user=user)
        org = user.active_organization
        not_annotators = (Q(user__isnull=True) | Q(user__is_superuser=True) | Q(user_id=getattr(org, 'created_by_id', None))
                          | Q(user__annocrew_manager__isnull=False))  # fmt: skip
        return queryset.filter(not_annotators)

    ViewAPI.get_queryset = views_by_role
