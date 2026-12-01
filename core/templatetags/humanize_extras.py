from django import template
from django.template.defaultfilters import floatformat

register = template.Library()

@register.filter
def multiply(value, arg):
    """Multiply the value by the argument"""
    try:
        return float(value) * float(arg)
    except (ValueError, TypeError):
        return 0

@register.filter
def filename(value):
    """Return the basename of a file path (e.g. documents/2026/07/x.pdf -> x.pdf)"""
    return str(value).split('/')[-1]

@register.filter
def roles_display(value, arg):
    """Render a list of role objects/codes as human labels. arg = dict(code, label)."""
    labels = dict(arg)
    roles = []
    for item in (value or []):
        code = getattr(item, 'role', item)
        roles.append(labels.get(code, code) if isinstance(code, str) else str(code))
    return ', '.join(roles)

@register.filter
def users_display(value):
    """Render an iterable of users as comma-separated names, capped at 3."""
    names = [(u.get_full_name() or u.username) for u in (value or [])]
    if len(names) > 3:
        return ', '.join(names[:3]) + f" +{len(names) - 3} more"
    return ', '.join(names) or 'Nobody'