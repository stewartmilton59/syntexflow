from django.contrib import admin
from django.utils.html import format_html
from unfold.admin import ModelAdmin, TabularInline
from .models import Company, PaymentMethod, Branch, SystemSetting, Notification, EmailTemplate, Document, ActivityLog


class PaymentMethodInline(TabularInline):
    model = PaymentMethod
    extra = 1
    fields = ['bank_name', 'account_name', 'account_number', 'is_active', 'sort_order']
    ordering = ['sort_order']


@admin.register(Company)
class CompanyAdmin(ModelAdmin):
    list_display = ['name', 'email', 'phone', 'currency', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'legal_name', 'email']
    fieldsets = (
        ('Basic Information', {'fields': ('name', 'legal_name', 'tax_id', 'registration_no', 'is_active')}),
        ('Contact', {'fields': ('email', 'phone', 'mobile', 'website')}),
        ('Address', {'fields': ('address', 'city', 'state', 'postal_code', 'country', 'p_o_box', 'location')}),
        ('Branding', {'fields': ('logo', 'favicon', 'primary_color', 'color_changes_remaining')}),
        ('Settings', {'fields': ('currency', 'currency_symbol', 'date_format', 'time_format', 'timezone', 'invoice_prefix', 'invoice_footer_text')}),
        ('Features', {'fields': ('enable_prescription', 'enable_multi_branch', 'enable_email_notifications', 'enable_sms_notifications')}),
    )
    inlines = [PaymentMethodInline]
    readonly_fields = ('color_changes_remaining',)


@admin.register(Branch)
class BranchAdmin(ModelAdmin):
    list_display = ['name', 'code', 'company', 'is_main_branch', 'is_active']
    list_filter = ['is_main_branch', 'is_active', 'company']


@admin.register(SystemSetting)
class SystemSettingAdmin(ModelAdmin):
    list_display = ['setting_key', 'setting_value', 'setting_type', 'description']
    list_filter = ['setting_type']
    search_fields = ['setting_key', 'description']


@admin.register(Notification)
class NotificationAdmin(ModelAdmin):
    list_display = ['title', 'user', 'notification_type', 'is_read', 'created_at']
    list_filter = ['notification_type', 'is_read', 'created_at']
    search_fields = ['title', 'message']


@admin.register(EmailTemplate)
class EmailTemplateAdmin(ModelAdmin):
    list_display = ['name', 'subject', 'is_active', 'created_at']
    list_filter = ['is_active']
    search_fields = ['name', 'subject']


@admin.register(Document)
class DocumentAdmin(ModelAdmin):
    list_display = ['document_type', 'document_number', 'visibility', 'created_by', 'created_at']
    list_filter = ['document_type', 'visibility', 'created_at']
    search_fields = ['document_number']
    filter_horizontal = ['visible_to_users']


@admin.register(ActivityLog)
class ActivityLogAdmin(ModelAdmin):
    list_display = ['user', 'action', 'model_name', 'created_at', 'ip_address']
    list_filter = ['action', 'created_at']
    search_fields = ['user__email', 'object_repr']
    readonly_fields = ['id', 'created_at']
    list_per_page = 50

    def has_add_permission(self, request):
        return False
