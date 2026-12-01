import io
from datetime import date
from decimal import Decimal

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from xhtml2pdf import pisa

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import get_template
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.models import ActivityLog, Company
from sales.models import Payment, Sale

from . import services
from .forms import ExpenseCategoryForm, ExpenseForm
from .models import Expense, ExpenseCategory


def _finance_allowed(user):
    return user.is_administrator or user.is_superuser or user.role in ('manager', 'auditor', 'cashier')


def _finance_required(view_func):
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            messages.warning(request, 'Please login to continue.')
            return redirect('accounts:login')
        if not _finance_allowed(request.user):
            messages.error(request, 'Access Denied. You do not have permission to view financial data.')
            return redirect('core:dashboard')
        return view_func(request, *args, **kwargs)
    return wrapper


def _get_date_range(request):
    """Parse from/to date filters from request."""
    from_date = request.GET.get('from_date') or request.GET.get('from')
    to_date = request.GET.get('to_date') or request.GET.get('to')

    try:
        start = date.fromisoformat(from_date) if from_date else None
    except ValueError:
        start = None
    try:
        end = date.fromisoformat(to_date) if to_date else None
    except ValueError:
        end = None

    if not start:
        # UPDATED: Start from January 1st of the current year instead of the 1st of the current month
        start = date.today().replace(month=1, day=1)
    if not end:
        end = date.today()

    if start > end:
        start, end = end, start

    return start, end


def _log(user, action, model_name, obj=None, extra=''):
    try:
        ActivityLog.objects.create(
            user=user,
            action=action,
            model_name=model_name,
            object_id=str(obj.pk) if obj else '',
            object_repr=str(obj) if obj else '',
            changes={},
            ip_address=None,
        )
    except Exception:
        pass


@login_required
@_finance_required
def finance_dashboard_view(request):
    """Main financial dashboard with P&L, estimates, charts and tables."""
    start, end = _get_date_range(request)
    period_label = f"{start.strftime('%d %b %Y')} - {end.strftime('%d %b %Y')}"

    revenue = services.get_revenue(start, end)
    cogs = services.get_cogs(start, end)
    gross_profit = services.get_gross_profit(start, end)
    expenses = services.get_expenses_total(start, end)
    purchases = services.get_purchases_total(start, end)
    net_profit = services.get_net_profit(start, end)

    stock_value = services.get_stock_value()
    stock_sale_value = services.get_stock_sale_value()
    stock_est_profit = services.get_stock_estimated_profit()
    estimated_total_profit = services.get_estimated_total_profit(start, end)

    # Realized profit breakdown for today / this week / this month / this year
    from datetime import date as _date, timedelta as _timedelta
    _today = _date.today()
    profit_today = services.get_period_profit_report(_today, _today)
    profit_week = services.get_period_profit_report(_today - _timedelta(days=6), _today)
    profit_month = services.get_period_profit_report(_today.replace(day=1), _today)
    profit_year = services.get_period_profit_report(_today.replace(month=1, day=1), _today)

    # FIXED: Subtitles updated to accurately reflect the math in the backend
    profit_periods = [
        {'key': 'today', 'label': 'Today', 'sub': "Today's activity", 'report': profit_today},
        {'key': 'week', 'label': 'This Week', 'sub': 'Last 7 days', 'report': profit_week},
        {'key': 'month', 'label': 'This Month', 'sub': 'Month to date', 'report': profit_month},
        {'key': 'year', 'label': 'This Year', 'sub': 'Year to date', 'report': profit_year},
    ]

    for period in profit_periods:
        for k in ('revenue', 'cogs', 'gross_profit', 'expenses', 'net_profit',
                  'credit_collected', 'cash_received', 'real_cogs',
                  'credit_sales_revenue', 'credit_sales_cogs',
                  'credit_gross_profit', 'real_profit'):
            period['report'][k] = float(period['report'][k])
        period['report']['margin'] = float(period['report']['margin'])
        period['report']['real_margin'] = float(period['report']['real_margin'])

    credit_given = services.get_total_credit_given(start, end)
    credit_collected = services.get_credit_collected(start, end)
    credit_outstanding = services.get_credit_outstanding()

    context = {
        'start': start,
        'end': end,
        'period_label': period_label,

        'revenue': float(revenue),
        'cogs': float(cogs),
        'gross_profit': float(gross_profit),
        'gross_margin': float((gross_profit / revenue * 100)) if revenue else 0.0,
        'expenses': float(expenses),
        'purchases': float(purchases),
        'net_profit': float(net_profit),
        'net_margin': float((net_profit / revenue * 100)) if revenue else 0.0,
        'sales_count': services.get_sales_count(start, end),
        'expense_count': services.get_expense_count(start, end),

        'stock_value': float(stock_value),
        'stock_sale_value': float(stock_sale_value),
        'stock_est_profit': float(stock_est_profit),
        'estimated_total_profit': float(estimated_total_profit),
        'stock_profit_margin': float((stock_est_profit / stock_value * 100)) if stock_value else 0.0,

        'profit_periods': profit_periods,

        'credit_given': float(credit_given),
        'credit_collected': float(credit_collected),
        'credit_outstanding': float(credit_outstanding),

        'payment_methods': services.get_payment_methods_breakdown(start, end),
        'expenses_by_category': services.get_expenses_by_category(start, end),
        'monthly_series': services.get_monthly_series(6, end),
        'daily_sales': services.get_daily_sales_series(7, end),
        'top_products': services.get_top_selling_products(start, end),

        'recent_expenses': services.get_recent_expenses(),
        'recent_purchases': services.get_recent_purchases(),
        'recent_sales': services.get_recent_sales(),
        'customer_credits': services.get_customer_credit_balances(),

        'frequent_categories': ExpenseCategory.objects.filter(is_frequent=True, is_active=True).order_by('name'),
        'categories': ExpenseCategory.objects.filter(is_active=True).order_by('-is_frequent', 'name'),
    }
    return render(request, 'finance/dashboard.html', context)


@login_required
@_finance_required
def expense_list_view(request):
    """List expenses with filters and quick add."""
    expenses_qs = Expense.objects.select_related('category', 'created_by').all()

    start, end = _get_date_range(request)
    expenses_qs = expenses_qs.filter(expense_date__gte=start, expense_date__lte=end)

    category_filter = request.GET.get('category', '')
    if category_filter:
        expenses_qs = expenses_qs.filter(category_id=category_filter)

    payment_filter = request.GET.get('payment_method', '')
    if payment_filter:
        expenses_qs = expenses_qs.filter(payment_method=payment_filter)

    search = request.GET.get('q', '')
    if search:
        expenses_qs = expenses_qs.filter(description__icontains=search)

    total = expenses_qs.aggregate(total=Sum('amount'))['total'] or 0

    paginator = Paginator(expenses_qs.order_by('-expense_date', '-created_at'), 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    context = {
        'expenses': page_obj,
        'start': start,
        'end': end,
        'total': float(total),
        'categories': ExpenseCategory.objects.filter(is_active=True).order_by('name'),
        'frequent_categories': ExpenseCategory.objects.filter(is_frequent=True, is_active=True),
        'category_filter': category_filter,
        'payment_filter': payment_filter,
        'search': search,
        'form': ExpenseForm(),
    }
    return render(request, 'finance/expense_list.html', context)


@login_required
@_finance_required
@require_http_methods(["POST"])
def expense_create_view(request):
    """Create a new expense."""
    form = ExpenseForm(request.POST)
    if form.is_valid():
        expense = form.save(commit=False)
        expense.created_by = request.user
        expense.save()
        _log(request.user, 'create', 'Expense', expense, f'Added expense TSh {expense.amount}')
        messages.success(request, f'Expense of TSh {expense.amount} recorded successfully.')
    else:
        errors = '; '.join(f"{field}: {', '.join(errs)}" for field, errs in form.errors.items())
        messages.error(request, f'Could not save expense: {errors or "Invalid data"}')

    next_url = request.POST.get('next', '')
    if next_url:
        return redirect(next_url)
    return redirect('finance:expense_list')


@login_required
@_finance_required
@require_http_methods(["POST"])
def expense_delete_view(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id)
    _log(request.user, 'delete', 'Expense', expense, f'Deleted expense TSh {expense.amount}')
    expense.delete()
    messages.success(request, 'Expense deleted successfully.')
    return redirect('finance:expense_list')


@login_required
@_finance_required
def expense_category_list_view(request):
    """Expense categories list + create."""
    categories = ExpenseCategory.objects.annotate(
        expense_total=Sum('expenses__amount'),
        expense_count=Count('expenses'),
    ).order_by('-is_frequent', 'name')

    form = ExpenseCategoryForm()
    if request.method == 'POST':
        form = ExpenseCategoryForm(request.POST)
        if form.is_valid():
            cat = form.save()
            _log(request.user, 'create', 'ExpenseCategory', cat, f'Created category {cat.name}')
            messages.success(request, f'Category "{cat.name}" created successfully.')
            return redirect('finance:expense_category_list')

    context = {
        'categories': categories,
        'form': form,
        'total_spend': float(Expense.objects.aggregate(t=Sum('amount'))['t'] or 0),
        'total_count': Expense.objects.count(),
        'frequent_count': ExpenseCategory.objects.filter(is_frequent=True).count(),
    }
    return render(request, 'finance/expense_category_list.html', context)


@login_required
@_finance_required
def expense_category_edit_view(request, category_id):
    category = get_object_or_404(ExpenseCategory, id=category_id)
    if request.method == 'POST':
        form = ExpenseCategoryForm(request.POST, instance=category)
        if form.is_valid():
            form.save()
            _log(request.user, 'update', 'ExpenseCategory', category, f'Updated category {category.name}')
            messages.success(request, f'Category "{category.name}" updated successfully.')
            return redirect('finance:expense_category_list')
    else:
        form = ExpenseCategoryForm(instance=category)

    context = {'form': form, 'category': category}
    return render(request, 'finance/expense_category_form.html', context)


@login_required
@_finance_required
@require_http_methods(["POST"])
def expense_category_delete_view(request, category_id):
    category = get_object_or_404(ExpenseCategory, id=category_id)
    name = category.name
    category.delete()
    _log(request.user, 'delete', 'ExpenseCategory', None, f'Deleted category {name}')
    messages.success(request, f'Category "{name}" deleted successfully.')
    return redirect('finance:expense_category_list')


@login_required
@_finance_required
def expense_category_expenses_view(request, category_id):
    """Expenses within a single (frequent) category - grouped by category."""
    category = get_object_or_404(ExpenseCategory, id=category_id)
    start, end = _get_date_range(request)
    expenses = Expense.objects.filter(
        category=category,
        expense_date__gte=start,
        expense_date__lte=end,
    ).select_related('created_by').order_by('-expense_date')

    total = expenses.aggregate(t=Sum('amount'))['t'] or 0

    context = {
        'category': category,
        'expenses': expenses,
        'start': start,
        'end': end,
        'total': float(total),
    }
    return render(request, 'finance/expense_category_detail.html', context)


@login_required
@_finance_required
@require_http_methods(["POST"])
def expense_quick_add_ajax_view(request):
    """AJAX quick-add for expenses (used from the dashboard)."""
    form = ExpenseForm(request.POST)
    if form.is_valid():
        expense = form.save(commit=False)
        expense.created_by = request.user
        expense.save()
        _log(request.user, 'create', 'Expense', expense, f'Added expense TSh {expense.amount}')
        return JsonResponse({'success': True, 'message': 'Expense recorded.'})
    return JsonResponse({'success': False, 'errors': form.errors}, status=400)


# ==============================================================================
# REPORTS (Expense Records + Finance Report)
# ==============================================================================

def _hex_color(value, fallback='0D5C3A'):
    """Normalise a '#RRGGBB' colour into an openpyxl-friendly 'RRGGBB'."""
    if not value:
        return fallback
    return str(value).lstrip('#').upper() or fallback


def _get_company(request):
    return getattr(request, 'company', None) or Company.objects.first()


def _company_info(company):
    """Small branding dict used by the PDF templates."""
    if not company:
        return {
            'name': 'Company',
            'address': '',
            'phone': '',
            'email': '',
            'tin': '',
            'currency_symbol': 'TSh',
            'primary_color': '#0d5c3a',
        }
    address = (
        f"P.O.BOX {company.p_o_box} {company.location}".strip()
        if company.p_o_box and company.location
        else (company.p_o_box or company.address or '')
    )
    return {
        'name': company.name,
        'address': address,
        'phone': company.phone,
        'email': company.email,
        'tin': company.tax_id,
        'currency_symbol': company.currency_symbol,
        'primary_color': company.primary_color,
    }


def _filter_expenses(request):
    """Apply the shared date/category/payment/search filters to expenses."""
    qs = Expense.objects.select_related('category', 'created_by').all()
    start, end = _get_date_range(request)
    qs = qs.filter(expense_date__gte=start, expense_date__lte=end)

    category_filter = request.GET.get('category', '')
    if category_filter:
        qs = qs.filter(category_id=category_filter)

    payment_filter = request.GET.get('payment_method', '')
    if payment_filter:
        qs = qs.filter(payment_method=payment_filter)

    search = request.GET.get('q', '').strip()
    if search:
        qs = qs.filter(
            Q(description__icontains=search)
            | Q(paid_to__icontains=search)
            | Q(reference_number__icontains=search)
            | Q(expense_number__icontains=search)
        )

    qs = qs.order_by('-expense_date', '-created_at')
    return qs, start, end, category_filter, payment_filter, search


def _build_daily_rows(start, end):
    """Aggregate sales, credit repayments, and expenses per day."""
    # Cash invoices count in full on the sale date.
    cash_sales_rows = (
        Sale.objects.filter(
            status='completed',
            sale_date__date__gte=start,
            sale_date__date__lte=end,
            credit_records__isnull=True,
        )
        .annotate(day=TruncDate('sale_date'))
        .values('day')
        .annotate(revenue=Sum('total_amount'), count=Count('id'))
    )
    sales_map = {row['day']: row for row in cash_sales_rows if row['day']}

    # Credit sales contribute only what was collected: the down payment on
    # the sale date, and the balance as a credit repayment later.
    credit_downpayment_rows = (
        Payment.objects.filter(
            created_at__date__gte=start,
            created_at__date__lte=end,
            sale__credit_records__isnull=False,
        )
        .exclude(notes__startswith='Credit repayment')
        .annotate(day=TruncDate('created_at'))
        .values('day')
        .annotate(revenue=Sum('amount'), count=Count('sale', distinct=True))
    )
    for row in credit_downpayment_rows:
        if not row['day']:
            continue
        existing = sales_map.get(row['day'])
        if existing:
            existing['revenue'] = _as_decimal(existing['revenue']) + _as_decimal(row['revenue'])
            existing['count'] += row['count']
        else:
            sales_map[row['day']] = row

    credit_rows = (
        Payment.objects.filter(
            notes__startswith='Credit repayment',
            created_at__date__gte=start,
            created_at__date__lte=end,
        )
        .annotate(day=TruncDate('created_at'))
        .values('day')
        .annotate(total=Sum('amount'))
    )
    credit_map = {row['day']: row['total'] for row in credit_rows if row['day']}

    expense_rows = (
        Expense.objects.filter(expense_date__gte=start, expense_date__lte=end)
        .values('expense_date')
        .annotate(total=Sum('amount'), count=Count('id'))
    )
    expense_map = {row['expense_date']: row for row in expense_rows if row['expense_date']}

    rows = []
    for day in sorted(set(sales_map) | set(credit_map) | set(expense_map), reverse=True):
        sale = sales_map.get(day)
        expense = expense_map.get(day)
        revenue = _as_decimal(sale['revenue']) if sale else Decimal('0.00')
        credit_paid = _as_decimal(credit_map.get(day))
        spent = _as_decimal(expense['total']) if expense else Decimal('0.00')
        cash_inflow = revenue + credit_paid
        rows.append({
            'date': day,
            'sales_count': sale['count'] if sale else 0,
            'revenue': revenue,
            'credit_paid': credit_paid,
            'expense_count': expense['count'] if expense else 0,
            'expenses': spent,
            'cash_inflow': cash_inflow,
            'net': cash_inflow - spent,
        })
    return rows


def _as_decimal(value):
    return Decimal(value) if value is not None else Decimal('0.00')


@login_required
@_finance_required
def expense_report_view(request):
    """Expense Records report with filters and PDF/Excel export."""
    expenses_qs, start, end, category_filter, payment_filter, search = _filter_expenses(request)

    total = _as_decimal(expenses_qs.aggregate(total=Sum('amount'))['total'])
    count = expenses_qs.count()

    method_labels = dict(Expense.PAYMENT_METHODS)
    method_rows = (
        expenses_qs.values('payment_method')
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('-total')
    )
    method_breakdown = [
        {
            'label': method_labels.get(row['payment_method'], row['payment_method']),
            'total': float(_as_decimal(row['total'])),
            'count': row['count'],
        }
        for row in method_rows
    ]

    category_rows = (
        expenses_qs.values('category__name', 'category__color')
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('-total')[:6]
    )

    paginator = Paginator(expenses_qs, 25)
    page_obj = paginator.get_page(request.GET.get('page'))
    company = _get_company(request)

    context = {
        'expenses': page_obj,
        'start': start,
        'end': end,
        'total': float(total),
        'count': count,
        'method_breakdown': method_breakdown,
        'by_category': list(category_rows),
        'categories': ExpenseCategory.objects.filter(is_active=True).order_by('name'),
        'category_filter': category_filter,
        'payment_filter': payment_filter,
        'search': search,
        'payment_methods': Expense.PAYMENT_METHODS,
        'currency_symbol': company.currency_symbol if company else 'TSh',
    }
    return render(request, 'finance/expense_report.html', context)


@login_required
@_finance_required
def export_expense_report_pdf_view(request):
    """Export the filtered Expense Records report to PDF."""
    expenses_qs, start, end, category_filter, payment_filter, search = _filter_expenses(request)
    expenses = list(expenses_qs)
    total = sum((_as_decimal(e.amount) for e in expenses), Decimal('0.00'))
    company = _get_company(request)

    context = {
        'expenses': expenses,
        'total': float(total),
        'count': len(expenses),
        'start': start,
        'end': end,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'company_info': _company_info(company),
        'search': search,
        'category_filter': category_filter,
        'payment_filter': payment_filter,
    }

    template = get_template('finance/expense_report_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Expense_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)
    return response


@login_required
@_finance_required
def export_expense_report_excel_view(request):
    """Export the filtered Expense Records report to Excel (.xlsx)."""
    expenses_qs, start, end, category_filter, payment_filter, search = _filter_expenses(request)
    expenses = list(expenses_qs)
    total = sum((_as_decimal(e.amount) for e in expenses), Decimal('0.00'))
    company = _get_company(request)
    brand = _hex_color(company.primary_color if company else None)

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Expense Records"
    worksheet.views.sheetView[0].showGridLines = True

    header_fill = PatternFill(start_color=brand, end_color=brand, fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")
    total_fill = PatternFill(start_color="E6F0EC", end_color="E6F0EC", fill_type="solid")
    total_font = Font(name="Calibri", size=11, bold=True, color=brand)
    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB'),
    )
    total_border = Border(
        top=Side(style='thin', color=brand),
        bottom=Side(style='double', color=brand),
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
    )

    worksheet['A1'] = company.name if company else 'Expense Records'
    worksheet['A1'].font = Font(name="Calibri", size=14, bold=True, color=brand)
    worksheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=10)

    worksheet['A2'] = f"Period: {start.strftime('%d/%m/%Y')} - {end.strftime('%d/%m/%Y')}"
    worksheet['A2'].font = Font(name="Calibri", size=10, color="555555")
    worksheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=10)

    headers = [
        "S/N", "Expense No.", "Date", "Category", "Description",
        "Method", "Paid To", "Reference", "Amount", "Recorded By",
    ]
    header_row = 4
    worksheet.append([])
    worksheet.append(headers)
    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=header_row, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    row_idx = header_row + 1
    for idx, expense in enumerate(expenses, start=1):
        values = [
            idx,
            expense.expense_number,
            expense.expense_date.strftime('%Y-%m-%d') if expense.expense_date else '',
            expense.category.name if expense.category else 'Uncategorized',
            expense.description or '',
            expense.get_payment_method_display(),
            expense.paid_to or '',
            expense.reference_number or '',
            float(_as_decimal(expense.amount)),
            (expense.created_by.get_full_name() or expense.created_by.username) if expense.created_by else '',
        ]
        worksheet.append(values)
        for col_num in range(1, len(headers) + 1):
            cell = worksheet.cell(row=row_idx, column=col_num)
            cell.border = thin_border
            if row_idx % 2 == 0:
                cell.fill = zebra_fill
            if col_num == 9:
                cell.alignment = Alignment(horizontal="right")
                cell.number_format = '#,##0.00'
        row_idx += 1

    worksheet.append([])
    worksheet.append(["", "", "", "", "", "", "", "TOTAL", float(_as_decimal(total)), ""])
    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=row_idx, column=col_num)
        cell.fill = total_fill
        cell.font = total_font
        cell.border = total_border
        if col_num == 9:
            cell.alignment = Alignment(horizontal="right")
            cell.number_format = '#,##0.00'

    widths = [6, 20, 12, 20, 36, 14, 22, 18, 16, 22]
    for col_num, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(col_num)].width = width

    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    filename = f"Expense_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@_finance_required
def export_expense_pdf_view(request, expense_id):
    """Export a single expense record to PDF."""
    expense = get_object_or_404(Expense, id=expense_id)
    company = _get_company(request)

    context = {
        'expense': expense,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'company_info': _company_info(company),
    }

    template = get_template('finance/expense_receipt_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Expense_{expense.expense_number}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)
    return response


@login_required
@_finance_required
def finance_report_view(request):
    """Daily Sales vs Expenses report."""
    start, end = _get_date_range(request)
    rows = _build_daily_rows(start, end)
    company = _get_company(request)
    credit_given = services.get_total_credit_given(start, end)
    credit_collected = services.get_credit_collected(start, end)
    credit_outstanding = services.get_credit_outstanding()

    totals = {
        'revenue': sum((r['revenue'] for r in rows), Decimal('0.00')),
        'credit_paid': sum((r['credit_paid'] for r in rows), Decimal('0.00')),
        'expenses': sum((r['expenses'] for r in rows), Decimal('0.00')),
        'sales_count': sum(r['sales_count'] for r in rows),
        'expense_count': sum(r['expense_count'] for r in rows),
    }
    totals['cash_inflow'] = totals['revenue'] + totals['credit_paid']
    totals['net'] = totals['cash_inflow'] - totals['expenses']
    totals['margin'] = (
        (totals['net'] / totals['cash_inflow'] * 100)
        if totals['cash_inflow'] else Decimal('0.00')
    )

    chart_rows = list(reversed(rows))[-30:]
    context = {
        'rows': rows,
        'start': start,
        'end': end,
        'totals': totals,
        'credit_given': float(credit_given),
        'credit_collected': float(credit_collected),
        'credit_outstanding': float(credit_outstanding),
        'chart_labels': [r['date'].strftime('%d/%m') for r in chart_rows],
        'chart_revenue': [float(r['revenue']) for r in chart_rows],
        'chart_credit_paid': [float(r['credit_paid']) for r in chart_rows],
        'chart_expenses': [float(r['expenses']) for r in chart_rows],
        'currency_symbol': company.currency_symbol if company else 'TSh',
    }
    return render(request, 'finance/finance_report.html', context)


@login_required
@_finance_required
def export_finance_report_pdf_view(request):
    """Export the daily Finance report to PDF."""
    start, end = _get_date_range(request)
    rows = _build_daily_rows(start, end)
    company = _get_company(request)

    totals = {
        'revenue': sum((r['revenue'] for r in rows), Decimal('0.00')),
        'credit_paid': sum((r['credit_paid'] for r in rows), Decimal('0.00')),
        'expenses': sum((r['expenses'] for r in rows), Decimal('0.00')),
        'sales_count': sum(r['sales_count'] for r in rows),
        'expense_count': sum(r['expense_count'] for r in rows),
    }
    totals['cash_inflow'] = totals['revenue'] + totals['credit_paid']
    totals['net'] = totals['cash_inflow'] - totals['expenses']

    context = {
        'rows': rows,
        'start': start,
        'end': end,
        'totals': totals,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'company_info': _company_info(company),
    }

    template = get_template('finance/finance_report_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Finance_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)
    return response


@login_required
@_finance_required
def export_finance_report_excel_view(request):
    """Export the daily Finance report to Excel (.xlsx)."""
    start, end = _get_date_range(request)
    rows = _build_daily_rows(start, end)
    company = _get_company(request)
    brand = _hex_color(company.primary_color if company else None)

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Finance Report"
    worksheet.views.sheetView[0].showGridLines = True

    header_fill = PatternFill(start_color=brand, end_color=brand, fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")
    total_fill = PatternFill(start_color="E6F0EC", end_color="E6F0EC", fill_type="solid")
    total_font = Font(name="Calibri", size=11, bold=True, color=brand)
    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB'),
    )
    total_border = Border(
        top=Side(style='thin', color=brand),
        bottom=Side(style='double', color=brand),
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
    )

    worksheet['A1'] = company.name if company else 'Finance Report'
    worksheet['A1'].font = Font(name="Calibri", size=14, bold=True, color=brand)
    worksheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)

    worksheet['A2'] = f"Period: {start.strftime('%d/%m/%Y')} - {end.strftime('%d/%m/%Y')}"
    worksheet['A2'].font = Font(name="Calibri", size=10, color="555555")
    worksheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=8)

    headers = [
        "Date", "Sales Count", "Sales Revenue", "Credit Paid",
        "Expense Count", "Total Expenses", "Net Cash Flow", "Margin %",
    ]
    header_row = 4
    worksheet.append([])
    worksheet.append(headers)
    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=header_row, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    row_idx = header_row + 1
    for row in rows:
        margin = (
            row['net'] / row['cash_inflow'] * 100
            if row['cash_inflow'] else Decimal('0.00')
        )
        values = [
            row['date'].strftime('%Y-%m-%d'),
            row['sales_count'],
            float(row['revenue']),
            float(row['credit_paid']),
            row['expense_count'],
            float(row['expenses']),
            float(row['net']),
            float(margin),
        ]
        worksheet.append(values)
        for col_num in range(1, len(headers) + 1):
            cell = worksheet.cell(row=row_idx, column=col_num)
            cell.border = thin_border
            if row_idx % 2 == 0:
                cell.fill = zebra_fill
            if col_num in (3, 4, 6, 7):
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal="right")
            elif col_num == 8:
                cell.number_format = '0.0'
                cell.alignment = Alignment(horizontal="right")
            else:
                cell.alignment = Alignment(horizontal="center")
        row_idx += 1

    total_revenue = sum((r['revenue'] for r in rows), Decimal('0.00'))
    total_credit_paid = sum((r['credit_paid'] for r in rows), Decimal('0.00'))
    total_expenses = sum((r['expenses'] for r in rows), Decimal('0.00'))
    total_cash_inflow = total_revenue + total_credit_paid
    total_net = total_cash_inflow - total_expenses
    total_margin = (
        total_net / total_cash_inflow * 100
        if total_cash_inflow else Decimal('0.00')
    )

    worksheet.append([])
    worksheet.append([
        "TOTAL",
        sum(r['sales_count'] for r in rows),
        float(total_revenue),
        float(total_credit_paid),
        sum(r['expense_count'] for r in rows),
        float(total_expenses),
        float(total_net),
        float(total_margin),
    ])
    total_row_idx = worksheet.max_row
    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=total_row_idx, column=col_num)
        cell.fill = total_fill
        cell.font = total_font
        cell.border = total_border
        if col_num in (3, 4, 6, 7):
            cell.number_format = '#,##0.00'
            cell.alignment = Alignment(horizontal="right")
        elif col_num == 8:
            cell.number_format = '0.0'
            cell.alignment = Alignment(horizontal="right")

    widths = [14, 12, 18, 18, 14, 18, 18, 12]
    for col_num, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(col_num)].width = width

    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    filename = f"Finance_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response