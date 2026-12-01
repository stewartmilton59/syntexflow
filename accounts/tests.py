from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.templatetags.static import static

from accounts.models import CompanyMembership
from accounts.permissions import has_permission
from core.models import Company, Document, DocumentRole


class CashierFinanceOnlyTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Cashier Access Test')
        self.cashier = get_user_model().objects.create_user(
            username='finance-cashier',
            email='finance-cashier@example.com',
            password='secret123',
            role='cashier',
        )
        CompanyMembership.objects.create(user=self.cashier, company=self.company)
        self.client.force_login(self.cashier)

    def test_cashier_is_redirected_from_non_financial_pages(self):
        for route_name in (
            'core:welcome',
            'core:dashboard',
            'core:documents',
            'inventory:product_list',
            'purchases:purchase_order_list',
            'sales:pos_view',
            'accounts:user_list',
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 403)
                self.assertContains(
                    response,
                    'Cashier accounts can only access financial pages.',
                    status_code=403,
                )

    def test_cashier_can_access_finance_and_own_account_pages_only(self):
        finance_response = self.client.get(reverse('finance:dashboard'))
        self.assertEqual(finance_response.status_code, 200)
        self.assertContains(finance_response, 'Financials')
        self.assertContains(finance_response, reverse('finance:expense_list'))
        self.assertContains(finance_response, reverse('finance:finance_report'))
        self.assertContains(finance_response, reverse('finance:expense_report'))
        for route_name in (
            'inventory:product_list',
            'purchases:purchase_order_list',
            'sales:pos_view',
            'accounts:user_list',
        ):
            self.assertNotContains(finance_response, reverse(route_name))

        self.assertEqual(self.client.get(reverse('accounts:profile')).status_code, 200)
        self.assertEqual(self.client.get(reverse('accounts:change_password')).status_code, 200)


class AuditorReadOnlyTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Auditor Access Test')
        self.auditor = get_user_model().objects.create_user(
            username='read-only-auditor',
            email='read-only-auditor@example.com',
            password='secret123',
            role='auditor',
        )
        CompanyMembership.objects.create(user=self.auditor, company=self.company)
        self.client.force_login(self.auditor)

    def test_auditor_login_shows_welcome_page_without_access_error(self):
        self.client.logout()
        response = self.client.post(
            reverse('accounts:login'),
            {'username': self.auditor.email, 'password': 'secret123'},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[0][0], reverse('core:welcome'))
        self.assertContains(response, 'Welcome To')
        self.assertContains(response, reverse('finance:dashboard'))
        self.assertContains(response, reverse('inventory:stock_list'))
        self.assertNotContains(response, 'Point of Sale')
        self.assertNotContains(response, 'Auditors can only access financial and stock records.')

    def test_auditor_sees_system_logo_and_name_on_welcome_and_dashboard(self):
        self.company.logo.save(
            'auditor-company-logo.png',
            SimpleUploadedFile(
                'auditor-company-logo.png',
                b'company logo',
                content_type='image/png',
            ),
        )
        self.addCleanup(self.company.logo.delete, save=False)

        for route_name in ('core:welcome', 'core:dashboard', 'finance:dashboard'):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, static('favicon.png'))
                self.assertContains(response, '<span>SyntexFlow</span>')
                self.assertNotContains(response, self.company.logo.url)

    def test_authenticated_auditor_login_page_redirects_to_welcome(self):
        response = self.client.get(reverse('accounts:login'), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[0][0], reverse('core:welcome'))
        self.assertNotContains(
            response,
            'Auditors can only access financial and stock records.',
        )

    def test_auditor_can_view_and_print_financial_and_stock_records(self):
        for route_name in (
            'finance:dashboard',
            'finance:finance_report',
            'finance:finance_report_pdf',
            'finance:expense_report',
            'inventory:product_list',
            'inventory:product_audit',
            'inventory:product_audit_print',
            'inventory:stock_list',
            'inventory:adjustment_list',
            'inventory:export_stock_pdf',
            'inventory:sales_report',
            'inventory:export_sales_pdf',
            'sales:sale_list',
            'sales:credit_list',
            'purchases:purchase_order_list',
            'core:dashboard',
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                if route_name == 'core:dashboard':
                    self.assertContains(response, 'Sales Performance')
                    self.assertContains(response, 'Inventory Status')
                    self.assertContains(response, 'Total Stock Value')
                    self.assertContains(response, 'Auditor Access Test')

    def test_auditor_cannot_use_write_views_or_mutate_data(self):
        for route_name in (
            'finance:expense_create',
            'finance:expense_category_create',
            'inventory:product_create',
            'inventory:stock_adjustment',
            'inventory:category_create',
            'sales:pos_view',
            'sales:customer_create',
            'purchases:purchase_order_create',
            'purchases:supplier_create',
            'accounts:user_list',
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 403)

        response = self.client.post(reverse('sales:sale_list'), {})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse('inventory:product_create'), {})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(has_permission(self.auditor, 'can_manage_users'))

    def test_auditor_can_view_only_documents_shared_with_them(self):
        documents = {
            'all': Document.objects.create(
                document_type='report',
                document_number='AUD-ALL',
                file=SimpleUploadedFile('all.txt', b'all'),
                visibility='all',
                created_by=self.auditor,
                company=self.company,
            ),
            'auditor_role': Document.objects.create(
                document_type='report',
                document_number='AUD-ROLE',
                file=SimpleUploadedFile('auditor.txt', b'auditor'),
                visibility='roles',
                created_by=get_user_model().objects.create_user(
                    username='document-owner',
                    email='document-owner@example.com',
                    role='manager',
                ),
                company=self.company,
            ),
            'hidden_role': Document.objects.create(
                document_type='report',
                document_number='AUD-HIDDEN-ROLE',
                file=SimpleUploadedFile('hidden-role.txt', b'hidden'),
                visibility='roles',
                created_by=get_user_model().objects.create_user(
                    username='other-document-owner',
                    email='other-document-owner@example.com',
                    role='manager',
                ),
                company=self.company,
            ),
            'selected_user': Document.objects.create(
                document_type='report',
                document_number='AUD-USER',
                file=SimpleUploadedFile('selected.txt', b'selected'),
                visibility='users',
                created_by=get_user_model().objects.create_user(
                    username='selected-document-owner',
                    email='selected-document-owner@example.com',
                    role='manager',
                ),
                company=self.company,
            ),
        }
        DocumentRole.objects.create(document=documents['auditor_role'], role='auditor')
        DocumentRole.objects.create(document=documents['hidden_role'], role='cashier')
        documents['selected_user'].visible_to_users.add(self.auditor)

        response = self.client.get(reverse('core:documents'))
        self.assertEqual(response.status_code, 200)
        for visible_number in ('AUD-ALL', 'AUD-ROLE', 'AUD-USER'):
            self.assertContains(response, visible_number)
        self.assertNotContains(response, 'AUD-HIDDEN-ROLE')
        self.assertNotContains(response, 'Upload Document')

    def test_auditor_can_download_shared_documents_but_not_hidden_documents(self):
        shared = Document.objects.create(
            document_type='report',
            document_number='AUD-DOWNLOAD',
            file=SimpleUploadedFile('shared.txt', b'shared contents'),
            visibility='all',
            created_by=get_user_model().objects.create_user(
                username='shared-document-owner',
                email='shared-document-owner@example.com',
                role='manager',
            ),
            company=self.company,
        )
        hidden = Document.objects.create(
            document_type='report',
            document_number='AUD-NO-DOWNLOAD',
            file=SimpleUploadedFile('private.txt', b'private contents'),
            visibility='users',
            created_by=get_user_model().objects.create_user(
                username='private-document-owner',
                email='private-document-owner@example.com',
                role='manager',
            ),
            company=self.company,
        )

        response = self.client.get(reverse('core:document_download', args=[shared.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'shared contents')

        response = self.client.get(reverse('core:document_download', args=[hidden.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            'You do not have permission to view this document.',
            status_code=403,
        )

    def test_restricted_pages_render_access_denied_page_and_document_writes_remain_blocked(self):
        response = self.client.get(reverse('accounts:user_list'))
        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            'Auditors can only access financial and stock records.',
            status_code=403,
        )

        response = self.client.post(reverse('core:documents'), {})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse('core:document_delete', args=['00000000-0000-0000-0000-000000000000']))
        self.assertEqual(response.status_code, 403)

    def test_auditor_pages_hide_write_controls(self):
        for route_name, forbidden_text in (
            ('finance:dashboard', 'Record Expense'),
            ('finance:expense_list', 'Add Expense'),
            ('finance:expense_category_list', 'Add Category'),
            ('inventory:product_list', 'Add New Product'),
            ('purchases:purchase_order_list', 'New Purchase Order'),
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, forbidden_text)


class ManagerUserManagementTests(TestCase):
    """Managers can add and delete staff users, but not administrators."""

    def setUp(self):
        self.company = Company.objects.create(name='Manager User Test Co')
        self.other_company = Company.objects.create(name='Other User Test Co')
        self.manager = get_user_model().objects.create_user(
            username='manager-user-admin',
            email='manager-user-admin@example.com',
            password='StrongPass123!x',
            role='manager',
        )
        CompanyMembership.objects.create(user=self.manager, company=self.company)
        self.client.force_login(self.manager)

    def make_user(self, email, role, company):
        user = get_user_model().objects.create_user(
            username=email.split('@')[0],
            email=email,
            password='StrongPass123!x',
            role=role,
        )
        CompanyMembership.objects.create(user=user, company=company)
        return user

    def create_payload(self, email, role, company):
        return {
            'username': email.split('@')[0],
            'email': email,
            'first_name': 'New',
            'last_name': 'User',
            'role': role,
            'companies': [str(company.pk)],
            'password1': 'StrongPass123!x',
            'password2': 'StrongPass123!x',
        }

    def test_manager_can_add_staff_user(self):
        response = self.client.get(reverse('accounts:user_create'))
        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            reverse('accounts:user_create'),
            self.create_payload('new-staff@example.com', 'cashier', self.company),
        )
        self.assertEqual(response.status_code, 302)
        created = get_user_model().objects.get(email='new-staff@example.com')
        self.assertEqual(created.role, 'cashier')
        self.assertTrue(
            created.company_memberships.filter(company=self.company).exists()
        )

    def test_manager_cannot_add_admin_or_user_to_another_company(self):
        response = self.client.post(
            reverse('accounts:user_create'),
            self.create_payload('new-admin@example.com', 'admin', self.company),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            get_user_model().objects.filter(email='new-admin@example.com').exists()
        )

        response = self.client.post(
            reverse('accounts:user_create'),
            self.create_payload('outside@example.com', 'cashier', self.other_company),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            get_user_model().objects.filter(email='outside@example.com').exists()
        )

    def test_manager_can_delete_staff_user_in_own_company(self):
        target = self.make_user('delete-me@example.com', 'cashier', self.company)
        response = self.client.post(
            reverse('accounts:user_delete', args=[target.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(get_user_model().objects.filter(pk=target.pk).exists())

    def test_manager_cannot_delete_admin_or_user_from_another_company(self):
        admin = self.make_user('admin-target@example.com', 'admin', self.company)
        outside = self.make_user(
            'outside-target@example.com', 'cashier', self.other_company
        )
        for target in (admin, outside):
            with self.subTest(target=target.email):
                response = self.client.post(
                    reverse('accounts:user_delete', args=[target.pk])
                )
                self.assertEqual(response.status_code, 302)
                self.assertTrue(
                    get_user_model().objects.filter(pk=target.pk).exists()
                )

    def test_user_list_shows_manager_controls_only_for_allowed_actions(self):
        staff = self.make_user('staff-list@example.com', 'cashier', self.company)
        admin = self.make_user('admin-list@example.com', 'admin', self.company)
        response = self.client.get(reverse('accounts:user_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Add New User')
        self.assertContains(response, f"confirmDelete('{staff.pk}'")
        self.assertNotContains(response, f"confirmDelete('{admin.pk}'")
