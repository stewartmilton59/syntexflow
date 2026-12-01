from django.db.models import F, Q
from django.utils import timezone

from .models import Product, StockAlert, ProductBatch

EXPIRY_WINDOW_DAYS = 90


class InsufficientStockError(Exception):
    """Raised when there is not enough stock to fulfill a requested quantity across all batches."""


def allocate_stock_fefo(product, quantity, created_by=None, lock_instances=True):
    """Allocate stock from batches using FEFO (First-Expiry-First-Out).

    Returns a list of dicts: [{'batch': ProductBatch, 'quantity': int}, ...]
    Raises InsufficientStockError if total available batch stock < quantity.
    """
    quantity = int(quantity)
    if quantity <= 0:
        return []

    batches = list(
        product.batches.filter(is_active=True, quantity__gt=0)
        .order_by('expiry_date', 'created_at')  # earliest expiry first
    )

    total_available = sum(b.quantity for b in batches)
    if total_available < quantity:
        raise InsufficientStockError(
            f"Insufficient stock for {product.name}. Available: {total_available}, Required: {quantity}"
        )

    allocation = []
    remaining = quantity

    for batch in batches:
        if remaining <= 0:
            break
        take = min(batch.quantity, remaining)
        if take > 0:
            allocation.append({'batch': batch, 'quantity': take})
            remaining -= take

    if remaining > 0:
        raise InsufficientStockError(
            f"Insufficient stock for {product.name}. Available: {total_available}, Required: {quantity}"
        )

    return allocation


def apply_fefo_deduction(product, quantity, created_by=None, reference_type='', reference_id='', notes=''):
    """Deduct stock using FEFO across batches.

    Returns the list of StockMovement objects created (one per batch allocated).
    """
    from .models import StockMovement

    allocation = allocate_stock_fefo(product, quantity)
    previous_total = product.current_stock
    movements = []

    for alloc in allocation:
        batch = alloc['batch']
        deduct_qty = alloc['quantity']
        batch_previous = batch.quantity
        batch.quantity -= deduct_qty
        batch.save(update_fields=['quantity'])

        new_total = previous_total - deduct_qty
        movement = StockMovement.objects.create(
            product=product,
            batch=batch,
            movement_type='sale',
            quantity=deduct_qty,
            previous_quantity=previous_total,
            new_quantity=new_total,
            unit_price=batch.selling_price,
            total_amount=batch.selling_price * deduct_qty,
            reference_type=reference_type,
            reference_id=reference_id,
            created_by=created_by,
            notes=notes,
        )
        movements.append(movement)
        previous_total = new_total

    product.recalculate_stock()

    if not allocation and quantity > 0:
        # Fallback: no active batches but product.current_stock still holds stock
        product.current_stock -= quantity
        product.save(update_fields=['current_stock'])

    return movements


def get_batch_breakdown(product):
    """Return active batches for a product grouped by batch/expiry with remaining quantities."""
    return list(
        product.batches.filter(is_active=True, quantity__gt=0)
        .order_by('expiry_date', 'created_at')
    )


def low_stock_alert_spec(product):
    """Return (alert_type, message) describing the current stock alert state for
    a product that is at or below its reorder level, or None when stock is healthy."""
    if product.current_stock > product.reorder_level:
        return None
    if product.current_stock <= 0:
        return ('out_of_stock', f'{product.name} is out of stock')
    return (
        'low_stock',
        f'{product.name} stock is low: {product.current_stock} units remaining '
        f'(threshold {product.reorder_level})',
    )


def expiry_state_for_product(product, today=None):
    """Return (alert_type, days_value, message) for the most urgent expiry source
    of a product, or None when no expiry alert is needed.

    Active batches with stock take precedence; products without stocked batches
    fall back to the legacy product-level expiry date.
    """
    today = today or timezone.now().date()

    stocked = [b for b in product.batches.all() if b.is_active and b.quantity > 0 and b.expiry_date]
    stocked.sort(key=lambda b: b.expiry_date)

    if stocked:
        batch = stocked[0]
        days = (batch.expiry_date - today).days
        if days > EXPIRY_WINDOW_DAYS:
            return None
        label = batch.batch_number or 'N/A'
        if days <= 0:
            return ('expired', abs(days), f'{product.name} batch {label} has expired')
        return (
            'expiring_soon',
            days,
            f'{product.name} batch {label} ({batch.quantity} units) will expire in {days} days',
        )

    if product.expiry_date is None or product.current_stock <= 0:
        return None
    days = (product.expiry_date - today).days
    if days > EXPIRY_WINDOW_DAYS:
        return None
    label = product.batch_number or 'N/A'
    if days <= 0:
        return ('expired', abs(days), f'{product.name} batch {label} has expired')
    return ('expiring_soon', days, f'{product.name} batch {label} will expire in {days} days')


def ensure_active_alert(product, alert_type, message, current_value, threshold_value):
    """Create, reactivate or refresh the active alert of this type for a product.

    Returns True when a new or reactivated alert was created (i.e. a fresh
    alert event that callers should notify admins about).
    """
    alert = StockAlert.objects.filter(
        product=product, alert_type=alert_type, status='active'
    ).first()
    if alert:
        changed = []
        if alert.message != message:
            alert.message = message
            changed.append('message')
        if alert.current_value != current_value:
            alert.current_value = current_value
            changed.append('current_value')
        if changed:
            alert.save(update_fields=changed)
        return False

    alert = StockAlert.objects.filter(
        product=product, alert_type=alert_type
    ).order_by('-created_at').first()
    if alert:
        alert.status = 'active'
        alert.resolved_at = None
        alert.resolved_by = None
        alert.message = message
        alert.current_value = current_value
        alert.threshold_value = threshold_value
        alert.save()
        return True

    StockAlert.objects.create(
        product=product,
        company_id=product.company_id,
        alert_type=alert_type,
        status='active',
        message=message,
        current_value=current_value,
        threshold_value=threshold_value,
    )
    return True


def resolve_active_alerts(product, alert_types):
    """Mark the given alert types of a product as resolved. No-op when none are active."""
    StockAlert.objects.filter(
        product=product, alert_type__in=alert_types, status='active'
    ).update(status='resolved', resolved_at=timezone.now())


def notify_admins_of_alert(company_id, alert_type, message):
    """Send an in-app notification to active admins of the company."""
    from accounts.models import User
    from core.models import Notification

    titles = {
        'low_stock': 'Low Stock Alert',
        'out_of_stock': 'Out of Stock Alert',
        'expiring_soon': 'Expiry Alert',
        'expired': 'Expired Stock Alert',
    }
    admins = User.objects.filter(
        role='admin', is_active=True,
        company_memberships__company_id=company_id,
    ).distinct()
    for admin in admins:
        Notification.objects.create(
            user=admin,
            company_id=company_id,
            title=titles.get(alert_type, 'Stock Alert'),
            message=message,
            notification_type='warning',
            link='/inventory/stock/alerts/',
        )


def sync_product_expiry_alerts(product, today=None):
    """Recompute the expiry alert state for a single product (batch-aware)."""
    state = expiry_state_for_product(product, today)
    if state is None:
        resolve_active_alerts(product, ['expiring_soon', 'expired'])
        return
    alert_type, days, message = state
    resolve_active_alerts(product, [t for t in ('expiring_soon', 'expired') if t != alert_type])
    threshold = EXPIRY_WINDOW_DAYS if alert_type == 'expiring_soon' else 0
    if ensure_active_alert(product, alert_type, message, days, threshold):
        notify_admins_of_alert(product.company_id, alert_type, message)


def generate_stock_alerts():
    """Create/resolve low-stock and expiry alerts in bulk.

    Brings active StockAlert rows in line with the current stock and expiry
    state of every product: creates missing alerts, refreshes stale ones and
    resolves alerts whose condition no longer holds (stock replenished,
    expiry extended, batches used up). Returns the number of alerts created.
    """
    today = timezone.now().date()
    created_count = 0

    # ------------------------------------------------------------------
    # Low stock / out of stock alerts
    # ------------------------------------------------------------------
    low_products = list(Product.objects.filter(
        current_stock__lte=F('reorder_level'),
    ).only('id', 'name', 'current_stock', 'reorder_level', 'company'))

    desired_low = {}
    for product in low_products:
        spec = low_stock_alert_spec(product)
        if spec:
            desired_low[product.id] = (spec[0], spec[1], product)

    active_low = list(StockAlert.objects.filter(
        alert_type__in=['low_stock', 'out_of_stock'], status='active'
    ))

    keep_low_ids = set()
    stale_low_ids = []
    refreshed = []
    for alert in active_low:
        desired = desired_low.get(alert.product_id)
        if desired and desired[0] == alert.alert_type:
            keep_low_ids.add(alert.product_id)
            _, message, product = desired
            if alert.message != message or alert.current_value != product.current_stock:
                alert.message = message
                alert.current_value = product.current_stock
                refreshed.append(alert)
        else:
            stale_low_ids.append(alert.id)

    if stale_low_ids:
        StockAlert.objects.filter(id__in=stale_low_ids).update(
            status='resolved', resolved_at=timezone.now()
        )
    if refreshed:
        StockAlert.objects.bulk_update(refreshed, ['message', 'current_value'])

    missing_low = [
        StockAlert(
            product_id=product.id,
            company_id=product.company_id,
            alert_type=alert_type,
            status='active',
            message=message,
            current_value=product.current_stock,
            threshold_value=product.reorder_level,
        )
        for alert_type, message, product in desired_low.values()
        if product.id not in keep_low_ids
    ]
    if missing_low:
        StockAlert.objects.bulk_create(missing_low, ignore_conflicts=True)
        created_count += len(missing_low)

    # ------------------------------------------------------------------
    # Expiring / expired alerts (batch-aware, legacy product expiry as fallback)
    # ------------------------------------------------------------------
    expiry_products = list(
        Product.objects.filter(
            Q(batches__is_active=True, batches__quantity__gt=0, batches__expiry_date__isnull=False)
            | Q(expiry_date__isnull=False, current_stock__gt=0)
        )
        .distinct()
        .prefetch_related('batches')
        .only('id', 'name', 'batch_number', 'expiry_date', 'current_stock', 'company')
    )

    desired_expiry = {}
    for product in expiry_products:
        state = expiry_state_for_product(product, today)
        if state:
            desired_expiry[product.id] = state

    active_expiry = list(StockAlert.objects.filter(
        alert_type__in=['expiring_soon', 'expired'], status='active'
    ))

    keep_expiry_ids = set()
    stale_expiry_ids = []
    refreshed = []
    for alert in active_expiry:
        state = desired_expiry.get(alert.product_id)
        if state and state[0] == alert.alert_type:
            keep_expiry_ids.add(alert.product_id)
            _, days, message = state
            if alert.message != message or alert.current_value != days:
                alert.message = message
                alert.current_value = days
                refreshed.append(alert)
        else:
            stale_expiry_ids.append(alert.id)

    if stale_expiry_ids:
        StockAlert.objects.filter(id__in=stale_expiry_ids).update(
            status='resolved', resolved_at=timezone.now()
        )
    if refreshed:
        StockAlert.objects.bulk_update(refreshed, ['message', 'current_value'])

    missing_expiry = []
    for product_id, (alert_type, days, message) in desired_expiry.items():
        if product_id in keep_expiry_ids:
            continue
        product = next(p for p in expiry_products if p.id == product_id)
        missing_expiry.append(StockAlert(
            product_id=product_id,
            company_id=product.company_id,
            alert_type=alert_type,
            status='active',
            message=message,
            current_value=days,
            threshold_value=EXPIRY_WINDOW_DAYS if alert_type == 'expiring_soon' else 0,
        ))
    if missing_expiry:
        StockAlert.objects.bulk_create(missing_expiry, ignore_conflicts=True)
        created_count += len(missing_expiry)

    return created_count
