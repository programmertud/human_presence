from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    # Authentication
    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='monitoring/login.html',
            redirect_authenticated_user=True,
        ),
        name='login',
    ),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),

    # Web Pages
    path('', views.dashboard_view, name='dashboard'),
    path('events/', views.events_view, name='events'),
    path('devices/', views.devices_view, name='devices'),
    path('notifications/', views.notifications_view, name='notifications'),
    path('reports/', views.reports_view, name='reports'),
    path('settings/', views.settings_view, name='settings'),

    # Device REST APIs
    path('api/presence/', views.api_presence, name='api_presence'),
    path('api/heartbeat/', views.api_heartbeat, name='api_heartbeat'),
    path('api/notifications/', views.api_notifications, name='api_notifications'),

    # Dashboard & Reporting APIs
    path('api/dashboard/', views.api_dashboard, name='api_dashboard'),
    path('api/events/', views.api_events, name='api_events'),
    path('api/statistics/', views.api_statistics, name='api_statistics'),
]
