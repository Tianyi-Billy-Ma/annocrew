import csv
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, HttpResponseForbidden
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
        member = next(u for u in _members(org) if str(u.id) == request.POST['user'])
        if request.POST.get('role') == 'manager':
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
    message = None
    if request.method == 'POST':
        chosen = [u for u in annotators if str(u.id) in request.POST.getlist('annotators')]
        action = request.POST.get('action')
        if action == 'distribute':
            per_task = max(1, int(request.POST.get('per_task') or 1))
            made = assignment.distribute(project.tasks.all(), chosen, per_task)
            message = f'Made {made} assignments ({min(per_task, len(chosen))} annotators per task).'
        else:
            tasks = project.tasks.filter(id__in=request.POST.getlist('tasks'))
            (assignment.assign if action == 'assign' else assignment.unassign)(tasks, chosen)
            message = f'{"Assigned" if action == "assign" else "Unassigned"} {tasks.count()} tasks.'
    # shortcut: the task table shows the first 500 tasks; use "evenly" for larger projects
    tasks = list(project.tasks.order_by('id').prefetch_related('annocrew_assignments__user')[:500])
    rows = [{'task': t, 'text': str(next(iter(t.data.values()), ''))[:80],
             'users': [a.user.email for a in t.annocrew_assignments.all()]} for t in tasks]  # fmt: skip
    context = {
        'project': project, 'annotators': annotators, 'rows': rows, 'message': message,
        'progress': assignment.progress(project, annotators), 'total_tasks': project.tasks.count(),
    }  # fmt: skip
    return render(request, 'annocrew/project.html', context)


def _threshold(request):
    try:
        return min(1.0, max(0.01, float(request.GET.get('iou', 0.5))))
    except ValueError:
        return 0.5


@manager_only
def agreement_page(request, pk):
    project = _project(request, pk)
    threshold = _threshold(request)
    reports = agreement.compute(agreement.project_annotations(project), iou_threshold=threshold)
    return render(request, 'annocrew/agreement.html', {'project': project, 'reports': reports, 'iou': threshold})


@manager_only
def agreement_csv(request, pk):
    project = _project(request, pk)
    reports = agreement.compute(agreement.project_annotations(project), iou_threshold=_threshold(request))
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="agreement-project-{project.id}.csv"'
    writer = csv.writer(response)
    writer.writerow(agreement.CSV_HEADER)
    writer.writerows(agreement.csv_rows(reports))
    return response
