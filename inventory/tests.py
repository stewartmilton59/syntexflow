from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CompanyMembership
from core.models import Company
from inventory.forms import ProductForm
from inventory.models import (
    Category, Product, ProductBatch, StockAlert, InventoryAdjustment
)
from inventory.services import generate_stock_alerts


class ProductTypeTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Product Type Test Co')
        self.user = get_user_model().objects.create_user(
            username='product-type-manager',
            email='product-type-manager@example.com',
            password='StrongPass123',
            role='manager',
        )
        CompanyMembership.objects.create(user=self.user, company=self.company)
        self.client.force_login(self.user)

    def test_product_form_offers_requested_product_types(self):
        form = ProductForm()
        self.assertEqual(
            list(form.fields['product_type'].choices),
            [
                ('medicines', 'Medicines'),
                ('supplements', 'Supplements'),
                ('medical_supplies', 'Medical Supplies'),
            ],
        )

    def test_product_type_is_saved_and_shown_in_product_information(self):
        response = self.client.post(
            reverse('inventory:product_create'),
            {
                'name': 'Vitamin C',
                'generic_name': 'Ascorbic Acid',
                'product_type': 'supplements',
                'purchase_price': '1200.00',
            },
        )
        self.assertEqual(response.status_code, 302)

        product = Product.objects.get(name='Vitamin C')
        self.assertEqual(product.product_type, 'supplements')

        detail_response = self.client.get(
            reverse('inventory:product_detail', kwargs={'pk': product.pk})
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, 'Product Type:')
        self.assertContains(detail_response, 'Supplements')

        list_response = self.client.get(reverse('inventory:product_list'))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'Supplements')


class AdjustmentHistoryTests(TestCase):
    """The adjustment history page lists recorded adjustments and filters them."""

    def setUp(self):
        self.company = Company.objects.create(name='Adjustment History Test Co')
        self.user = get_user_model().objects.create_user(
            username='adjustment-history-manager',
            email='adjustment-history@example.com',
            password='StrongPass123',
            role='manager',
        )
        CompanyMembership.objects.create(user=self.user, company=self.company)
        self.client.force_login(self.user)
        self.product = Product.objects.create(
            name='History Test Product',
            sku='ADJ-HIST-1',
            purchase_price=Decimal('5.00'),
            selling_price=Decimal('7.00'),
            current_stock=15,
            company=self.company,
        )
        self.adjustment = InventoryAdjustment.objects.create(
            adjustment_number='ADJ-TEST-0001',
            product=self.product,
            reason='miscount',
            quantity=5,
            previous_quantity=10,
            new_quantity=15,
            notes='Found extra stock',
            created_by=self.user,
            company=self.company,
        )

    def test_history_lists_recorded_adjustments(self):
        response = self.client.get(reverse('inventory:adjustment_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ADJ-TEST-0001')
        self.assertContains(response, 'History Test Product')
        self.assertContains(response, 'Miscount')
        self.assertContains(response, 'Found extra stock')
        self.assertContains(
            response, 'href="/inventory/stock/adjustments/history/"'
        )

    def test_history_filters_by_reason_and_product(self):
        response = self.client.get(
            reverse('inventory:adjustment_list'), {'reason': 'damage'}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'ADJ-TEST-0001')

        response = self.client.get(
            reverse('inventory:adjustment_list'), {'product': 'ADJ-HIST-1'}
        )
        self.assertContains(response, 'ADJ-TEST-0001')


class StockAlertLifecycleTests(TestCase):
    """Alerts must appear for low/out-of-stock and short-expiring items, and
    clear automatically when stock is added or expiry dates move out of the
    warning window."""

    def setUp(self):
        self.company = Company.objects.create(name='Alerts Test Co')
        self.category = Category.objects.create(
            name='Antipyretics', slug='antipyretics-alerts', company=self.company
        )
        self.today = timezone.now().date()
        self.product = Product.objects.create(
            name='Paracetamol 500mg',
            sku='PCM-ALERT-1',
            category=self.category,
            purchase_price=Decimal('1.00'),
            selling_price=Decimal('2.00'),
            current_stock=50,
            reorder_level=10,
            company=self.company,
        )

    def active_alerts(self, alert_type=None):
        qs = StockAlert.objects.filter(product=self.product, status='active')
        if alert_type:
            qs = qs.filter(alert_type=alert_type)
        return qs

    def test_low_stock_alert_created_and_cleared_when_stock_added(self):
        self.product.current_stock = 5
        self.product.save()
        self.assertTrue(self.active_alerts('low_stock').exists())

        self.product.current_stock = 100
        self.product.save()
        self.assertFalse(self.active_alerts().exists())

    def test_out_of_stock_alert_then_partial_refill(self):
        self.product.current_stock = 0
        self.product.save()
        self.assertTrue(self.active_alerts('out_of_stock').exists())
        self.assertFalse(self.active_alerts('low_stock').exists())

        self.product.current_stock = 4
        self.product.save()
        self.assertFalse(self.active_alerts('out_of_stock').exists())
        self.assertTrue(self.active_alerts('low_stock').exists())

    def test_alert_reactivates_after_recovering_and_dropping_again(self):
        self.product.current_stock = 5
        self.product.save()
        self.active_alerts('low_stock').update(status='resolved')

        self.product.current_stock = 100
        self.product.save()
        self.product.current_stock = 3
        self.product.save()
        self.assertEqual(self.active_alerts('low_stock').count(), 1)

    def test_expiry_alert_cleared_when_expiry_date_extended(self):
        self.product.expiry_date = self.today + timedelta(days=30)
        self.product.save()
        self.assertTrue(self.active_alerts('expiring_soon').exists())

        self.product.expiry_date = self.today + timedelta(days=200)
        self.product.save()
        self.assertFalse(self.active_alerts().exists())

    def test_expired_alert_created_for_past_expiry_date(self):
        self.product.expiry_date = self.today - timedelta(days=5)
        self.product.save()
        self.assertTrue(self.active_alerts('expired').exists())

    def test_batch_expiry_alert_and_cleared_when_batch_removed(self):
        batch = ProductBatch.objects.create(
            product=self.product,
            company=self.company,
            batch_number='B-EXP-1',
            expiry_date=self.today + timedelta(days=10),
            quantity=20,
        )
        self.assertTrue(self.active_alerts('expiring_soon').exists())

        batch.quantity = 0
        batch.save()
        self.assertFalse(self.active_alerts().exists())

    def test_generate_stock_alerts_resolves_stale_alerts(self):
        StockAlert.objects.create(
            product=self.product,
            company=self.company,
            alert_type='low_stock',
            status='active',
            message='stale',
            current_value=1,
            threshold_value=10,
        )
        generate_stock_alerts()
        self.assertFalse(self.active_alerts('low_stock').exists())

    def test_generate_stock_alerts_creates_missing_alerts(self):
        Product.objects.filter(pk=self.product.pk).update(current_stock=2)
        generate_stock_alerts()
        self.assertTrue(self.active_alerts('low_stock').exists())

    def test_alert_page_and_exports_render(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            username='alertviewer',
            email='alertviewer@example.com',
            password='StrongPass123',
            role='admin',
        )
        self.client.force_login(user)
        self.product.current_stock = 1
        self.product.save()

        response = self.client.get('/inventory/stock/alerts/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Alert Center')
        self.assertContains(response, self.product.name)

        excel = self.client.get('/inventory/stock/alerts/export-excel/')
        self.assertEqual(excel.status_code, 200)
        self.assertEqual(
            excel['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

        pdf = self.client.get('/inventory/stock/alerts/export-pdf/')
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))
