from django.http import HttpResponse


def index(request):
    return HttpResponse('annocrew')


project = agreement_csv = index
