from io import BytesIO
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from core.models import Company
from inventory.models import Category, Product, ProductBatch, StockAlert
from purchases.models import PurchaseOrder, PurchaseOrderItem, Supplier


class PurchaseOrderBatchWorkflowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='admin',
            email='admin@example.com',
            password='StrongPass123',
            role='admin'
        )
        self.client.force_login(self.user)

        self.company = Company.objects.create(name='Purchases Test Co')
        self.category = Category.objects.create(name='Antibiotics', slug='antibiotics', company=self.company)
        self.product = Product.objects.create(
            name='Amoxycillin 500mg',
            sku='AMX-001',
            category=self.category,
            purchase_price=Decimal('14.00'),
            selling_price=Decimal('20.00'),
            current_stock=0,
            reorder_level=5,
            batch_number='OLD-BATCH',
            expiry_date=date(2026, 1, 10),
            created_by=self.user,
            company=self.company,
        )
        self.supplier = Supplier.objects.create(
            name='Acme Pharmacy Supplies',
            phone='555-0100',
            company=self.company,
        )

    def test_purchase_order_can_store_invoice_supplier_batch_and_selling_details(self):
        response = self.client.post(
            reverse('purchases:purchase_order_create'),
            data={
                'notes': 'Receive supplier stock',
                'invoice_number': 'INV-1001',
                'supplier': str(self.supplier.id),
                'items-TOTAL_FORMS': '1',
                'items-INITIAL_FORMS': '0',
                'items-MIN_NUM_FORMS': '0',
                'items-MAX_NUM_FORMS': '1000',
                'items-0-product': str(self.product.id),
                'items-0-quantity': '5',
                'items-0-unit_price': '15.00',
                'items-0-batch_number': 'NEW-BATCH-001',
                'items-0-expiry_date': '2027-12-31',
                'items-0-markup_percent': '30',
                'items-0-selling_price': '19.50',
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        order = PurchaseOrder.objects.get(invoice_number='INV-1001')
        self.assertEqual(order.supplier, self.supplier)
        self.assertEqual(self.supplier.purchase_orders.get(), order)
        self.assertEqual(order.items.count(), 1)

        item = order.items.get()
        self.assertEqual(item.batch_number, 'NEW-BATCH-001')
        self.assertEqual(str(item.expiry_date), '2027-12-31')
        self.assertEqual(str(item.markup_percent), '30.00')
        self.assertEqual(str(item.selling_price), '19.50')

        self.product.refresh_from_db()
        self.assertEqual(self.product.current_stock, 5)
        self.assertEqual(str(self.product.purchase_price), '15.00')
        self.assertEqual(str(self.product.selling_price), '19.50')

        batch = ProductBatch.objects.get(product=self.product, batch_number='NEW-BATCH-001')
        self.assertEqual(str(batch.expiry_date), '2027-12-31')
        self.assertEqual(batch.quantity, 5)

    def test_existing_supplier_name_can_be_kept_without_supplier_relation(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            po_number='PO-LEGACY-001',
            supplier_name='Legacy supplier',
        )

        self.assertIsNone(order.supplier)
        self.assertEqual(order.supplier_name, 'Legacy supplier')

    def test_purchase_order_create_page_renders_empty_item_formset(self):
        response = self.client.get(
            reverse('purchases:purchase_order_create'),
            {'product': str(self.product.id)},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'items-TOTAL_FORMS')
        self.assertContains(response, self.product.name)
        self.assertContains(response, self.supplier.name)

    def test_stock_alerts_resolve_when_stock_is_replenished(self):
        alert = StockAlert.objects.create(
            product=self.product,
            company=self.company,
            alert_type='low_stock',
            message='Low stock',
            current_value=0,
            threshold_value=5,
            status='active',
        )

        self.product.current_stock = 6
        self.product.save(update_fields=['current_stock'])

        alert.refresh_from_db()
        self.assertEqual(alert.status, 'resolved')

    def test_supplier_spend_filter_uses_whole_order_total_and_deduplicates_items(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            supplier=self.supplier,
            status='completed',
            order_date=timezone.now(),
            total_amount=Decimal('100.00'),
        )
        for _ in range(2):
            PurchaseOrderItem.objects.create(
                company=self.company,
                purchase_order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal('50.00'),
            )

        response = self.client.get(
            reverse('purchases:supplier_list'),
            {
                'supplier': self.supplier.pk,
                'product': self.product.pk,
                'min_spend': '100',
                'max_spend': '100',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['summary']['order_count'], 1)
        self.assertEqual(response.context['summary']['total_spend'], Decimal('100.00'))
        self.assertEqual(response.context['orders'].paginator.count, 1)
        self.assertContains(response, 'Full order total')

    def test_supplier_detail_filters_date_item_and_cost_without_supplier_filter(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            supplier=self.supplier,
            status='completed',
            order_date=timezone.now(),
            total_amount=Decimal('75.00'),
        )
        PurchaseOrderItem.objects.create(
            company=self.company,
            purchase_order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal('75.00'),
        )

        response = self.client.get(
            reverse('purchases:supplier_detail', args=[self.supplier.pk]),
            {
                'from_date': timezone.localdate().isoformat(),
                'to_date': timezone.localdate().isoformat(),
                'product': self.product.pk,
                'min_spend': '75',
                'max_spend': '75',
                'supplier': 'not-a-filter-here',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['summary']['order_count'], 1)
        self.assertEqual(response.context['summary']['total_spend'], Decimal('75.00'))
        self.assertNotContains(response, 'name="supplier"')

    def test_supplier_spend_exports_pdf_and_excel(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            supplier=self.supplier,
            status='completed',
            total_amount=Decimal('125.00'),
        )
        PurchaseOrderItem.objects.create(
            company=self.company,
            purchase_order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal('125.00'),
        )

        excel_response = self.client.get(
            reverse('purchases:supplier_spend_export', args=['excel']),
            {'supplier': self.supplier.pk, 'product': self.product.pk},
        )
        self.assertEqual(excel_response.status_code, 200, excel_response.content[:300])
        self.assertEqual(
            excel_response['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        workbook = load_workbook(BytesIO(excel_response.content), data_only=True)
        sheet = workbook.active
        self.assertEqual(excel_response.status_code, 200)
        self.assertEqual(sheet['E7'].value, 125)
        self.assertEqual(sheet['B4'].value, 125)

        pdf_response = self.client.get(
            reverse('purchases:supplier_detail_spend_export', args=[self.supplier.pk, 'pdf']),
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_response.content.startswith(b'%PDF'))

    def test_supplier_spend_does_not_mix_cross_company_orders_or_items(self):
        other_company = Company.objects.create(name='Other Purchasing Co')
        other_category = Category.objects.create(
            name='Other category',
            slug='other-category',
            company=other_company,
        )
        other_product = Product.objects.create(
            name='Other company medicine',
            sku='OTHER-001',
            category=other_category,
            purchase_price=Decimal('12.00'),
            selling_price=Decimal('18.00'),
            company=other_company,
        )
        local_order = PurchaseOrder.objects.create(
            company=self.company,
            supplier=self.supplier,
            po_number='LOCAL-PO-001',
            status='completed',
            total_amount=Decimal('100.00'),
        )
        PurchaseOrderItem.objects.create(
            company=self.company,
            purchase_order=local_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal('100.00'),
        )
        PurchaseOrderItem.objects.create(
            company=other_company,
            purchase_order=local_order,
            product=other_product,
            quantity=1,
            unit_price=Decimal('900.00'),
        )
        PurchaseOrder.objects.create(
            company=other_company,
            supplier=self.supplier,
            po_number='FOREIGN-PO-001',
            status='completed',
            total_amount=Decimal('900.00'),
        )

        session = self.client.session
        session['active_company_id'] = str(self.company.pk)
        session.save()

        list_response = self.client.get(reverse('purchases:supplier_list'))

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(list_response.context['summary']['total_spend'], Decimal('100.00'))
        self.assertEqual(list_response.context['orders'].paginator.count, 1)
        self.assertNotContains(list_response, 'FOREIGN-PO-001')
        self.assertNotContains(list_response, other_product.name)
        local_supplier = next(
            supplier for supplier in list_response.context['suppliers']
            if supplier.pk == self.supplier.pk
        )
        self.assertEqual(local_supplier.completed_spend, Decimal('100.00'))

        excel_response = self.client.get(
            reverse('purchases:supplier_spend_export', args=['excel']),
        )
        workbook = load_workbook(BytesIO(excel_response.content), data_only=True)
        sheet = workbook.active
        self.assertEqual(sheet.max_row, 7)
        self.assertEqual(sheet['A7'].value, 'LOCAL-PO-001')
        self.assertEqual(sheet['D7'].value, self.product.name)

        detail_response = self.client.get(
            reverse('purchases:supplier_detail', args=[self.supplier.pk]),
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.context['orders'].paginator.count, 1)
        self.assertNotContains(detail_response, 'FOREIGN-PO-001')
        self.assertNotContains(detail_response, other_product.name)

    def test_supplier_purchase_orders_are_paginated_in_pages_of_ten(self):
        for index in range(11):
            PurchaseOrder.objects.create(
                company=self.company,
                supplier=self.supplier,
                po_number=f'PAGE-PO-{index:02d}',
                status='completed',
                total_amount=Decimal('10.00'),
            )

        list_url = reverse('purchases:supplier_list')
        first_page = self.client.get(list_url, {'supplier': self.supplier.pk})

        self.assertEqual(first_page.context['orders'].paginator.per_page, 10)
        self.assertEqual(len(first_page.context['orders']), 10)
        self.assertIn(2, [page['number'] for page in first_page.context['order_page_numbers']])
        self.assertContains(first_page, 'aria-label="Page 2"')

        second_page = self.client.get(
            list_url,
            {'supplier': self.supplier.pk, 'page': 2},
        )
        self.assertEqual(len(second_page.context['orders']), 1)

        detail_page = self.client.get(reverse('purchases:supplier_detail', args=[self.supplier.pk]))
        self.assertEqual(detail_page.context['orders'].paginator.per_page, 10)
        self.assertEqual(len(detail_page.context['orders']), 10)
        self.assertContains(detail_page, 'page=2')
