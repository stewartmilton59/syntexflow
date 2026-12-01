# Backfill: link every existing row and user to the (single) company account.
from django.db import migrations

TENANT_MODELS = (
    ('sales', (
        'Customer', 'Sale', 'SaleItem', 'SaleItemBatch', 'Payment',
        'SaleReturn', 'SaleReturnItem', 'CreditRecord',
    )),
    ('purchases', (
        'PurchaseOrder', 'PurchaseOrderItem', 'Supplier', 'Product',
        'PurchaseRequest',
    )),
    ('inventory', (
        'Category', 'Product', 'ProductBatch', 'StockMovement',
        'StockAlert', 'InventoryAdjustment',
    )),
    ('finance', ('ExpenseCategory', 'Expense')),
    ('chatting', ('Conversation', 'Message')),
    ('core', ('Notification', 'ActivityLog', 'Document')),
)


def _database_has_data(apps, user_model, tenant_models):
    if user_model.objects.exists():
        return True
    for app_label, model_names in tenant_models:
        for model_name in model_names:
            if apps.get_model(app_label, model_name).objects.exists():
                return True
    return False


def backfill_company(apps, schema_editor):
    Company = apps.get_model('core', 'Company')
    CompanyMembership = apps.get_model('accounts', 'CompanyMembership')
    User = apps.get_model('accounts', 'User')

    company = Company.objects.order_by('created_at').first()
    if company is None:
        if not _database_has_data(apps, User, TENANT_MODELS):
            # Fresh database: nothing to backfill and no users to
            # attach, so don't seed a placeholder tenant.  The first
            # company is created through the UI by an administrator.
            return
        company = Company.objects.create(name='Default Company')

    for app_label, model_names in TENANT_MODELS:
        for model_name in model_names:
            Model = apps.get_model(app_label, model_name)
            Model.objects.filter(company__isnull=True).update(company_id=company.pk)

    for user in User.objects.all().iterator():
        CompanyMembership.objects.get_or_create(user_id=user.pk, company_id=company.pk)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0005_companymembership'),
        ('chatting', '0002_conversation_company_message_company'),
        ('core', '0005_alter_company_options_activitylog_company_and_more'),
        ('finance', '0002_expense_company_expensecategory_company_and_more'),
        ('inventory', '0004_category_company_inventoryadjustment_company_and_more'),
        ('purchases', '0007_product_company_purchaseorder_company_and_more'),
        ('sales', '0004_creditrecord_company_customer_company_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill_company, migrations.RunPython.noop),
    ]
