"""The only upstream code annocrew replaces (wraps, calling the original). Counted in the README.

Upstream has no per-user hook at these three points, so an annotator would otherwise see tasks
assigned to others, or other annotators' work on a task they share.
"""

import re

from data_manager.api import TaskPagination
from data_manager.managers import PreparedTaskManager
from data_manager.prepare_params import Filters
from data_manager.serializers import DataManagerTaskSerializer

from annocrew.roles import is_annotator, visible_tasks

# Data Manager fields an annotator may filter and sort by: task data and predictions, never fields
# computed from other people's annotations (filtering on those would reveal them).
_SAFE_FIELDS = {
    'id', 'inner_id', 'created_at', 'file_upload', 'storage_filename',
    'total_predictions', 'predictions_score', 'predictions_results', 'predictions_model_versions',
}  # fmt: skip
# Row fields computed from every annotator's work; an annotator gets them blanked.
_OTHERS_WORK = ('annotations_results', 'annotations_ids', 'avg_lead_time', 'completed_at', 'agreement')
_KEEP = ('project', 'view_data', 'request')


def _safe(column):
    name = re.sub(r'^-?(filter:)?(tasks:)?', '', column)
    return name.startswith('data.') or name in _SAFE_FIELDS


def _own_view(prepare_params):
    """The same view with filters and orderings on annotation-derived fields dropped."""
    update = {'ordering': [o for o in prepare_params.ordering if _safe(o)]}
    if prepare_params.filters:
        items = [
            f for f in prepare_params.filters.items if _safe(f.filter) and all(_safe(c.filter) for c in f.child_filters)
        ]
        update['filters'] = Filters(conjunction=prepare_params.filters.conjunction, items=items) if items else None
    return prepare_params.model_copy(update=update)


def _user(request):
    return getattr(request, 'user', None)


def _author(annotation):
    by = annotation.get('completed_by')
    return by.get('id') if isinstance(by, dict) else by


def apply():
    if getattr(PreparedTaskManager.only_filtered, '_annocrew', False):
        return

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
        # shortcut: one query per row (pages are at most 100 rows); fine for the Data Manager page
        own = list(obj.annotations.filter(completed_by=user).values_list('was_cancelled', flat=True))
        if 'annotations' in ret:
            ret['annotations'] = [a for a in ret['annotations'] if _author(a) == user.id]
        if 'annotators' in ret:
            ret['annotators'] = [a for a in ret['annotators'] if (a.get('user_id') if isinstance(a, dict) else a) == user.id]
        ret['total_annotations'] = own.count(False)
        ret['cancelled_annotations'] = own.count(True)
        ret['is_labeled'] = False in own
        ret['updated_by'] = []
        for key in _OTHERS_WORK:
            if key in ret:
                ret[key] = None
        return ret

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
