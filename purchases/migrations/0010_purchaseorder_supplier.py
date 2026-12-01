from django.db import migrations, models
import django.db.models.deletion


def link_existing_suppliers(apps, schema_editor):
    PurchaseOrder = apps.get_model('purchases', 'PurchaseOrder')
    Supplier = apps.get_model('purchases', 'Supplier')
    database = schema_editor.connection.alias

    orders = PurchaseOrder._base_manager.using(database)
    suppliers = Supplier._base_manager.using(database)

    for order_id, supplier_name, company_id in orders.exclude(
        supplier_name=''
    ).values_list('pk', 'supplier_name', 'company_id').iterator():
        matching_supplier_ids = list(
            suppliers.filter(
                name=supplier_name,
                company_id=company_id,
            ).values_list('pk', flat=True)[:2]
        )
        if len(matching_supplier_ids) == 1:
            orders.filter(pk=order_id).update(supplier_id=matching_supplier_ids[0])


class Migration(migrations.Migration):

    dependencies = [
        ('purchases', '0009_repair_purchase_order_item_purchase_order'),
    ]

    operations = [
        migrations.AddField(
            model_name='purchaseorder',
            name='supplier',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='purchase_orders',
                to='purchases.supplier',
                verbose_name='Supplier',
            ),
        ),
        migrations.RunPython(link_existing_suppliers, migrations.RunPython.noop),
    ]
