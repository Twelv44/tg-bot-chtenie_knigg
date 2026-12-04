from django.urls import path
from . import views

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('events/', views.events, name='panel_events'),
    path('system/', views.events, {'system': True}, name='panel_system'),
    path('users/', views.users, name='panel_users'),
    path('users/<int:pk>/', views.user_detail, name='panel_user'),
    path('users/<int:pk>/toggle/', views.toggle_user, name='toggle_user'),
    path('users/<int:pk>/<str:kind>/<int:object_pk>/edit/', views.edit_object, name='panel_edit'),
    path('users/<int:pk>/<str:kind>/<int:object_pk>/delete/', views.edit_object, {'delete': True}, name='panel_delete'),
    path('panel/api/overview/', views.overview_api, name='panel_api'),
]
