from django.urls import path
from . import views

app_name = 'core'

urlpatterns = [
    path('', views.welcome_view, name='welcome'),
    path('welcome/', views.welcome_view, name='welcome'),
    path('health', views.health_check, name='health'),
    path('health/', views.health_check, name='health_slash'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('settings/company/', views.company_settings_view, name='company_settings'),
    path('settings/payment-method/ajax/', views.payment_method_ajax_view, name='payment_method_ajax'),
    path('settings/system/', views.system_settings_view, name='system_settings'),
    path('notifications/', views.notifications_view, name='notifications'),
    path('notifications/read/<uuid:notification_id>/', views.mark_notification_read, name='mark_notification_read'),
    path('activity-logs/', views.activity_logs_view, name='activity_logs'),
    path('activity-logs/delete-all/', views.delete_all_activity_logs, name='delete_all_activity_logs'),
    path('activity-logs/delete-old/', views.delete_old_activity_logs, name='delete_old_activity_logs'),
    path('activity-logs/export/', views.export_activity_logs, name='export_activity_logs'),
    path('documents/', views.documents_view, name='documents'),
    path('documents/download/<uuid:pk>/', views.document_download_view, name='document_download'),
    path('documents/delete/<uuid:pk>/', views.document_delete_view, name='document_delete'),

    # Multi-tenancy: company accounts
    path('companies/', views.company_list_view, name='company_list'),
    path('companies/create/', views.company_create_view, name='company_create'),
    path('companies/<uuid:pk>/edit/', views.company_edit_view, name='company_edit'),
    path('companies/switch/<uuid:company_id>/', views.switch_company_view, name='switch_company'),
    path('no-company/', views.no_company_view, name='no_company'),
]