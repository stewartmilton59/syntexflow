from django.db import migrations, models


def migrate_product_types_forward(apps, schema_editor):
    Product = apps.get_model('inventory', 'Product')
    database = schema_editor.connection.alias
    Product.objects.using(database).filter(product_type='medicine').update(
        product_type='medicines'
    )
    Product.objects.using(database).filter(
        product_type__in=['equipment', 'consumable', 'cosmetic', 'other']
    ).update(product_type='medical_supplies')


def migrate_product_types_backward(apps, schema_editor):
    Product = apps.get_model('inventory', 'Product')
    database = schema_editor.connection.alias
    Product.objects.using(database).filter(product_type='medicines').update(
        product_type='medicine'
    )
    Product.objects.using(database).filter(
        product_type__in=['supplements', 'medical_supplies']
    ).update(product_type='other')


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0006_alter_product_maximum_stock'),
    ]

    operations = [
        migrations.RunPython(
            migrate_product_types_forward,
            migrate_product_types_backward,
        ),
        migrations.AlterField(
            model_name='product',
            name='product_type',
            field=models.CharField(
                choices=[
                    ('medicines', 'Medicines'),
                    ('supplements', 'Supplements'),
                    ('medical_supplies', 'Medical Supplies'),
                ],
                default='medicines',
                max_length=20,
            ),
        ),
    ]
