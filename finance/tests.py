from datetime import date, datetime, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.company_context import reset_active_company_id, set_active_company_id
from core.models import Company
from finance.models import Expense
from finance.services import get_period_profit_report
from finance.views import _build_daily_rows
from inventory.models import Product
from sales.models import CreditRecord, Payment, Sale, SaleItem


class FinanceReportCreditRepaymentTests(TestCase):
    def test_credit_repayments_are_reported_separately_and_included_in_net_cash_flow(self):
        company = Company.objects.create(name='Finance Credit Report Test Co')
        company_token = set_active_company_id(company.pk)
        self.addCleanup(reset_active_company_id, company_token)

        sale = Sale.objects.create(
            company=company,
            status='completed',
            sale_date=timezone.make_aware(datetime.combine(date(2026, 10, 1), time.min)),
            total_amount=Decimal('100.00'),
        )
        repayment_date = date(2026, 10, 3)
        repayment = Payment.objects.create(
            company=company,
            sale=sale,
            amount=Decimal('25.00'),
            payment_method='cash',
            notes='Credit repayment for CRED-TEST',
        )
        Payment.objects.filter(pk=repayment.pk).update(
            created_at=timezone.make_aware(datetime.combine(repayment_date, time.min))
        )
        Expense.objects.create(
            company=company,
            description='Test expense',
            amount=Decimal('10.00'),
            expense_date=repayment_date,
        )

        rows = _build_daily_rows(date(2026, 10, 1), repayment_date)

        self.assertEqual(len(rows), 2)
        repayment_day = rows[0]
        self.assertEqual(repayment_day['date'], repayment_date)
        self.assertEqual(repayment_day['revenue'], Decimal('0.00'))
        self.assertEqual(repayment_day['credit_paid'], Decimal('25.00'))
        self.assertEqual(repayment_day['cash_inflow'], Decimal('25.00'))
        self.assertEqual(repayment_day['expenses'], Decimal('10.00'))
        self.assertEqual(repayment_day['net'], Decimal('15.00'))

        sale_day = rows[1]
        self.assertEqual(sale_day['revenue'], Decimal('100.00'))
        self.assertEqual(sale_day['credit_paid'], Decimal('0.00'))
        self.assertEqual(sale_day['net'], Decimal('100.00'))

    def test_finance_report_shows_credit_summary_below_cash_flow_kpis(self):
        company = Company.objects.create(name='Finance Credit Summary Test Co')
        company_token = set_active_company_id(company.pk)
        self.addCleanup(reset_active_company_id, company_token)
        user = get_user_model().objects.create_superuser(
            username='finance-report-admin',
            email='finance-report@example.com',
            password='test-password',
        )
        sale = Sale.objects.create(
            company=company,
            status='completed',
            total_amount=Decimal('100.00'),
        )
        credit = CreditRecord.objects.create(
            company=company,
            sale=sale,
            credit_amount=Decimal('60.00'),
            amount_paid=Decimal('20.00'),
            created_by=user,
        )
        Payment.objects.create(
            company=company,
            sale=sale,
            amount=Decimal('20.00'),
            payment_method='cash',
            notes=f'Credit repayment for {credit.credit_number}',
        )
        self.client.force_login(user)

        response = self.client.get(
            reverse('finance:finance_report'),
            {'from_date': date.today().isoformat(), 'to_date': date.today().isoformat()},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['credit_given'], 60.0)
        self.assertEqual(response.context['credit_collected'], 20.0)
        self.assertEqual(response.context['credit_outstanding'], 40.0)
        self.assertContains(response, 'Credit Given (period)')
        self.assertContains(response, 'Credit Collected (period)')
        self.assertContains(response, 'Credit Outstanding')

    def test_real_profit_adds_credit_sale_gross_profit_to_completed_net_profit(self):
        company = Company.objects.create(name='Finance Real Profit Test Co')
        company_token = set_active_company_id(company.pk)
        self.addCleanup(reset_active_company_id, company_token)
        user = get_user_model().objects.create_superuser(
            username='finance-profit-admin',
            email='finance-profit@example.com',
            password='test-password',
        )
        product = Product.objects.create(
            company=company,
            name='Test medicine',
            sku='FIN-REAL-PROFIT-1',
            purchase_price=Decimal('30.00'),
            selling_price=Decimal('50.00'),
            current_stock=10,
        )
        completed_sale = Sale.objects.create(
            company=company,
            status='completed',
            sale_date=timezone.make_aware(datetime.combine(date(2026, 10, 5), time.min)),
            total_amount=Decimal('100.00'),
        )
        SaleItem.objects.create(
            company=company,
            sale=completed_sale,
            product=product,
            quantity=2,
            unit_price=Decimal('50.00'),
        )
        credit_sale = Sale.objects.create(
            company=company,
            status='pending',
            has_credit=True,
            sale_date=timezone.make_aware(datetime.combine(date(2026, 10, 6), time.min)),
            total_amount=Decimal('100.00'),
        )
        SaleItem.objects.create(
            company=company,
            sale=credit_sale,
            product=product,
            quantity=1,
            unit_price=Decimal('100.00'),
        )
        CreditRecord.objects.create(
            company=company,
            sale=completed_sale,
            credit_amount=Decimal('10.00'),
        )
        CreditRecord.objects.create(
            company=company,
            sale=credit_sale,
            credit_amount=Decimal('100.00'),
        )
        Expense.objects.create(
            company=company,
            description='Test operating expense',
            amount=Decimal('10.00'),
            expense_date=date(2026, 10, 6),
        )

        report = get_period_profit_report(date(2026, 10, 1), date(2026, 10, 31))

        self.assertEqual(report['net_profit'], Decimal('30.00'))
        self.assertEqual(report['credit_sales_revenue'], Decimal('100.00'))
        self.assertEqual(report['credit_sales_cogs'], Decimal('30.00'))
        self.assertEqual(report['credit_gross_profit'], Decimal('70.00'))
        self.assertEqual(report['real_profit'], Decimal('100.00'))

        self.client.force_login(user)
        response = self.client.get(reverse('finance:dashboard'))
        yearly_report = next(
            period['report']
            for period in response.context['profit_periods']
            if period['key'] == 'year'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(yearly_report['net_profit'], 30.0)
        self.assertEqual(yearly_report['credit_gross_profit'], 70.0)
        self.assertEqual(yearly_report['real_profit'], 100.0)
        self.assertContains(response, 'Gross Profit on Credit Sales')
