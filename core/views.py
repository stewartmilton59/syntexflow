from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test, permission_required
from django.contrib import messages
from django.db.models import Sum, Count, Q, F
from django.db.models import DecimalField
from django.db.models.functions import TruncDate, TruncMonth, Coalesce
from django.utils import timezone
from django.utils.timezone import now, timedelta
from django.core.paginator import Paginator
from django.http import JsonResponse, HttpResponse, FileResponse
from django.views.decorators.http import require_http_methods
from decimal import Decimal
import csv
import json
import os

from .models import Company, PaymentMethod, ActivityLog, Notification, SystemSetting, Document
from .forms import CompanyForm, CompanyManageForm, SystemSettingForm, DocumentForm
from accounts.decorators import role_required
from accounts.permissions import normalize_role
from accounts.models import UserActivityLog, User, CompanyMembership
from core.company_context import get_active_company_id, set_active_company_id
from sales.models import Sale, Payment, SaleItem, Customer, CreditRecord
from inventory.models import Product, StockMovement
from core.decorators import administrator_required, dashboard_required


@login_required
@dashboard_required
def dashboard_view(request):
    """Main dashboard with comprehensive statistics"""
    current_time = timezone.now()

    # ========== SALES STATISTICS ==========

    def _period_sales(start, end):
        """Money actually received in a date range.

        Cash sales count at their full invoice value on the sale date. Credit
        sales count only the amount collected (down payment and later
        repayments), so a partial payment never shows the unpaid balance as
        revenue.
        """
        cash_sales = Sale.objects.filter(
            sale_date__gte=start,
            sale_date__lt=end,
            status='completed',
            credit_records__isnull=True,
        ).aggregate(
            total=Sum('total_amount'),
            count=Count('id')
        )
        credit_payments = Payment.objects.filter(
            created_at__gte=start,
            created_at__lt=end,
            sale__credit_records__isnull=False,
        ).aggregate(
            total=Sum('amount'),
            count=Count('sale', distinct=True)
        )
        return {
            'total': (cash_sales['total'] or Decimal('0')) + (credit_payments['total'] or Decimal('0')),
            'count': (cash_sales['count'] or 0) + (credit_payments['count'] or 0),
            'credit_total': credit_payments['total'] or Decimal('0'),
            'credit_count': credit_payments['count'] or 0,
        }

    # Today's sales = cash invoices today + payments received today on
    # credit sales (both down payments and later repayments).
    today_start = timezone.localtime(current_time).replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)
    yesterday_start = today_start - timedelta(days=1)
    yesterday_end = today_start

    today_sales = _period_sales(today_start, today_end)

    # Yesterday's sales for comparison, using the same logic as today.
    yesterday_sales = _period_sales(yesterday_start, yesterday_end)

    # Weekly sales
    week_start = today_start - timedelta(days=6)
    weekly_sales = _period_sales(week_start, today_end)

    # Monthly sales
    month_start = today_start.replace(day=1)
    monthly_sales = _period_sales(month_start, today_end)

    # Yearly sales
    year_start = today_start.replace(month=1, day=1)
    yearly_sales = _period_sales(year_start, today_end)

    # Calculate percentage change
    if yesterday_sales['total'] > 0:
        vs_yesterday = ((today_sales['total'] - yesterday_sales['total']) / yesterday_sales['total']) * 100
        today_sales['vs_yesterday'] = round(float(vs_yesterday), 1)
    else:
        today_sales['vs_yesterday'] = 100 if today_sales['total'] > 0 else 0

    # ========== INVENTORY STATISTICS ==========
    # Simplified - directly from Product model (no batches)
    stock_totals = Product.objects.filter(is_active=True).aggregate(
        total_qty=Sum('current_stock'),
        total_stock_value=Sum(
            F('current_stock') * F('purchase_price'),
            output_field=DecimalField(),
        ),
        total_selling_value=Sum(
            F('current_stock') * Coalesce('selling_price', 'purchase_price'),
            output_field=DecimalField(),
        ),
    )
    total_stock_quantity = stock_totals['total_qty'] or 0
    total_stock_value = stock_totals['total_stock_value'] or Decimal('0')
    total_selling_value = stock_totals['total_selling_value'] or Decimal('0')

    # Expected profit
    expected_profit = total_selling_value - total_stock_value
    profit_percentage = (expected_profit / total_stock_value * 100) if total_stock_value > 0 else Decimal('0')

    # ========== ALERTS ==========

    # Low stock count
    low_stock_count = Product.objects.filter(
        is_active=True,
        current_stock__lte=F('reorder_level'),
        current_stock__gt=0
    ).count()

    # Out of stock count
    out_of_stock_count = Product.objects.filter(
        is_active=True,
        current_stock=0
    ).count()

    # Low stock items list
    low_stock_items = Product.objects.filter(
        is_active=True,
        current_stock__lte=F('reorder_level')
    ).order_by('current_stock')[:1]

    # ========== CHARTS DATA ==========

    today = today_start.date()
    month_ago = today - timedelta(days=30)

    # Last 7 days sales data - cash invoices plus money collected on credit
    # sales, matching the KPIs above.
    last_7_days_start = today - timedelta(days=6)
    daily_rows = Sale.objects.filter(
        sale_date__date__gte=last_7_days_start,
        sale_date__date__lte=today,
        status='completed',
        credit_records__isnull=True,
    ).annotate(day=TruncDate('sale_date')).values('day').annotate(
        total=Sum('total_amount')
    )
    daily_credit_rows = Payment.objects.filter(
        created_at__date__gte=last_7_days_start,
        created_at__date__lte=today,
        sale__credit_records__isnull=False,
    ).annotate(day=TruncDate('created_at')).values('day').annotate(
        total=Sum('amount')
    )
    daily_total_map = {row['day']: row['total'] or Decimal('0') for row in daily_rows}
    for row in daily_credit_rows:
        daily_total_map[row['day']] = (
            daily_total_map.get(row['day'], Decimal('0')) + (row['total'] or Decimal('0'))
        )

    sales_data = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        sales_data.append({
            'date': day.strftime('%d/%m'),
            'amount': float(daily_total_map.get(day) or Decimal('0')),
        })

    # Monthly sales chart (last 6 months) - same cash-received logic.
    first_chart_month = (today.replace(day=1) - timedelta(days=30 * 5)).replace(day=1)
    monthly_rows = Sale.objects.filter(
        sale_date__date__gte=first_chart_month,
        sale_date__date__lte=today,
        status='completed',
        credit_records__isnull=True,
    ).annotate(month=TruncMonth('sale_date')).values('month').annotate(
        total=Sum('total_amount')
    )
    monthly_credit_rows = Payment.objects.filter(
        created_at__date__gte=first_chart_month,
        created_at__date__lte=today,
        sale__credit_records__isnull=False,
    ).annotate(month=TruncMonth('created_at')).values('month').annotate(
        total=Sum('amount')
    )
    monthly_total_map = {
        row['month'].date().replace(day=1): row['total'] or Decimal('0')
        for row in monthly_rows
    }
    for row in monthly_credit_rows:
        month_key = row['month'].date().replace(day=1)
        monthly_total_map[month_key] = (
            monthly_total_map.get(month_key, Decimal('0')) + (row['total'] or Decimal('0'))
        )

    monthly_chart_data = []
    for i in range(5, -1, -1):
        month = today.replace(day=1) - timedelta(days=30 * i)
        month_start = month.replace(day=1)
        monthly_chart_data.append({
            'month': month.strftime('%b %Y'),
            'total': float(monthly_total_map.get(month_start) or Decimal('0')),
        })

    # Payment methods chart
    payment_chart_data = list(Payment.objects.filter(
        sale__status='completed',
        created_at__date__gte=month_ago
    ).values('payment_method').annotate(
        total=Sum('amount')
    ).order_by('-total'))

    payment_method_names = dict(Payment.PAYMENT_METHODS)
    for item in payment_chart_data:
        item['method'] = payment_method_names.get(item['payment_method'], item['payment_method'])
        item['total'] = float(item['total']) if item['total'] else 0

    # Credits chart: credit issued vs credit collected (last 7 days)
    credit_issued_rows = CreditRecord.objects.filter(
        created_at__date__gte=last_7_days_start,
        created_at__date__lte=today
    ).annotate(day=TruncDate('created_at')).values('day').annotate(
        total=Sum('credit_amount')
    )
    credit_issued_map = {row['day']: row['total'] for row in credit_issued_rows}

    credit_collected_rows = Payment.objects.filter(
        created_at__date__gte=last_7_days_start,
        created_at__date__lte=today,
        notes__startswith='Credit repayment'
    ).annotate(day=TruncDate('created_at')).values('day').annotate(
        total=Sum('amount')
    )
    credit_collected_map = {row['day']: row['total'] for row in credit_collected_rows}

    credit_chart_data = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        credit_chart_data.append({
            'date': day.strftime('%d/%m'),
            'issued': float(credit_issued_map.get(day) or Decimal('0')),
            'collected': float(credit_collected_map.get(day) or Decimal('0')),
        })

    # ========== TOP PRODUCTS ==========

    top_products = SaleItem.objects.filter(
        sale__status='completed',
        sale__sale_date__date__gte=month_ago
    ).values(
        'product__id',
        'product__name',
        'product__generic_name',
        'product__current_stock',
        'product__reorder_level'
    ).annotate(
        total_quantity=Sum('quantity'),
        total_revenue=Sum('subtotal')
    ).order_by('-total_quantity')[:10]

    top_products_list = []
    for product in top_products:
        top_products_list.append({
            'id': product['product__id'],
            'name': product['product__name'],
            'generic_name': product['product__generic_name'] or '',
            'current_stock': product['product__current_stock'] or 0,
            'reorder_level': product['product__reorder_level'] or 0,
            'total_quantity': float(product['total_quantity']) if product['total_quantity'] else 0,
            'total_revenue': float(product['total_revenue']) if product['total_revenue'] else 0,
        })

    # ========== RECENT SALES ==========

    recent_sales = Sale.objects.filter(
        status='completed'
    ).select_related('customer', 'created_by').order_by('-created_at')[:10]

    # Recent credit records (pending/partial) to show on dashboard
    recent_credits = CreditRecord.objects.select_related('sale', 'customer').filter(
        status__in=['pending', 'partial']
    ).order_by('-updated_at', '-created_at')[:10]

    total_credit_outstanding = CreditRecord.objects.filter(
        status__in=['pending', 'partial', 'overdue']
    ).aggregate(total=Sum('remaining_balance'))['total'] or Decimal('0')
    # ========== RECENT ACTIVITIES ==========

    recent_activities = UserActivityLog.objects.select_related('user').all()
    if getattr(request, 'company', None) is not None:
        member_ids = CompanyMembership.objects.filter(
            company_id=request.company.pk
        ).values_list('user_id', flat=True)
        recent_activities = recent_activities.filter(user_id__in=list(member_ids))
    recent_activities = recent_activities.order_by('-created_at')[:15]

    context = {
        'current_time': current_time,
        'today_sales': {
            'total': float(today_sales['total']),
            'count': today_sales['count'],
            'vs_yesterday': today_sales['vs_yesterday'],
            'credit_total': float(today_sales['credit_total'])
        },
        'weekly_sales': {
            'total': float(weekly_sales['total']),
            'count': weekly_sales['count'],
            'credit_total': float(weekly_sales['credit_total'])
        },
        'monthly_sales': {
            'total': float(monthly_sales['total']),
            'count': monthly_sales['count'],
            'credit_total': float(monthly_sales['credit_total'])
        },
        'yearly_sales': {
            'total': float(yearly_sales['total']),
            'count': yearly_sales['count'],
            'credit_total': float(yearly_sales['credit_total'])
        },
        'total_stock_value': float(total_stock_value),
        'total_selling_value': float(total_selling_value),
        'total_stock_quantity': total_stock_quantity,
        'expected_profit': float(expected_profit),
        'profit_percentage': float(profit_percentage),
        'low_stock_count': low_stock_count,
        'out_of_stock_count': out_of_stock_count,
        'expiring_soon_count': 0,  # No batch tracking
        'low_stock_items': low_stock_items,
        'sales_data': sales_data,
        'monthly_chart_data': monthly_chart_data,
        'payment_chart_data': payment_chart_data,
        'credit_chart_data': credit_chart_data,
        'top_products': top_products_list,
        'recent_sales': recent_sales,
        'recent_credits': recent_credits,
        'total_credit_outstanding': float(total_credit_outstanding),
        'recent_activities': recent_activities,
    }

    return render(request, 'core/dashboard.html', context)


@login_required
@user_passes_test(lambda u: u.is_administrator or u.is_superuser)
def company_settings_view(request):
    """Company information settings"""
    company = getattr(request, 'company', None) or Company.objects.first()
    if not company:
        company = Company.objects.create(name='agentflow Pharmacy')

    if request.method == 'POST':
        form = CompanyForm(request.POST, request.FILES, instance=company)
        if form.is_valid():
            form.save()

            messages.success(request, 'Company information updated successfully!')
            return redirect('core:company_settings')
    else:
        form = CompanyForm(instance=company)

    payment_methods = company.payment_methods.all()

    context = {
        'form': form,
        'company': company,
        'payment_methods': payment_methods,
    }
    return render(request, 'core/company_settings.html', context)


@login_required
@user_passes_test(lambda u: u.is_administrator or u.is_superuser)
@require_http_methods(["POST"])
def payment_method_ajax_view(request):
    """AJAX endpoint to save/delete individual payment methods immediately."""
    company = getattr(request, 'company', None) or Company.objects.first()
    if not company:
        return JsonResponse({'success': False, 'error': 'No company configured.'}, status=400)

    action = request.POST.get('action', 'save')

    if action == 'delete':
        pm_id = request.POST.get('pm_id', '').strip()
        if not pm_id or pm_id.startswith('new'):
            return JsonResponse({'success': True, 'deleted': True})
        try:
            pm = PaymentMethod.objects.get(id=pm_id, company=company)
            pm.delete()
        except PaymentMethod.DoesNotExist:
            pass
        return JsonResponse({'success': True, 'deleted': True})

    bank_name = request.POST.get('bank_name', '').strip()
    account_name = request.POST.get('account_name', '').strip()
    account_number = request.POST.get('account_number', '').strip()
    is_active = request.POST.get('is_active') == 'on'

    if not bank_name or not account_number:
        return JsonResponse({'success': False, 'error': 'Bank name and account number are required.'}, status=400)

    pm_id = request.POST.get('pm_id', '').strip()
    if pm_id and not pm_id.startswith('new'):
        try:
            pm = PaymentMethod.objects.get(id=pm_id, company=company)
            pm.bank_name = bank_name
            pm.account_name = account_name
            pm.account_number = account_number
            pm.is_active = is_active
            pm.save()
            return JsonResponse({
                'success': True,
                'pm_id': str(pm.id),
                'message': 'Payment method updated.',
            })
        except PaymentMethod.DoesNotExist:
            pass

    pm = PaymentMethod.objects.create(
        company=company,
        bank_name=bank_name,
        account_name=account_name,
        account_number=account_number,
        is_active=is_active,
    )
    return JsonResponse({
        'success': True,
        'pm_id': str(pm.id),
        'message': 'Payment method added.',
    })


@login_required
@user_passes_test(lambda u: u.is_administrator or u.is_superuser)
def system_settings_view(request):
    """System settings"""
    settings = SystemSetting.objects.all()

    if request.method == 'POST':
        for setting in settings:
            value = request.POST.get(setting.setting_key)
            if value is not None:
                setting.setting_value = value
                setting.save()

        messages.success(request, 'System settings updated successfully!')
        return redirect('core:system_settings')

    settings_by_type = {}
    for setting in settings:
        settings_by_type.setdefault(setting.setting_type, []).append(setting)

    context = {
        'settings_by_type': settings_by_type,
    }
    return render(request, 'core/system_settings.html', context)


@login_required
def notifications_view(request):
    """View all notifications"""
    notifications = Notification.objects.filter(user=request.user)

    if request.GET.get('mark_all_read'):
        notifications.update(is_read=True, read_at=timezone.now())
        messages.success(request, 'All notifications marked as read')
        return redirect('core:notifications')

    notification_id = request.GET.get('read')
    if notification_id:
        notification = get_object_or_404(Notification, id=notification_id, user=request.user)
        notification.mark_as_read()
        return redirect('core:notifications')

    paginator = Paginator(notifications, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'notifications': page_obj,
        'unread_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'core/notifications.html', context)


@login_required
def mark_notification_read(request, notification_id):
    if request.method == 'POST':
        notification = get_object_or_404(Notification, id=notification_id, user=request.user)
        notification.mark_as_read()
        return JsonResponse({'status': 'success'})
    return JsonResponse({'status': 'error'}, status=400)


def _merge_activity_logs(action_filter='', from_date='', to_date='', user=None, limit=2000):
    """Merge UserActivityLog and ActivityLog into one chronological list of dicts.

    Covers every kind of activity: page visits, logins/logouts, and all
    create/update/delete actions (products, sales, purchases, payments, etc.)
    Each source is bounded to the most recent ``limit`` rows so the merge and
    in-memory sort cannot grow without limit as the log tables accumulate.
    """
    ualogs = UserActivityLog.objects.select_related('user')
    alogs = ActivityLog.objects.select_related('user')

    if user:
        ualogs = ualogs.filter(user=user)
        alogs = alogs.filter(user=user)
    if action_filter:
        ualogs = ualogs.filter(action=action_filter)
        alogs = alogs.filter(action=action_filter)
    if from_date:
        ualogs = ualogs.filter(created_at__date__gte=from_date)
        alogs = alogs.filter(created_at__date__gte=from_date)
    if to_date:
        ualogs = ualogs.filter(created_at__date__lte=to_date)
        alogs = alogs.filter(created_at__date__lte=to_date)

    entries = []
    for log in ualogs.order_by('-created_at')[:limit]:
        entries.append({
            'created_at': log.created_at,
            'user': log.user,
            'action': log.action,
            'model_name': log.model_name or '',
            'description': log.description or '',
            'url': '',
            'ip_address': log.ip_address,
            'user_agent': log.user_agent,
        })
    for log in alogs.order_by('-created_at')[:limit]:
        entries.append({
            'created_at': log.created_at,
            'user': log.user,
            'action': log.action,
            'model_name': log.model_name or '',
            'description': log.object_repr or log.url or '',
            'url': log.url or '',
            'ip_address': log.ip_address,
            'user_agent': log.user_agent,
        })

    entries.sort(key=lambda e: e['created_at'], reverse=True)
    return entries


@login_required
@permission_required('core.view_activitylog', raise_exception=True)
def activity_logs_view(request):
    """View all system activity logs (page visits, logins, creates, sales, etc.)"""
    action_filter = request.GET.get('action', '')
    from_date = request.GET.get('from_date', '')
    to_date = request.GET.get('to_date', '')

    entries = _merge_activity_logs(action_filter, from_date, to_date)

    # Statistics
    total_logs = len(entries)
    login_count = sum(1 for e in entries if e['action'] == 'login')
    create_count = sum(1 for e in entries if e['action'] == 'create')
    delete_count = sum(1 for e in entries if e['action'] == 'delete')

    # Pagination
    paginator = Paginator(entries, 50)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'logs': page_obj,
        'action_filter': action_filter,
        'from_date': from_date,
        'to_date': to_date,
        'total_logs': total_logs,
        'login_count': login_count,
        'create_count': create_count,
        'delete_count': delete_count,
    }
    return render(request, 'core/activity_logs.html', context)


@login_required
@permission_required('core.view_activitylog', raise_exception=True)
def export_activity_logs(request):
    """Export all activity logs to CSV"""
    action_filter = request.GET.get('action', '')
    from_date = request.GET.get('from_date', '')
    to_date = request.GET.get('to_date', '')

    entries = _merge_activity_logs(action_filter, from_date, to_date)

    # Create CSV response
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="activity_logs.csv"'

    writer = csv.writer(response)
    writer.writerow(['Timestamp', 'User', 'Action', 'Model', 'Description', 'URL', 'IP Address'])

    for log in entries:
        writer.writerow([
            log['created_at'].strftime('%Y-%m-%d %H:%M:%S'),
            log['user'].get_full_name() if log['user'] else 'System/Deleted',
            log['action'],
            log['model_name'] or '',
            log['description'] or '',
            log['url'] or '',
            log['ip_address'] or ''
        ])

    return response


@login_required
@permission_required('accounts.delete_useractivitylog', raise_exception=True)
def delete_all_activity_logs(request):
    """Delete all activity logs"""
    if request.method == 'POST':
        # Get count before deletion
        count = UserActivityLog.objects.count() + ActivityLog.objects.count()

        # Delete all logs
        UserActivityLog.objects.all().delete()
        ActivityLog.objects.all().delete()

        # Log this action
        UserActivityLog.objects.create(
            user=request.user,
            action='delete',
            model_name='UserActivityLog',
            description=f'Deleted all {count} activity logs',
            ip_address=request.META.get('REMOTE_ADDR'),
            user_agent=request.META.get('HTTP_USER_AGENT', '')
        )

        messages.success(request, f'Successfully deleted {count} activity logs.')
        return redirect('core:activity_logs')

    return redirect('core:activity_logs')


@login_required
@permission_required('accounts.delete_useractivitylog', raise_exception=True)
def delete_old_activity_logs(request):
    """Delete activity logs older than specified days"""
    if request.method == 'POST':
        days = int(request.POST.get('days', 30))

        # Calculate cutoff date
        cutoff_date = timezone.now() - timedelta(days=days)

        # Get count before deletion
        count = UserActivityLog.objects.filter(created_at__lt=cutoff_date).count() + \
                ActivityLog.objects.filter(created_at__lt=cutoff_date).count()

        # Delete old logs
        UserActivityLog.objects.filter(created_at__lt=cutoff_date).delete()
        ActivityLog.objects.filter(created_at__lt=cutoff_date).delete()

        # Log this action
        UserActivityLog.objects.create(
            user=request.user,
            action='delete',
            model_name='UserActivityLog',
            description=f'Deleted {count} activity logs older than {days} days',
            ip_address=request.META.get('REMOTE_ADDR'),
            user_agent=request.META.get('HTTP_USER_AGENT', '')
        )

        messages.success(request, f'Successfully deleted {count} activity logs older than {days} days.')
        return redirect('core:activity_logs')

    return redirect('core:activity_logs')


@login_required
def welcome_view(request):
    """Welcome / landing page shown right after login with looping background video."""

    UserActivityLog.objects.create(
        user=request.user,
        action='view',
        model_name='WelcomePage',
        description='Viewed welcome page',
        ip_address=request.META.get('REMOTE_ADDR')
    )
    return render(request, 'core/welcome.html')


@login_required
def documents_view(request):
    """Browse and upload documents. Available to any authenticated user."""
    if request.method == 'POST':
        form = DocumentForm(request.POST, request.FILES)
        if form.is_valid():
            document = form.save(commit=False)
            document.created_by = request.user
            document.size = form.cleaned_data['file'].size
            form.save()
            messages.success(
                request,
                f'Document {document.document_number} uploaded successfully.'
            )
            return redirect('core:documents')
        messages.error(request, 'Could not upload the document. Please check the file and try again.')

    form = DocumentForm()

    documents = Document.objects.select_related('created_by').prefetch_related('visible_to_users').all()

    visibility_q = Q(created_by=request.user) | Q(visibility='all')
    user_role = request.user.normalized_role
    if user_role:
        visibility_q |= Q(visibility='roles', visibility_roles__role=user_role)
    visibility_q |= Q(visibility='users', visible_to_users=request.user)
    documents = documents.filter(visibility_q)

    doc_type = request.GET.get('document_type', '')
    if doc_type:
        documents = documents.filter(document_type=doc_type)

    search = request.GET.get('q', '').strip()
    if search:
        documents = documents.filter(
            Q(document_number__icontains=search)
            | Q(related_model__icontains=search)
            | Q(related_id__icontains=search)
        )

    paginator = Paginator(documents, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'core/documents.html', {
        'documents': page_obj,
        'form': form,
        'document_type': doc_type,
        'search': search,
        'total_size': documents.aggregate(total=Sum('size'))['total'] or 0,
        'doc_type_choices': Document.DOCUMENT_TYPES,
        'role_choices': User.ROLE_CHOICES,
    })


@login_required
@require_http_methods(['POST'])
def document_delete_view(request, pk):
    """Delete a document. Owners and admins only."""
    document = get_object_or_404(Document, id=pk)
    can_delete = (
        request.user.is_superuser
        or getattr(request.user, 'is_administrator', False)
        or document.created_by_id == request.user.id
    )
    if not can_delete:
        messages.error(request, 'You can only delete documents that you uploaded.')
        return redirect('core:documents')

    number = document.document_number
    if document.file:
        document.file.delete(save=False)
    document.delete()
    messages.success(request, f'Document {number} deleted.')
    return redirect('core:documents')


@login_required
def document_download_view(request, pk):
    """Download a stored document, respecting its visibility rules."""
    document = get_object_or_404(Document, id=pk)
    if not document.can_view(request.user):
        messages.error(request, 'You do not have permission to view this document.')
        return render(request, '403.html', status=403)
    if not document.file:
        messages.error(request, 'This document has no file attached.')
        return redirect('core:documents')

    try:
        response = FileResponse(
            document.file.open('rb'),
            as_attachment=True,
            filename=os.path.basename(document.file.name),
        )
        return response
    except (FileNotFoundError, OSError):
        messages.error(request, 'The file for this document is missing on disk.')
        return redirect('core:documents')

# ============================= Company management =============================

@login_required
@role_required(['admin'])
def company_list_view(request):
    """Permission-gated list of all company accounts."""
    companies = Company.objects.all().order_by('name')
    context = {
        'companies': companies,
        'page_title': 'Companies',
    }
    return render(request, 'core/company_list.html', context)


@login_required
@role_required(['admin'])
def company_create_view(request):
    if request.method == 'POST':
        form = CompanyManageForm(request.POST)
        if form.is_valid():
            company = form.save()
            CompanyMembership.objects.get_or_create(user=request.user, company=company)
            messages.success(request, f'Company "{company.name}" created.')
            return redirect('core:company_list')
    else:
        form = CompanyManageForm()

    context = {
        'form': form,
        'page_title': 'Add Company',
        'company': None,
    }
    return render(request, 'core/company_form.html', context)


@login_required
@role_required(['admin'])
def company_edit_view(request, pk):
    company = get_object_or_404(Company, pk=pk)

    if request.method == 'POST':
        form = CompanyManageForm(request.POST, instance=company)
        if form.is_valid():
            form.save()
            messages.success(request, f'Company "{company.name}" updated.')
            return redirect('core:company_list')
    else:
        form = CompanyManageForm(instance=company)

    context = {
        'form': form,
        'page_title': f'Edit {company.name}',
        'company': company,
    }
    return render(request, 'core/company_form.html', context)


@login_required
@require_http_methods(['POST'])
def switch_company_view(request, company_id):
    """Switch the active company stored in the session."""
    from django.utils.http import url_has_allowed_host_and_scheme

    user = request.user
    allowed = Company.objects.filter(pk=company_id, is_active=True)
    if not (user.is_superuser or normalize_role(user.role) == 'admin'):
        allowed = allowed.filter(memberships__user=user)

    company = allowed.first()
    if company is None:
        messages.error(request, 'You cannot switch to that company.')
        return redirect('core:dashboard')

    request.session['active_company_id'] = str(company.pk)
    request.company = company
    set_active_company_id(company.pk)
    messages.success(request, f'Switched to {company.name}.')

    next_url = request.POST.get('next') or '/'
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = '/'
    return redirect(next_url)


@login_required
def no_company_view(request):
    """Shown to users whose account is not linked to any active company."""
    if request.user.is_superuser or normalize_role(request.user.role) == 'admin':
        return redirect('core:company_list')
    return render(request, 'core/no_company.html')



def health_check(request):
    """Lightweight liveness endpoint for uptime checks; never touches the DB."""
    return HttpResponse('ok', content_type='text/plain')


# Error pages
def bad_request(request, exception=None):
    """400 Bad Request error handler"""
    return render(request, '400.html', status=400)


def permission_denied(request, exception=None):
    """403 Forbidden error handler"""
    return render(request, '403.html', status=403)


def page_not_found(request, exception=None):
    """404 Page Not Found error handler"""
    return render(request, '404.html', status=404)


def server_error(request):
    """500 Internal Server Error handler"""
    return render(request, '500.html', status=500)