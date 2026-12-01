from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Product, ProductBatch
from .services import (
    ensure_active_alert,
    low_stock_alert_spec,
    notify_admins_of_alert,
    resolve_active_alerts,
    sync_product_expiry_alerts,
)


@receiver(post_save, sender=Product)
def check_product_alerts(sender, instance, created, **kwargs):
    """Keep stock and expiry alerts in sync whenever a product is saved.

    Adding stock clears the low/out-of-stock alert; extending the expiry date
    clears the expiring/expired alert.
    """
    spec = low_stock_alert_spec(instance)
    if spec is None:
        resolve_active_alerts(instance, ['low_stock', 'out_of_stock'])
    else:
        alert_type, message = spec
        resolve_active_alerts(
            instance, [t for t in ('low_stock', 'out_of_stock') if t != alert_type]
        )
        if ensure_active_alert(
            instance,
            alert_type,
            message,
            instance.current_stock if alert_type == 'low_stock' else 0,
            instance.reorder_level,
        ):
            notify_admins_of_alert(instance.company_id, alert_type, message)

    sync_product_expiry_alerts(instance)


@receiver(post_save, sender=ProductBatch)
def check_batch_alerts(sender, instance, created, **kwargs):
    """Keep expiry alerts in sync whenever a batch is saved (stock used up,
    expiry date edited, batch deactivated)."""
    sync_product_expiry_alerts(instance.product)
