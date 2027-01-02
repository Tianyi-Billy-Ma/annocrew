from collections import Counter

from django.db import transaction
from django.db.models import F

from annocrew.models import Assignment


def _locked(tasks):
    """The tasks, locked until the transaction ends, in id order (so two callers cannot deadlock): assignment
    changes to the same tasks then run one after the other. SQLite ignores the lock; it has one writer at a time."""
    return list(tasks.order_by('id').select_for_update(of=('self',)))


@transaction.atomic
def assign(tasks, users):
    """Returns the number of new assignments."""
    tasks = _locked(tasks)
    have = set(Assignment.objects.filter(task__in=tasks, user__in=users).values_list('task_id', 'user_id'))
    new = [Assignment(task=t, user=u) for t in tasks for u in users if (t.id, u.id) not in have]
    Assignment.objects.bulk_create(new, ignore_conflicts=True)
    return len(new)


@transaction.atomic
def unassign(tasks, users):
    """Returns (assignments removed, submitted annotations of those assignments, which stay)."""
    from tasks.models import Annotation

    going = Assignment.objects.filter(task__in=_locked(tasks), user__in=users)
    kept = Annotation.objects.filter(
        task__annocrew_assignments__in=going, task__annocrew_assignments__user_id=F('completed_by_id'),
        was_cancelled=False,
    ).count()  # fmt: skip
    removed, _ = going.delete()
    return removed, kept


@transaction.atomic
def distribute(tasks, annotators, per_task):
    """Give every task `per_task` of `annotators`, topping up existing assignments and always picking
    the least-loaded one not yet on the task. Others already on a task do not count toward per_task.
    Returns the number of assignments made."""
    annotators = sorted(annotators, key=lambda u: u.id)
    per_task = min(per_task, len(annotators))
    tasks = _locked(tasks)  # two managers pressing Evenly at once must not both top up a task
    current = {}
    for task_id, user_id in Assignment.objects.filter(task__in=tasks).values_list('task_id', 'user_id'):
        current.setdefault(task_id, set()).add(user_id)
    load = Counter({u.id: 0 for u in annotators})
    load.update(Assignment.objects.filter(task__in=tasks, user__in=annotators).values_list('user_id', flat=True))
    new = []
    ticked = {u.id for u in annotators}
    for task in tasks:
        on_task = current.setdefault(task.id, set())
        while len(on_task & ticked) < per_task:
            pick = min((u for u in annotators if u.id not in on_task), key=lambda u: (load[u.id], u.id), default=None)
            if pick is None:
                break
            on_task.add(pick.id)
            load[pick.id] += 1
            new.append(Assignment(task=task, user=pick))
    Assignment.objects.bulk_create(new)
    return len(new)


def progress(project, users):
    """Per user: assigned tasks, how many of those they submitted, and how many they only skipped."""
    from tasks.models import Annotation

    assigned = Counter(Assignment.objects.filter(task__project=project).values_list('user_id', flat=True))
    own = Annotation.objects.filter(project=project, task__annocrew_assignments__user_id=F('completed_by_id'))
    submitted = set(own.filter(was_cancelled=False).values_list('completed_by_id', 'task_id'))
    skipped = set(own.filter(was_cancelled=True).values_list('completed_by_id', 'task_id')) - submitted
    done, skip = Counter(u for u, _ in submitted), Counter(u for u, _ in skipped)
    return [
        {'user': u, 'assigned': assigned[u.id], 'done': done[u.id], 'skipped': skip[u.id],
         'remaining': assigned[u.id] - done[u.id] - skip[u.id]}
        for u in users
    ]  # fmt: skip
