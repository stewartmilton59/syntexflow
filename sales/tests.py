import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.company_context import reset_active_company_id, set_active_company_id
from core.models import Company
from inventory.models import Product, ProductBatch, StockMovement
from sales.models import (
    CreditRecord, Customer, Payment, Sale, SaleItem, SaleItemBatch
)


class RepeatedProductStockMovementTests(TestCase):
    def test_same_product_multiple_times_on_invoice_records_sequential_stock(self):
        company = Company.objects.create(name='Repeated Sale Test Co')
        product = Product.objects.create(
            name='Paracetamol 500mg',
            sku='PCM-REPEAT-1',
            purchase_price=Decimal('1.00'),
            selling_price=Decimal('2.00'),
            current_stock=200,
            company=company,
        )
        ProductBatch.objects.create(
            product=product,
            company=company,
            batch_number='PCM-BATCH-1',
            quantity=200,
            purchase_price=Decimal('1.00'),
            selling_price=Decimal('2.00'),
        )
        sale = Sale.objects.create(
            company=company,
            status='pending',
        )
        for _ in range(2):
            SaleItem.objects.create(
                sale=sale,
                product=product,
                quantity=50,
                unit_price=Decimal('2.00'),
                company=company,
            )

        company_token = set_active_company_id(company.pk)
        self.addCleanup(reset_active_company_id, company_token)
        sale.complete_sale()

        movements = list(
            StockMovement.objects.filter(
                reference_type='Sale',
                reference_id=str(sale.pk),
                product=product,
            ).order_by('-previous_quantity')
        )
        self.assertEqual(len(movements), 2)
        self.assertEqual(
            [
                (movement.quantity, movement.previous_quantity, movement.new_quantity)
                for movement in movements
            ],
            [(50, 200, 150), (50, 150, 100)],
        )
        product.refresh_from_db()
        self.assertEqual(product.current_stock, 100)


class SaleDeleteBatchRestoreTests(TestCase):
    """Deleting a sale must restore batch allocation stock without a NameError."""

    def test_superuser_delete_restores_batch_allocations(self):
        company = Company.objects.create(name='Delete Restore Test Co')
        user = get_user_model().objects.create_user(
            username='delete-restore-admin',
            email='delete-restore@example.com',
            password='StrongPass123',
            role='admin',
            is_superuser=True,
            is_staff=True,
        )
        product = Product.objects.create(
            name='Restored Product',
            sku='DEL-RESTORE-1',
            purchase_price=Decimal('5.00'),
            selling_price=Decimal('10.00'),
            current_stock=70,
            company=company,
        )
        batch = ProductBatch.objects.create(
            product=product,
            company=company,
            batch_number='DEL-BATCH-1',
            quantity=70,
            purchase_price=Decimal('5.00'),
            selling_price=Decimal('10.00'),
        )
        sale = Sale.objects.create(company=company, status='completed')
        item = SaleItem.objects.create(
            sale=sale,
            product=product,
            quantity=30,
            unit_price=Decimal('10.00'),
            company=company,
        )
        SaleItemBatch.objects.create(
            sale_item=item,
            batch=batch,
            quantity=30,
            unit_price=Decimal('10.00'),
            company=company,
        )

        self.client.force_login(user)
        response = self.client.post(
            reverse('sales:sale_delete', kwargs={'pk': sale.pk})
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Sale.objects.filter(pk=sale.pk).exists())
        batch.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(batch.quantity, 100)
        self.assertEqual(product.current_stock, 100)
        self.assertTrue(
            StockMovement.objects.filter(
                product=product,
                movement_type='adjustment',
                notes__contains=sale.invoice_number,
            ).exists()
        )


class PartialPosSaleTests(TestCase):
    def test_partial_payment_completes_sale_and_records_only_the_balance_as_credit(self):
        company = Company.objects.create(name='POS Partial Payment Co')
        user = get_user_model().objects.create_superuser(
            username='pos-admin',
            email='pos-admin@example.com',
            password='test-password',
        )
        product = Product.objects.create(
            name='Amoxicillin 500mg',
            sku='AMOX-PARTIAL-1',
            purchase_price=Decimal('40.00'),
            selling_price=Decimal('100.00'),
            current_stock=10,
            company=company,
        )
        ProductBatch.objects.create(
            product=product,
            company=company,
            batch_number='AMOX-BATCH-1',
            quantity=10,
            purchase_price=Decimal('40.00'),
            selling_price=Decimal('100.00'),
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse('sales:pos_save_sale'),
            data=json.dumps({
                'customer_name': 'Walk-in customer',
                'items': [{
                    'product_id': str(product.pk),
                    'quantity': 1,
                    'unit_price': '100.00',
                }],
                'payment_amount': '40.00',
                'payment_method': 'cash',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200, response.content)
        sale = Sale.objects.get(pk=response.json()['sale_id'])
        self.assertEqual(sale.status, 'completed')
        self.assertEqual(sale.payment_status, 'partial')
        self.assertEqual(sale.total_amount, Decimal('100.00'))
        self.assertEqual(sale.amount_paid, Decimal('40.00'))

        payment = Payment.objects.get(sale=sale)
        self.assertEqual(payment.amount, Decimal('40.00'))

        credit = CreditRecord.objects.get(sale=sale)
        self.assertEqual(credit.credit_amount, Decimal('100.00'))
        self.assertEqual(credit.amount_paid, Decimal('40.00'))
        self.assertEqual(credit.remaining_balance, Decimal('60.00'))
        self.assertEqual(credit.status, 'partial')

        product.refresh_from_db()
        self.assertEqual(product.current_stock, 9)


class CreditSettlementTests(TestCase):
    def test_paying_the_remaining_balance_settles_the_credit_and_the_sale(self):
        company = Company.objects.create(name='Credit Settlement Co')
        user = get_user_model().objects.create_superuser(
            username='credit-admin',
            email='credit-admin@example.com',
            password='test-password',
        )
        customer = Customer.objects.create(
            company=company,
            first_name='Amina',
            last_name='Mwakasege',
            tin='123456789',
            fin='987654321',
            phone_number='+255712345678',
            address='Market Street',
            city='Dar es Salaam',
            state='Dar es Salaam',
            current_balance=Decimal('60.00'),
        )
        sale = Sale.objects.create(
            company=company,
            customer=customer,
            status='completed',
            payment_status='partial',
            has_credit=True,
            total_amount=Decimal('100.00'),
            amount_paid=Decimal('40.00'),
            credit_amount=Decimal('60.00'),
            created_by=user,
        )
        credit = CreditRecord.objects.create(
            company=company,
            sale=sale,
            customer=customer,
            credit_amount=Decimal('100.00'),
            amount_paid=Decimal('40.00'),
            created_by=user,
        )
        self.assertEqual(credit.remaining_balance, Decimal('60.00'))
        self.assertEqual(credit.status, 'partial')

        self.client.force_login(user)
        response = self.client.post(
            reverse('sales:credit_payment', args=[credit.pk]),
            data={'amount': '60.00', 'payment_method': 'cash'},
        )

        self.assertEqual(response.status_code, 302)

        credit.refresh_from_db()
        self.assertEqual(credit.amount_paid, Decimal('100.00'))
        self.assertEqual(credit.remaining_balance, Decimal('0.00'))
        self.assertEqual(credit.status, 'paid')

        sale.refresh_from_db()
        self.assertEqual(sale.amount_paid, Decimal('100.00'))
        self.assertEqual(sale.credit_amount, Decimal('0.00'))
        self.assertEqual(sale.payment_status, 'paid')

        settlement = Payment.objects.get(
            sale=sale,
            notes__startswith='Credit repayment',
        )
        self.assertEqual(settlement.amount, Decimal('60.00'))

        customer.refresh_from_db()
        self.assertEqual(customer.current_balance, Decimal('0.00'))

        detail = self.client.get(reverse('sales:credit_detail', args=[credit.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Remaining Balance')
        self.assertContains(detail, 'fully paid')

        credit_list = self.client.get(reverse('sales:credit_list'))
        self.assertEqual(credit_list.status_code, 200)
        self.assertContains(credit_list, 'Remaining Balance')

    def test_credit_payment_form_prefills_the_remaining_balance(self):
        company = Company.objects.create(name='Credit Form Co')
        user = get_user_model().objects.create_superuser(
            username='credit-form-admin',
            email='credit-form-admin@example.com',
            password='test-password',
        )
        sale = Sale.objects.create(
            company=company,
            status='completed',
            payment_status='partial',
            has_credit=True,
            total_amount=Decimal('100.00'),
            amount_paid=Decimal('25.00'),
            credit_amount=Decimal('75.00'),
            created_by=user,
        )
        credit = CreditRecord.objects.create(
            company=company,
            sale=sale,
            credit_amount=Decimal('100.00'),
            amount_paid=Decimal('25.00'),
            created_by=user,
        )

        self.client.force_login(user)
        response = self.client.get(reverse('sales:credit_payment', args=[credit.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].initial['amount'], Decimal('75.00'))
        self.assertEqual(response.context['form'].fields['amount'].widget.attrs['max'], '75.00')
        self.assertContains(response, 'Pay Full Balance')
        self.assertContains(response, 'Remaining Balance: TZS 75')

        detail = self.client.get(reverse('sales:credit_detail', args=[credit.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Outstanding balance')
        self.assertContains(detail, 'Complete Payment')
