from core.urls import urlpatterns as upstream_urlpatterns
from django.urls import path

from annocrew import views

urlpatterns = [
    path('annocrew/', views.index, name='annocrew-index'),
    path('annocrew/projects/<int:pk>/', views.project, name='annocrew-project'),
    path('annocrew/projects/<int:pk>/agreement/', views.agreement_page, name='annocrew-agreement'),
    path('annocrew/projects/<int:pk>/agreement.csv', views.agreement_csv, name='annocrew-agreement-csv'),
] + upstream_urlpatterns
