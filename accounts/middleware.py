from django.utils import timezone
from django.utils.deprecation import MiddlewareMixin
from django.contrib.auth import get_user_model
from django.shortcuts import render

from accounts.permissions import normalize_role

User = get_user_model()

# Paths that should not be recorded as page visits
SKIP_PREFIXES = (
    '/admin/',
    '/static/',
    '/media/',
    '/favicon.ico',
    '/robots.txt',
    '/accounts/login',
    '/accounts/logout',
    '/accounts/register',
    '/accounts/password',
    '/accounts/reset',
    '/accounts/activate',
    '/core/activity-logs',
    '/api/',
)

# URL fragments indicating file downloads / print output, not page visits
SKIP_FRAGMENTS = (
    '/print/',
    '/export',
    '.pdf',
    '.csv',
    '.xlsx',
    '.png',
    '.jpg',
    '.jpeg',
)


def _is_ajax(request):
    return request.headers.get('X-Requested-With', '') == 'XMLHttpRequest' or \
        request.headers.get('Accept', '') == 'application/json'


class CashierFinanceOnlyMiddleware(MiddlewareMixin):
    """Limit cashiers to finance pages and their own account controls."""

    ALLOWED_NAMESPACES = {
        'accounts': {'profile', 'change_password', 'logout'},
        'core': {'no_company'},
    }

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if (
            not user.is_authenticated
            or user.is_superuser
            or normalize_role(getattr(user, 'role', None)) != 'cashier'
        ):
            return None

        resolver = request.resolver_match
        if resolver is None:
            return None
        if (
            resolver.namespace == 'finance'
            or resolver.url_name in self.ALLOWED_NAMESPACES.get(resolver.namespace, set())
        ):
            return None

        return render(
            request,
            '403.html',
            {'restriction_message': 'Cashier accounts can only access financial pages.'},
            status=403,
        )


class AuditorReadOnlyMiddleware(MiddlewareMixin):
    """Limit auditors to financial and stock data without write access."""

    ALLOWED_NAMESPACES = {'finance', 'inventory', 'sales', 'purchases'}
    ALLOWED_CORE_VIEWS = {
        'welcome', 'dashboard', 'activity_logs', 'export_activity_logs',
        'documents', 'document_download',
    }
    ALLOWED_ACCOUNT_VIEWS = {'login', 'profile', 'change_password', 'logout'}
    WRITE_VIEWS = {
        'finance': {
            'expense_create', 'expense_delete', 'expense_quick_add',
            'expense_category_create', 'expense_category_edit',
            'expense_category_delete',
        },
        'inventory': {
            'product_import', 'product_create', 'product_merge',
            'product_update', 'product_delete', 'stock_adjustment',
            'api_product_create', 'category_create',
        },
        'sales': {
            'pos_table', 'pos_view', 'pos_save_sale', 'pos_save_proforma',
            'add_to_cart', 'update_cart', 'remove_from_cart', 'clear_cart',
            'checkout', 'convert_proforma', 'add_partial_payment',
            'sale_return', 'sale_update', 'sale_delete',
            'edit_payment', 'delete_payment', 'customer_create',
            'credit_payment',
        },
        'purchases': {
            'purchase_order_create', 'purchase_order_cancel',
            'purchase_request_create', 'purchase_request_approve',
            'purchase_request_edit', 'supplier_create',
        },
    }

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if (
            not user.is_authenticated
            or user.is_superuser
            or normalize_role(getattr(user, 'role', None)) != 'auditor'
        ):
            return None

        resolver = request.resolver_match
        if resolver is None:
            return render(
                request,
                '403.html',
                {'restriction_message': 'Auditor access is read-only.'},
                status=403,
            )

        namespace = resolver.namespace
        allowed_view = (
            namespace in self.ALLOWED_NAMESPACES
            or (namespace == 'core' and resolver.url_name in self.ALLOWED_CORE_VIEWS)
            or (namespace == 'accounts' and resolver.url_name in self.ALLOWED_ACCOUNT_VIEWS)
        )
        if not allowed_view:
            return render(
                request,
                '403.html',
                {'restriction_message': 'Auditors can only access financial and stock records.'},
                status=403,
            )

        if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            return render(
                request,
                '403.html',
                {'restriction_message': 'Auditor access is read-only.'},
                status=403,
            )

        if resolver.url_name in self.WRITE_VIEWS.get(namespace, set()):
            return render(
                request,
                '403.html',
                {'restriction_message': 'Auditor access is read-only.'},
                status=403,
            )

        return None


class ActivityLogMiddleware(MiddlewareMixin):
    """Track user activity - page visits and last_activity"""

    def process_request(self, request):
        if request.user.is_authenticated:
            now = timezone.now()
            # Only update last_activity every 5 minutes to reduce writes by 99%+
            if not request.user.last_activity or \
               (now - request.user.last_activity).total_seconds() > 300:
                User.objects.filter(pk=request.user.pk).update(last_activity=now)

    def process_view(self, request, view_func, view_args, view_kwargs):
        """Record every page visit by an authenticated user"""
        if not request.user.is_authenticated:
            return None
        if request.method != 'GET':
            return None
        if _is_ajax(request):
            return None

        path = request.path
        if path.startswith(SKIP_PREFIXES) or any(frag in path for frag in SKIP_FRAGMENTS):
            return None

        try:
            from core.models import ActivityLog

            resolver = request.resolver_match
            if resolver and resolver.url_name:
                page = resolver.url_name
                if resolver.namespace:
                    page = f"{resolver.namespace}:{resolver.url_name}"
            else:
                page = path

            ActivityLog.objects.create(
                user=request.user,
                action='view',
                model_name='Page',
                object_repr=f"Visited page: {page}",
                url=request.path,
                method=request.method,
                ip_address=request.META.get('REMOTE_ADDR'),
                user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
            )
        except Exception:
            pass

        return None
