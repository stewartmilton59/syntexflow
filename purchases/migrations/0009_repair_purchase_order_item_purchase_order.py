import copy
import uuid

from django.db import migrations


def repair_purchase_order_item_relation(apps, schema_editor):
    connection = schema_editor.connection
    database = connection.alias
    table_name = 'purchases_purchaseorderitem'

    PurchaseOrderItem = apps.get_model('purchases', 'PurchaseOrderItem')
    PurchaseOrder = apps.get_model('purchases', 'PurchaseOrder')
    ProductBatch = apps.get_model('inventory', 'ProductBatch')
    StockMovement = apps.get_model('inventory', 'StockMovement')

    with connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table_name
            )
        }

    purchase_order_field = PurchaseOrderItem._meta.get_field('purchase_order')
    if purchase_order_field.column not in existing_columns:
        nullable_field = copy.copy(purchase_order_field)
        nullable_field.null = True
        schema_editor.add_field(PurchaseOrderItem, nullable_field)

    item_queryset = PurchaseOrderItem._base_manager.using(database)
    batch_queryset = ProductBatch._base_manager.using(database)
    movement_queryset = StockMovement._base_manager.using(database)
    order_queryset = PurchaseOrder._base_manager.using(database)

    unresolved_items = []
    for item_id in item_queryset.filter(
        purchase_order__isnull=True
    ).values_list('pk', flat=True).iterator():
        batch_ids = batch_queryset.filter(
            purchase_order_item_id=item_id
        ).values_list('pk', flat=True)
        reference_ids = movement_queryset.filter(
            batch_id__in=batch_ids,
            reference_type='PurchaseOrder',
        ).values_list('reference_id', flat=True).distinct()

        order_ids = set()
        for reference_id in reference_ids:
            try:
                order_ids.add(uuid.UUID(str(reference_id)))
            except (TypeError, ValueError, AttributeError):
                continue

        matching_order_ids = list(
            order_queryset.filter(pk__in=order_ids).values_list('pk', flat=True)
        )
        if len(matching_order_ids) != 1:
            unresolved_items.append(str(item_id))
            continue

        item_queryset.filter(pk=item_id).update(
            purchase_order_id=matching_order_ids[0]
        )

    if unresolved_items:
        raise RuntimeError(
            'Could not safely restore the purchase order for '
            f'{len(unresolved_items)} purchase order item(s): '
            f'{", ".join(unresolved_items)}. Resolve their purchase batches or '
            'stock movement references, then rerun this migration.'
        )

    has_null_relations = item_queryset.filter(
        purchase_order__isnull=True
    ).exists()

    if not has_null_relations and purchase_order_field.null is False:
        nullable_field = copy.copy(purchase_order_field)
        nullable_field.null = True
        schema_editor.alter_field(
            PurchaseOrderItem,
            nullable_field,
            purchase_order_field,
            strict=False,
        )


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('inventory', '0007_product_type_choices'),
        ('purchases', '0008_alter_product_company_alter_purchaseorder_company_and_more'),
    ]

    operations = [
        migrations.RunPython(
            repair_purchase_order_item_relation,
            migrations.RunPython.noop,
        ),
    ]
