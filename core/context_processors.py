from .models import Company
from accounts.permissions import has_permission, can_access_page, normalize_role


def system_settings(request):
    return {
        'company': getattr(request, 'company', None),
    }


def user_permissions(request):
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}

    normalized_role = normalize_role(request.user.role)

    return {
        'user_role': normalized_role,
        'user_is_admin': normalized_role == 'admin' or request.user.is_superuser,
        'user_is_manager': normalized_role == 'manager',
        'user_is_pharmacist': normalized_role == 'pharmacist',
        'user_is_cashier': normalized_role == 'cashier',
        'user_is_auditor': normalized_role == 'auditor',
        'user_is_sales': normalized_role == 'sales',
        'user_is_saler': normalized_role == 'sales',
        'can_view_sales': has_permission(request.user, 'can_view_all_sales') or has_permission(request.user, 'can_view_own_sales_only'),
        'can_manage_inventory': has_permission(request.user, 'can_manage_inventory'),
        'can_delete_products': has_permission(request.user, 'can_delete_products'),
        'can_manage_users': has_permission(request.user, 'can_manage_users'),
        'can_view_reports': has_permission(request.user, 'can_view_reports'),
        'can_view_activity_logs': has_permission(request.user, 'can_view_activity_logs'),
        'can_view_all_companies': has_permission(request.user, 'can_view_all_companies'),
    }


def company_nav(request):
    """Companies available to the current user for the switcher."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}

    if user.is_superuser or normalize_role(user.role) == 'admin':
        companies = Company.objects.filter(is_active=True)
    else:
        companies = Company.objects.filter(
            memberships__user=user,
            is_active=True,
        ).distinct()

    return {
        'user_companies': companies.order_by('name'),
        'current_company': getattr(request, 'company', None),
    }
