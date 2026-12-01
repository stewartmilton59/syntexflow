from django.db.models import Count

from .models import StockAlert


def stock_alert_counts(request):
    """Active alert counts for the sidebar badge."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}

    counts = {
        row['alert_type']: row['n']
        for row in StockAlert.objects.filter(status='active')
        .values('alert_type')
        .annotate(n=Count('id'))
    }
    low = counts.get('low_stock', 0) + counts.get('out_of_stock', 0)
    expiry = counts.get('expiring_soon', 0) + counts.get('expired', 0)
    return {
        'active_alerts_total': low + expiry,
        'active_low_alerts': low,
        'active_expiry_alerts': expiry,
    }
