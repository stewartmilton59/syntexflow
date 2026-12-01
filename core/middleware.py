"""Resolves the active company (tenant) for the current request.

Inserted right after the message middleware so every authenticated request
to a business view runs with an active company id; core.company_context
then scopes all CompanyManager querysets at SQL compile time.
"""
from django.contrib import messages
from django.shortcuts import redirect
from django.utils.translation import gettext_lazy as _

from accounts.permissions import normalize_role
from core.company_context import reset_active_company_id, set_active_company_id
from core.models import Company

NO_COMPANY_PATH = '/no-company/'

EXEMPT_PREFIXES = ('/dev/', '/static/', '/media/', NO_COMPANY_PATH)


class CompanyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = set_active_company_id(None)
        try:
            if request.path.startswith(EXEMPT_PREFIXES):
                request.company = None
                return self.get_response(request)

            if not request.user.is_authenticated:
                request.company = None
                return self.get_response(request)

            if request.user.is_superuser or normalize_role(request.user.role) == 'admin':
                companies = list(
                    Company.objects.filter(is_active=True).order_by('name')
                )
            else:
                companies = list(
                    Company.objects.filter(
                        memberships__user=request.user,
                        is_active=True,
                    )
                    .order_by('name')
                    .distinct()
                )

            if not companies:
                if request.user.is_superuser or normalize_role(request.user.role) == 'admin':
                    request.company = None
                    return self.get_response(request)
                messages.warning(request, _('Your account is not linked to any active company. Contact an administrator.'))
                return redirect('core:no_company')

            active_id = request.session.get('active_company_id')
            company = None
            if active_id is not None:
                company = next(
                    (c for c in companies if str(c.pk) == str(active_id)),
                    None,
                )
            if company is None:
                company = companies[0]
                request.session['active_company_id'] = str(company.pk)

            request.company = company
            set_active_company_id(company.pk)
            return self.get_response(request)
        finally:
            reset_active_company_id(token)
