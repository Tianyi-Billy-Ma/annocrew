from tasks.mixins import AnnotationMixin as UpstreamAnnotationMixin
from tasks.mixins import TaskMixin as UpstreamTaskMixin

from annocrew.roles import is_annotator


class TaskMixin(UpstreamTaskMixin):
    def has_permission(self, user):
        if is_annotator(user) and not self.annocrew_assignments.filter(user=user).exists():
            return False
        return super().has_permission(user)


class AnnotationMixin(UpstreamAnnotationMixin):
    def has_permission(self, user):
        if is_annotator(user) and not (self.completed_by_id == user.id and self.task.has_permission(user)):
            return False
        return super().has_permission(user)

    @classmethod
    def restricted_to_own_work(cls, user, project):
        return is_annotator(user)


def check_action_permission(user, action, project):
    # Data Manager bulk actions (delete, relabel, predictions, ...) are for managers only; annotators
    # get only next_task (Label All Tasks), which picks from their assigned tasks
    from data_manager.actions import check_action_permission as upstream  # imports tasks.models

    allowed = action.get('id') == 'next_task' if is_annotator(user) else True
    return allowed and upstream(user, action, project)
