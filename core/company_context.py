"""Active company (tenant) context for the current request/thread.

The CompanyMiddleware sets the active company id for the duration of a
request.  Querysets built through CompanyManager resolve the filter at SQL
compile time (see core.managers.CompanyQuery), so every query executed while
a company is active is automatically restricted to that company.
"""
from contextvars import ContextVar

_active_company_id: ContextVar = ContextVar('active_company_id', default=None)


def get_active_company_id():
    """Return the active company id or None when running unscoped."""
    return _active_company_id.get()


def set_active_company_id(company_id):
    """Set the active company id.  Returns a token for reset_active_company_id."""
    return _active_company_id.set(company_id)


def reset_active_company_id(token):
    _active_company_id.reset(token)


def get_active_company():
    """Return the active Company instance (or None)."""
    company_id = get_active_company_id()
    if company_id is None:
        return None
    from core.models import Company
    try:
        return Company.objects.get(pk=company_id)
    except Company.DoesNotExist:
        return None
