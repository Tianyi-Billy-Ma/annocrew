import csv
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from annocrew import agreement, assignment
from annocrew.models import Manager
from annocrew.roles import is_manager


def manager_only(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), '/user/login/')
        if not is_manager(request.user):
            return HttpResponseForbidden('annocrew pages are for managers')
        return view(request, *args, **kwargs)

    wrapper._dont_enforce_csrf_checks = False  # upstream's DisableCSRF middleware reads this: check CSRF here
    return wrapper


def _members(org):
    from users.models import User

    ids = org.members.filter(deleted_at__isnull=True).values('user_id')
    return list(User.objects.filter(id__in=ids).order_by('email'))


def _project(request, pk):
    from projects.models import Project

    return get_object_or_404(Project, pk=pk, organization=request.user.active_organization)


@manager_only
def index(request):
    from projects.models import Project

    org = request.user.active_organization
    if request.method == 'POST':
        member = next((u for u in _members(org) if str(u.id) == request.POST.get('user')), None)
        if member is None or request.POST.get('role') not in ('manager', 'annotator'):
            return HttpResponseBadRequest('annocrew: pick a member of this organization and a role')
        if request.POST['role'] == 'manager':
            Manager.objects.get_or_create(user=member)
        else:
            Manager.objects.filter(user=member).delete()
        return redirect('annocrew-index')
    members = [{'user': u, 'manager': is_manager(u), 'owner': org.created_by_id == u.id} for u in _members(org)]
    projects = Project.objects.filter(organization=org).order_by('-id')
    return render(request, 'annocrew/index.html', {'projects': projects, 'members': members})


@manager_only
def project(request, pk):
    project = _project(request, pk)
    members = _members(request.user.active_organization)
    annotators = [u for u in members if not is_manager(u)]
    message, status = None, 200
    if request.method == 'POST':
        message, status = _change_assignments(request, project, annotators)
    # shortcut: the task table shows the first 500 tasks; use "evenly" for larger projects
    tasks = list(project.tasks.order_by('id').prefetch_related('annocrew_assignments__user')[:500])
    rows = [{'task': t, 'text': str(next(iter(t.data.values()), ''))[:80],
             'users': [a.user.email for a in t.annocrew_assignments.all()]} for t in tasks]  # fmt: skip
    context = {
        'project': project, 'annotators': annotators, 'rows': rows, 'message': message, 'error': status != 200,
        'progress': assignment.progress(project, annotators), 'total_tasks': project.tasks.count(),
    }  # fmt: skip
    return render(request, 'annocrew/project.html', context, status=status)


def _plural(n, word):
    return f'{n} {word}{"" if n == 1 else "s"}'


def _change_assignments(request, project, annotators):
    """Applies the form; returns (message, HTTP status)."""
    ticked = request.POST.getlist('annotators')
    chosen = [u for u in annotators if str(u.id) in ticked]
    if len(chosen) != len(set(ticked)):
        return 'Only annotators can be assigned: one of the ticked people is not an annotator in this organization.', 400
    if not chosen:
        return 'Tick at least one annotator.', 400
    action = request.POST.get('action')
    if action == 'distribute':
        try:
            per_task = int(request.POST.get('per_task', ''))
        except ValueError:
            per_task = 0
        if per_task < 1:
            return 'Annotators per task must be a whole number of at least 1.', 400
        made = assignment.distribute(project.tasks.all(), chosen, per_task)
        return f'Made {_plural(made, "assignment")} ({min(per_task, len(chosen))} of the ticked annotators per task).', 200
    try:
        tasks = project.tasks.filter(id__in=[int(t) for t in request.POST.getlist('tasks')])
    except ValueError:
        return 'Task ids must be whole numbers.', 400
    if action == 'assign':
        return f'Made {_plural(assignment.assign(tasks, chosen), "assignment")}.', 200
    if action == 'unassign':
        removed, kept = assignment.unassign(tasks, chosen)
        message = f'Removed {_plural(removed, "assignment")}.'
        if kept:
            message += (f' {_plural(kept, "submitted annotation")} on those tasks are kept, but no longer counted in '
                        'progress or agreement, and their authors no longer see them. Assign the tasks again to bring them back.')
        return message, 200
    return 'Unknown action.', 400


def _threshold(request):
    try:
        return min(1.0, max(0.01, float(request.GET.get('iou', 0.5))))
    except ValueError:
        return 0.5


@manager_only
def agreement_page(request, pk):
    project = _project(request, pk)
    threshold = _threshold(request)
    reports = agreement.project_report(project, iou_threshold=threshold)
    return render(request, 'annocrew/agreement.html', {'project': project, 'reports': reports, 'iou': threshold})


@manager_only
def agreement_csv(request, pk):
    project = _project(request, pk)
    reports = agreement.project_report(project, iou_threshold=_threshold(request))
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="agreement-project-{project.id}.csv"'
    writer = csv.writer(response)
    writer.writerow(agreement.CSV_HEADER)
    writer.writerows(agreement.csv_rows(reports))
    return response
