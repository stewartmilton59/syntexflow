from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils.html import format_html
from unfold.admin import ModelAdmin, StackedInline
from .models import User, UserProfile, UserActivityLog, LoginAttempt, CompanyMembership


class UserProfileInline(StackedInline):
    model = UserProfile
    can_delete = False
    verbose_name_plural = 'Profile'


class CompanyMembershipInline(StackedInline):
    model = CompanyMembership
    fk_name = 'user'
    extra = 1
    verbose_name_plural = 'Companies'
    fields = ('company',)


@admin.register(CompanyMembership)
class CompanyMembershipAdmin(ModelAdmin):
    list_display = ('user', 'company', 'created_at')
    list_filter = ('company', 'created_at')
    search_fields = ('user__email', 'user__username', 'company__name')
    list_per_page = 25


@admin.register(User)
class CustomUserAdmin(UserAdmin, ModelAdmin):
    inlines = [UserProfileInline, CompanyMembershipInline]
    list_display = ('email', 'username', 'get_full_name', 'role', 'permissions_summary', 'is_active', 'email_verified', 'profile_preview', 'last_login')
    list_filter = ('role', 'is_active', 'email_verified', 'is_staff', 'date_joined')
    search_fields = ('email', 'username', 'first_name', 'last_name', 'phone')
    ordering = ('-date_joined',)
    list_per_page = 25

    fieldsets = (
        (None, {'fields': ('email', 'username', 'password')}),
        ('Personal Info', {'fields': ('first_name', 'last_name', 'phone', 'profile_image')}),
        ('Permissions', {'fields': ('role', 'is_active', 'email_verified', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Custom Permission Overrides', {'fields': ('permissions',), 'description': 'JSON object overriding role defaults per permission, e.g. {"can_delete_products": true}. Leave empty to use role defaults.'}),
        ('Important dates', {'fields': ('last_login', 'date_joined', 'last_activity')}),
    )

    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'username', 'first_name', 'last_name', 'password1', 'password2', 'role', 'permissions'),
        }),
    )

    def permissions_summary(self, obj):
        perms = obj.permissions or {}
        if not perms:
            return '<span class="text-muted">- (role defaults)</span>'
        granted = [k.replace('_', ' ').title() for k, v in perms.items() if v]
        return format_html('<span style="color:#10b981;">{}</span>', ', '.join(granted) if granted else 'All defaults')
    permissions_summary.short_description = 'Custom Permissions'

    def profile_preview(self, obj):
        if obj.profile_image:
            return format_html('<img src="{}" width="50" height="50" style="border-radius: 50%;" />', obj.profile_image.url)
        return format_html(
            '<div style="width:50px;height:50px;background:#10b981;border-radius:50%;display:flex;align-items:center;justify-content:center;color:white;font-weight:700;">{}</div>',
            obj.first_name[0] if obj.first_name else obj.email[0].upper()
        )
    profile_preview.short_description = 'Profile'


@admin.register(UserActivityLog)
class UserActivityLogAdmin(ModelAdmin):
    list_display = ('user', 'action', 'model_name', 'description', 'ip_address', 'created_at')
    list_filter = ('action', 'created_at')
    search_fields = ('user__email', 'description')
    readonly_fields = ('id', 'created_at')
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LoginAttempt)
class LoginAttemptAdmin(ModelAdmin):
    list_display = ('username', 'ip_address', 'attempt_count', 'last_attempt', 'locked_until')
    list_filter = ('last_attempt',)
    search_fields = ('username', 'ip_address')
    list_per_page = 25
