from datetime import date
from io import BytesIO
from uuid import UUID
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q, Sum, Count, Prefetch
from django.core.paginator import Paginator
from django.core.files.storage import default_storage
from django.template.loader import get_template
from django.forms import inlineformset_factory
from django.utils import timezone
from decimal import Decimal, InvalidOperation
from xhtml2pdf import pisa
from .models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier
from .forms import PurchaseOrderForm, PurchaseOrderItemForm, PurchaseRequestForm, SupplierForm
from inventory.models import Product, StockMovement, StockAlert, ProductBatch
from core.models import ActivityLog, Company
from django.contrib.messages.views import SuccessMessageMixin
from django.views import View
from django.views.generic import ListView, CreateView, DetailView
from django.urls import reverse_lazy
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

# Formset for purchase order items
PurchaseOrderItemFormSet = inlineformset_factory(
    PurchaseOrder,
    PurchaseOrderItem,
    form=PurchaseOrderItemForm,
    fields=['product', 'quantity', 'unit_price', 'markup_percent', 'selling_price', 'batch_number', 'expiry_date'],
    extra=1,
    can_delete=True
)


@login_required
def purchase_order_list_view(request):
    """List all purchase orders"""
    orders = PurchaseOrder.objects.select_related(
        'created_by', 'supplier'
    ).all().order_by('-created_at')

    status_counts = PurchaseOrder.objects.values('status').annotate(
        count=Count('id'),
        total=Sum('total_amount')
    )
    status_data = {s['status']: s for s in status_counts}
    draft_count = status_data.get('draft', {}).get('count', 0)
    completed_count = status_data.get('completed', {}).get('count', 0)
    total_spent = status_data.get('completed', {}).get('total', 0) or Decimal('0')

    status = request.GET.get('status')
    if status:
        orders = orders.filter(status=status)

    search = request.GET.get('search')
    if search:
        orders = orders.filter(
            Q(po_number__icontains=search) |
            Q(items__product__name__icontains=search)
        ).distinct()

    paginator = Paginator(orders, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'purchases/purchase_order_list.html', {
        'orders': page_obj,
        'status_choices': PurchaseOrder.STATUS_CHOICES,
        'draft_count': draft_count,
        'completed_count': completed_count,
        'total_spent': total_spent,
    })


@login_required
def purchase_order_create_view(request):
    """Create a purchase order and add stock to inventory"""
    if request.method == 'POST':
        form = PurchaseOrderForm(request.POST)
        formset = PurchaseOrderItemFormSet(request.POST, prefix='items')

        if form.is_valid() and formset.is_valid():
            purchase_order = form.save(commit=False)
            purchase_order.created_by = request.user
            purchase_order.status = 'completed'
            purchase_order.save()

            # Save items
            items_saved = False
            for item_form in formset:
                if item_form.cleaned_data and not item_form.cleaned_data.get('DELETE', False):
                    item = item_form.save(commit=False)
                    item.purchase_order = purchase_order

                    if not item.unit_price:
                        item.unit_price = item.product.purchase_price

                    item.save()
                    items_saved = True

            if not items_saved:
                purchase_order.delete()
                messages.error(request, 'Please add at least one product to the purchase order.')
                return redirect('purchases:purchase_order_create')

            purchase_order.calculate_totals()

            # Update inventory stock (FEFO batch-based)
            for item in purchase_order.items.select_related('product').all():
                product = item.product
                previous_stock = product.current_stock

                product.purchase_price = item.unit_price
                product.selling_price = item.selling_price or product.selling_price
                product.current_stock += item.quantity
                product.save(update_fields=['purchase_price', 'selling_price', 'current_stock'])

                # Create/update a ProductBatch for this purchase line item
                batch_number = (item.batch_number or '').strip() or f"B{item.id.hex[:8].upper()}"
                expiry_date = item.expiry_date

                batch, batch_created = ProductBatch.objects.get_or_create(
                    product=product,
                    batch_number=batch_number,
                    expiry_date=expiry_date,
                    is_active=True,
                    defaults={
                        'quantity': 0,
                        'purchase_price': item.unit_price,
                        'selling_price': item.selling_price or product.selling_price,
                        'pack_size': product.pack_size or '',
                        'purchase_order_item': item,
                    }
                )
                batch.quantity += item.quantity
                batch.purchase_price = item.unit_price
                batch.selling_price = item.selling_price or product.selling_price
                batch.purchase_order_item = item
                batch.save()

                StockMovement.objects.create(
                    product=product,
                    batch=batch,
                    movement_type='purchase',
                    quantity=item.quantity,
                    previous_quantity=previous_stock,
                    new_quantity=product.current_stock,
                    unit_price=item.unit_price,
                    total_amount=item.quantity * item.unit_price,
                    reference_type='PurchaseOrder',
                    reference_id=str(purchase_order.id),
                    created_by=request.user,
                    notes=f'PO {purchase_order.po_number} | Invoice {purchase_order.invoice_number or "N/A"} | Batch {batch.batch_number or "N/A"} | Expiry {batch.expiry_date or "N/A"}'
                )

                if product.current_stock > product.reorder_level:
                    StockAlert.objects.filter(
                        product=product,
                        alert_type='low_stock',
                        status='active'
                    ).update(status='resolved', resolved_at=timezone.now(), resolved_by=request.user)

            ActivityLog.objects.create(
                user=request.user,
                action='create',
                model_name='PurchaseOrder',
                object_id=str(purchase_order.id),
                object_repr=purchase_order.po_number,
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, f'Purchase order {purchase_order.po_number} completed! Stock has been updated.')
            return redirect('purchases:purchase_order_detail', pk=purchase_order.id)
        else:
            if 'invoice_number' in form.errors:
                messages.error(request, 'You have repeated invoice number')
            else:
                messages.error(request, 'Please correct the errors below.')
    else:
        form = PurchaseOrderForm(initial={'supplier': request.GET.get('supplier')})
        formset = PurchaseOrderItemFormSet(prefix='items')

    return render(request, 'purchases/purchase_order_form.html', {
        'form': form,
        'formset': formset,
        'title': 'Create Purchase Order',
    })


@login_required
def purchase_order_detail_view(request, pk):
    """View purchase order details"""
    purchase_order = get_object_or_404(PurchaseOrder, id=pk)
    items = purchase_order.items.select_related('product').all()

    return render(request, 'purchases/purchase_order_detail.html', {
        'order': purchase_order,
        'items': items,
    })


@login_required
def purchase_order_cancel_view(request, pk):
    """Cancel a purchase order"""
    purchase_order = get_object_or_404(PurchaseOrder, id=pk)

    if purchase_order.status == 'completed':
        messages.error(request, 'Cannot cancel a completed purchase order.')
        return redirect('purchases:purchase_order_detail', pk=purchase_order.id)

    if request.method == 'POST':
        purchase_order.status = 'cancelled'
        purchase_order.save()

        messages.success(request, f'Purchase order {purchase_order.po_number} cancelled.')
        return redirect('purchases:purchase_order_list')

    return render(request, 'purchases/purchase_order_confirm_cancel.html', {'order': purchase_order})


@login_required
def purchase_order_pdf_view(request, pk):
    """Export purchase order as PDF"""
    purchase_order = get_object_or_404(PurchaseOrder, id=pk)
    items = purchase_order.items.select_related('product').all()
    company = getattr(request, 'company', None) or Company.objects.first()

    context = {
        'order': purchase_order,
        'items': items,
        'company': company,
    }

    template = get_template('purchases/purchase_order_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"{purchase_order.po_number}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response


# --- Purchase Request Views ---
class PurchaseRequestCreateView(View):
    template_name = 'purchases/purchase_request_form.html'
    success_url = reverse_lazy('purchases:purchase_request_list')

    def get(self, request):
        form = PurchaseRequestForm()
        products = Product.objects.filter(is_active=True).order_by('name')
        suppliers = Supplier.objects.all().order_by('name')
        return render(request, self.template_name, {
            'form': form,
            'products': products,
            'suppliers': suppliers,
        })

    def post(self, request):
        supplier_id = request.POST.get('supplier')
        product_ids = request.POST.getlist('product[]')
        quantities = request.POST.getlist('quantity[]')
        unit_prices = request.POST.getlist('unit_price[]')

        if not product_ids:
            messages.error(request, 'Please add at least one product to the request.')
            return redirect('purchases:purchase_request_create')

        supplier = None
        if supplier_id:
            supplier = get_object_or_404(Supplier, id=supplier_id)

        created_count = 0
        for i, product_id in enumerate(product_ids):
            if not product_id:
                continue
            product = get_object_or_404(Product, id=product_id)
            quantity = int(quantities[i]) if i < len(quantities) and quantities[i] else 1
            try:
                unit_price = Decimal(unit_prices[i]) if i < len(unit_prices) and unit_prices[i] else None
            except (IndexError, InvalidOperation):
                unit_price = None

            PurchaseRequest.objects.create(
                product=product,
                supplier=supplier,
                quantity=quantity,
                estimated_buying_price=unit_price * quantity if unit_price else product.purchase_price * quantity,
                created_by=request.user,
            )
            created_count += 1

        if created_count:
            messages.success(request, f'{created_count} purchase request(s) created successfully!')
        else:
            messages.error(request, 'No valid items were submitted.')

        return redirect(self.success_url)

# ----- PurchaseRequestListView
class PurchaseRequestListView(ListView):
    model = PurchaseRequest
    template_name = 'purchases/purchase_request_list.html'
    context_object_name = 'purchase_requests'  # Changed from 'requests' to match the template
    ordering = ['-created_at']

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Calculate statistics for the top cards
        context['total_requests'] = PurchaseRequest.objects.count()
        context['pending_requests'] = PurchaseRequest.objects.filter(status='PENDING').count()
        context['approved_requests'] = PurchaseRequest.objects.filter(status='APPROVED').count()
        context['rejected_requests'] = PurchaseRequest.objects.filter(status='REJECTED').count()
        context['user_role'] = getattr(self.request.user, 'role', '')
        context['can_approve'] = context['user_role'] in ('admin', 'manager', 'auditor')
        return context


@login_required
def purchase_request_edit_view(request, pk):
    """Edit a pending purchase request"""
    purchase_request = get_object_or_404(PurchaseRequest, id=pk)

    if purchase_request.status != PurchaseRequest.Status.PENDING:
        messages.error(request, 'Only pending requests can be edited.')
        return redirect('purchases:purchase_request_list')

    products = Product.objects.filter(is_active=True).order_by('name')
    suppliers = Supplier.objects.all().order_by('name')

    if request.method == 'POST':
        product_id = request.POST.get('product')
        supplier_id = request.POST.get('supplier')
        quantity = request.POST.get('quantity')
        unit_price = request.POST.get('unit_price')

        if not product_id:
            messages.error(request, 'Please select a product.')
            return redirect('purchases:purchase_request_edit', pk=pk)

        product = get_object_or_404(Product, id=product_id)
        supplier = None
        if supplier_id:
            supplier = get_object_or_404(Supplier, id=supplier_id)

        purchase_request.product = product
        purchase_request.supplier = supplier
        purchase_request.quantity = int(quantity) if quantity else 1
        try:
            purchase_request.estimated_buying_price = Decimal(unit_price) if unit_price else None
        except InvalidOperation:
            purchase_request.estimated_buying_price = None
        purchase_request.save()

        messages.success(request, f'Purchase request PR #{purchase_request.id} updated successfully.')
        return redirect('purchases:purchase_request_list')

    return render(request, 'purchases/purchase_request_edit.html', {
        'request_obj': purchase_request,
        'products': products,
        'suppliers': suppliers,
    })


@login_required
def purchase_request_approve_view(request, pk):
    """Approve or reject a purchase request"""
    purchase_request = get_object_or_404(PurchaseRequest, id=pk)
    user_role = getattr(request.user, 'role', '')
    if user_role not in ('admin', 'manager', 'auditor'):
        messages.error(request, 'You do not have permission to approve purchase requests.')
        return redirect('purchases:purchase_request_list')

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'approve':
            purchase_request.status = PurchaseRequest.Status.APPROVED
            purchase_request.approved_by = request.user
            purchase_request.save(update_fields=['status', 'approved_by'])
            messages.success(request, f'Purchase request PR #{purchase_request.id} approved.')
        elif action == 'reject':
            purchase_request.status = PurchaseRequest.Status.REJECTED
            purchase_request.save(update_fields=['status'])
            messages.success(request, f'Purchase request PR #{purchase_request.id} rejected.')

    return redirect('purchases:purchase_request_list')


@login_required
def purchase_request_print_view(request, pk):
    """Print approved purchase request as PDF"""
    purchase_request = get_object_or_404(PurchaseRequest, id=pk)
    company = getattr(request, 'company', None) or Company.objects.first()

    template = get_template('purchases/purchase_request_pdf.html')
    html = template.render({'request_obj': purchase_request, 'company': company})

    response = HttpResponse(content_type='application/pdf')
    filename = f"PR-{purchase_request.id:04d}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response


# --- Supplier Views ---
class SupplierCreateView(SuccessMessageMixin, CreateView):
    model = Supplier
    form_class = SupplierForm
    template_name = 'purchases/supplier_form.html'
    success_url = reverse_lazy('purchases:supplier_list')
    success_message = "Supplier added successfully!"


def _supplier_spend_report(request, orders, include_supplier=True):
    """Apply report filters while keeping spend at the purchase-order level."""
    company = getattr(request, 'company', None)
    orders = orders.filter(company=company) if company else orders.none()
    filter_values = {
        key: request.GET.get(key, '').strip()
        for key in ('from_date', 'to_date', 'supplier', 'product', 'min_spend', 'max_spend')
    }
    errors = []
    valid_dates = {}

    for key, lookup in (('from_date', 'gte'), ('to_date', 'lte')):
        value = filter_values[key]
        if value:
            try:
                valid_dates[key] = date.fromisoformat(value)
            except ValueError:
                errors.append(f"Enter a valid {key.replace('_', ' ')}.")
            else:
                orders = orders.filter(**{f'order_date__date__{lookup}': value})

    if (
        valid_dates.get('from_date') is not None
        and valid_dates.get('to_date') is not None
        and valid_dates['from_date'] > valid_dates['to_date']
    ):
        errors.append("Start date cannot be after end date.")
        orders = orders.order_by()

    if include_supplier and filter_values['supplier']:
        try:
            supplier_id = int(filter_values['supplier'])
        except ValueError:
            errors.append("Choose a valid supplier.")
        else:
            orders = orders.filter(supplier_id=supplier_id, supplier__company=company)

    if filter_values['product']:
        try:
            product_id = UUID(filter_values['product'])
        except ValueError:
            errors.append("Choose a valid item.")
        else:
            orders = orders.filter(
                items__company=company,
                items__purchase_order__company=company,
                items__product__company=company,
                items__product_id=product_id,
            ).distinct()

    spend_values = {}
    for key, lookup in (('min_spend', 'gte'), ('max_spend', 'lte')):
        value = filter_values[key]
        if value:
            try:
                amount = Decimal(value)
                if not amount.is_finite() or amount < 0:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                errors.append(f"Enter a valid non-negative {key.replace('_', ' ')} amount.")
            else:
                spend_values[key] = amount

    if (
        spend_values.get('min_spend') is not None
        and spend_values.get('max_spend') is not None
        and spend_values['min_spend'] > spend_values['max_spend']
    ):
        errors.append("Minimum spend cannot be greater than maximum spend.")
        spend_values = {}

    for key, lookup in (('min_spend', 'gte'), ('max_spend', 'lte')):
        if key in spend_values:
            orders = orders.filter(**{f'total_amount__{lookup}': spend_values[key]})

    product_choices = Product.objects.filter(
        company=company,
        purchase_items__company=company,
        purchase_items__purchase_order__company=company,
        purchase_items__purchase_order__status='completed',
    ).distinct().order_by('name') if company else Product.objects.none()
    if not include_supplier:
        supplier_id = getattr(request, 'supplier_id_for_report', None)
        if supplier_id:
            product_choices = product_choices.filter(
                purchase_items__purchase_order__supplier_id=supplier_id
            )

    query_params = request.GET.copy()
    query_params.pop('page', None)
    query_params.pop('supplier_page', None)
    return {
        'orders': orders,
        'filter_values': filter_values,
        'filter_errors': errors,
        'supplier_choices': (
            Supplier.objects.filter(company=company).order_by('name')
            if include_supplier and company else None
        ),
        'products': product_choices,
        'query_string': query_params.urlencode(),
        'company': company,
    }


def _spend_report_summary(orders, company):
    # Aggregate through the order IDs so an item join never multiplies order totals.
    scoped_orders = PurchaseOrder.objects.filter(company=company, pk__in=orders.values('pk')) if company else PurchaseOrder.objects.none()
    return scoped_orders.aggregate(
        order_count=Count('pk'),
        total_spend=Sum('total_amount'),
    )


def _prefetch_spend_order_relations(orders, company):
    if not company:
        return orders.none()
    return orders.prefetch_related(
        Prefetch(
            'items',
            queryset=PurchaseOrderItem.objects.filter(
                company=company,
                purchase_order__company=company,
                product__company=company,
            ).select_related('product'),
        ),
        Prefetch(
            'supplier',
            queryset=Supplier.objects.filter(company=company),
            to_attr='report_supplier',
        ),
    )


def _order_page_numbers(page):
    return [
        {
            'number': number,
            'is_ellipsis': number == page.paginator.ELLIPSIS,
            'is_current': number == page.number,
        }
        for number in page.paginator.get_elided_page_range(page.number)
    ]


def _supplier_spend_export(request, orders, filename, supplier=None):
    report = _supplier_spend_report(request, orders, include_supplier=supplier is None)
    if report['filter_errors']:
        return HttpResponse('; '.join(report['filter_errors']), status=400)
    company = report['company']
    report_orders = _prefetch_spend_order_relations(report['orders'], company)
    report['orders'] = report_orders
    report['summary'] = _spend_report_summary(report_orders, company)
    report['supplier'] = supplier
    report['generated_at'] = timezone.localtime()

    export_format = request.GET.get('format', 'excel').lower()
    if export_format == 'pdf':
        html = get_template('purchases/supplier_spend_pdf.html').render(report, request)
        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}.pdf"'
        if pisa.CreatePDF(html, dest=response).err:
            return HttpResponse('Error generating PDF', status=500)
        return response

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Purchase spend'
    sheet.append(['Purchase order spend'])
    sheet.append(['Supplier', supplier.name if supplier else 'All suppliers'])
    sheet.append(['Completed orders', report['summary']['order_count'] or 0])
    sheet.append(['Total spend (TZS)', report['summary']['total_spend'] or Decimal('0')])
    sheet.append([])
    sheet.append(['Order number', 'Date', 'Supplier', 'Items', 'Order total (TZS)'])
    for cell in sheet[6]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='0E2F54')
    for order in report_orders:
        item_names = ', '.join(item.product.name for item in order.items.all())
        sheet.append([
            order.po_number,
            order.order_date.strftime('%Y-%m-%d'),
            order.report_supplier.name if order.report_supplier else order.supplier_name or '—',
            item_names,
            order.total_amount,
        ])
    sheet.freeze_panes = 'A7'
    sheet.auto_filter.ref = f'A6:E{sheet.max_row}'
    for column, width in {'A': 20, 'B': 14, 'C': 30, 'D': 55, 'E': 22}.items():
        sheet.column_dimensions[column].width = width
    sheet['B4'].number_format = '#,##0.00'
    for row in sheet.iter_rows(min_row=7, min_col=5, max_col=5):
        row[0].number_format = '#,##0.00'

    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}.xlsx"'
    return response


@login_required
def supplier_list(request):
    """List all suppliers"""
    company = getattr(request, 'company', None)
    suppliers = Supplier.objects.filter(company=company).annotate(
        completed_order_count=Count(
            'purchase_orders',
            filter=Q(purchase_orders__company=company, purchase_orders__status='completed'),
            distinct=True,
        ),
        completed_spend=Sum(
            'purchase_orders__total_amount',
            filter=Q(purchase_orders__company=company, purchase_orders__status='completed'),
        ),
    ).order_by('name') if company else Supplier.objects.none()

    search = request.GET.get('search')
    if search:
        suppliers = suppliers.filter(
            Q(name__icontains=search) |
            Q(contact_person__icontains=search) |
            Q(email__icontains=search) |
            Q(phone__icontains=search)
        )

    paginator = Paginator(suppliers, 20)
    supplier_page = paginator.get_page(request.GET.get('supplier_page'))
    report = _supplier_spend_report(
        request,
        PurchaseOrder.objects.filter(company=company, status='completed').order_by('-order_date', '-created_at')
        if company else PurchaseOrder.objects.none(),
    )
    report['summary'] = _spend_report_summary(report['orders'], company)
    report['orders'] = Paginator(
        _prefetch_spend_order_relations(report['orders'], company),
        10,
    ).get_page(request.GET.get('page'))
    report['order_page_numbers'] = _order_page_numbers(report['orders'])

    return render(request, 'purchases/supplier_list.html', {
        'suppliers': supplier_page,
        **report,
    })


@login_required
def supplier_spend_export(request, format, pk=None):
    if format not in ('pdf', 'excel'):
        return HttpResponse('Unsupported export format', status=400)
    company = getattr(request, 'company', None)
    suppliers = Supplier.objects.filter(company=company) if company else Supplier.objects.none()
    supplier = get_object_or_404(suppliers, pk=pk) if pk is not None else None
    orders = (
        PurchaseOrder.objects.filter(company=company, status='completed').order_by('-order_date', '-created_at')
        if company else PurchaseOrder.objects.none()
    )
    if supplier:
        orders = orders.filter(supplier=supplier)
    request.GET = request.GET.copy()
    request.GET['format'] = format
    return _supplier_spend_export(
        request,
        orders,
        f"supplier-{supplier.pk}-purchase-spend" if supplier else 'supplier-purchase-spend',
        supplier,
    )


class SupplierDetailView(DetailView):
    model = Supplier
    template_name = 'purchases/supplier_detail.html'
    context_object_name = 'supplier'

    def get_queryset(self):
        queryset = super().get_queryset()
        company = getattr(self.request, 'company', None)
        return queryset.filter(company=company) if company else queryset.none()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        self.request.supplier_id_for_report = self.object.pk
        report = _supplier_spend_report(
            self.request,
            self.object.purchase_orders.filter(
                company=self.request.company,
                status='completed',
            ).order_by('-order_date', '-created_at'),
            include_supplier=False,
        )
        report['summary'] = _spend_report_summary(report['orders'], report['company'])
        report['orders'] = Paginator(
            _prefetch_spend_order_relations(report['orders'], report['company']),
            10,
        ).get_page(self.request.GET.get('page'))
        report['order_page_numbers'] = _order_page_numbers(report['orders'])
        context.update(report)
        return context