import csv
import os
import openpyxl
from decimal import Decimal, InvalidOperation
from datetime import timedelta, date, datetime
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from xhtml2pdf import pisa
from django.conf import settings

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q, F, Sum, Count
from django.core.paginator import Paginator
from django.http import JsonResponse, HttpResponse
from django.utils import timezone
from django.template.loader import get_template
import uuid
from accounts.decorators import role_required, admin_required, permission_required
from sales.models import SaleItem, Sale, SaleReturnItem
from purchases.models import PurchaseOrderItem
from .models import (
    Category, Product, StockMovement, StockAlert, InventoryAdjustment
)
from .forms import (
    CategoryForm, ProductForm, StockAdjustmentForm, ProductSearchForm
)
from .services import generate_stock_alerts
from core.models import ActivityLog, Company, PaymentMethod


# ==============================================================================
# PRODUCT VIEWS
# ==============================================================================

@login_required
def product_list_view(request):
    """List all products"""
    products = Product.objects.select_related('category').filter(is_active=True)

    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) |
            Q(generic_name__icontains=search)
        )

    product_type = request.GET.get('product_type')
    if product_type:
        products = products.filter(product_type=product_type)

    low_stock = request.GET.get('low_stock')
    if low_stock:
        products = products.filter(current_stock__lte=F('reorder_level'), current_stock__gt=0)

    out_of_stock = request.GET.get('out_of_stock')
    if out_of_stock:
        products = products.filter(current_stock=0)

    paginator = Paginator(products, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    # Calculate dates for expiry warnings
    from datetime import date, timedelta
    today = date.today()
    expiry_warning_date = today + timedelta(days=30)  # Warning for products expiring in 30 days

    context = {
        'products': page_obj,
        'search': search,
        'product_type': product_type,
        'product_types': Product.PRODUCT_TYPES,
        'low_stock_filter': low_stock,
        'out_of_stock_filter': out_of_stock,
        'today': today,
        'expiry_warning_date': expiry_warning_date,
    }
    return render(request, 'inventory/product_list.html', context)


@login_required
def product_merge_view(request):
    """Merge duplicate products that share the same brand name AND pack size into one.

    Products with the same name but a different pack size are left untouched.
    """
    if request.method != 'POST':
        return redirect('inventory:product_list')

    groups = {}
    for product in Product.objects.filter(is_active=True).order_by('created_at'):
        name_key = (product.name or '').strip().lower()
        pack_key = (product.pack_size or '').strip().lower()
        groups.setdefault((name_key, pack_key), []).append(product)

    name_pack_counts = {}
    for (name_key, pack_key), products in groups.items():
        name_pack_counts.setdefault(name_key, set()).add(pack_key)

    merged = 0
    merged_products = 0
    merged_names = []
    skipped_different_pack = 0

    for (name_key, pack_key), products in groups.items():
        if len(products) < 2:
            continue

        if len(name_pack_counts[name_key]) > 1:
            skipped_different_pack += 1

        keep = max(products, key=lambda p: (p.current_stock, p.created_at))
        others = [p for p in products if p.id != keep.id]

        extra_stock = sum(p.current_stock for p in others)
        if extra_stock:
            keep.current_stock += extra_stock
            keep.save(update_fields=['current_stock'])

        for p in others:
            StockMovement.objects.filter(product=p).update(product=keep)
            StockAlert.objects.filter(product=p).update(product=keep)
            InventoryAdjustment.objects.filter(product=p).update(product=keep)
            PurchaseOrderItem.objects.filter(product=p).update(product=keep)
            SaleItem.objects.filter(product=p).update(product=keep)
            SaleReturnItem.objects.filter(product=p).update(product=keep)

            ActivityLog.objects.create(
                user=request.user,
                action='merge',
                model_name='Product',
                object_id=str(p.id),
                object_repr=f"{p.name} merged into {keep.name}",
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            p.delete()

        merged += 1
        merged_products += 1 + len(others)
        merged_names.append(keep.name)

    if merged > 0:
        messages.success(
            request,
            f"Merged {merged} duplicate group(s): {merged_products} product(s) combined "
            f"into one per matching brand name and pack size.",
        )
        if skipped_different_pack:
            messages.warning(
                request,
                f"{skipped_different_pack} brand name(s) also have a different pack size "
                f"and were NOT merged.",
            )
        if merged_names:
            messages.info(request, "Merged into: " + ", ".join(merged_names))
    else:
        messages.info(request, 'No duplicate products found with the same brand name and pack size.')

    return redirect('inventory:product_list')


@login_required
def product_audit_view(request):
    """Audit view of all product information without stock quantities.

    Lists products with full details (excluding stock quantity levels),
    filterable by product name and retail price range.
    """
    products = Product.objects.select_related('category').filter(is_active=True)

    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) |
            Q(generic_name__icontains=search) |
            Q(sku__icontains=search)
        )

    min_price = request.GET.get('min_price')
    if min_price:
        try:
            products = products.filter(selling_price__gte=Decimal(min_price))
        except Exception:
            pass

    max_price = request.GET.get('max_price')
    if max_price:
        try:
            products = products.filter(selling_price__lte=Decimal(max_price))
        except Exception:
            pass

    paginator = Paginator(products, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    company = getattr(request, 'company', None) or Company.objects.first()

    pharmacy_info = {
        'name': company.name if company else 'Robby One Pharmacy',
        'p_o_box': getattr(company, 'p_o_box', '') if company else '',
        'address': (f"P.O.BOX {company.p_o_box} {company.location}" if company and company.p_o_box and company.location else
                    getattr(company, 'address', '') if company else ''),
        'phone': getattr(company, 'phone', '') if company else '',
        'email': getattr(company, 'email', '') if company else '',
        'tin': getattr(company, 'tax_id', '') if company else '',
        'location': getattr(company, 'location', '') if company else '',
    }

    bank_accounts = list(
        company.payment_methods.filter(is_active=True).values('bank_name', 'account_name', 'account_number')
        if company else []
    )

    context = {
        'products': page_obj,
        'all_products': products,
        'search': search,
        'min_price': min_price,
        'max_price': max_price,
        'today': timezone.now().date(),
        'company': company,
        'pharmacy_info': pharmacy_info,
        'bank_accounts': bank_accounts,
        'report_date': timezone.now().strftime('%d/%m/%Y %H:%M'),
        'generated_by': request.user.get_full_name() or request.user.username,
        'total_retail_value': products.aggregate(total=Sum('selling_price'))['total'] or 0,
    }
    return render(request, 'inventory/product_audit.html', context)


@login_required
def product_audit_print_view(request):
    """Print product audit in invoice format (browser print)."""
    products = Product.objects.select_related('category').filter(is_active=True).order_by('name')

    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) |
            Q(generic_name__icontains=search) |
            Q(sku__icontains=search)
        )

    min_price = request.GET.get('min_price')
    if min_price:
        try:
            products = products.filter(selling_price__gte=Decimal(min_price))
        except Exception:
            pass

    max_price = request.GET.get('max_price')
    if max_price:
        try:
            products = products.filter(selling_price__lte=Decimal(max_price))
        except Exception:
            pass

    company = getattr(request, 'company', None) or Company.objects.first()

    pharmacy_info = {
        'name': company.name if company else 'Robby One Pharmacy',
        'p_o_box': getattr(company, 'p_o_box', '') if company else '',
        'address': (f"P.O.BOX {company.p_o_box} {company.location}" if company and company.p_o_box and company.location else
                    getattr(company, 'address', '') if company else ''),
        'phone': getattr(company, 'phone', '') if company else '',
        'email': getattr(company, 'email', '') if company else '',
        'tin': getattr(company, 'tax_id', '') if company else '',
        'location': getattr(company, 'location', '') if company else '',
    }

    bank_accounts = list(
        company.payment_methods.filter(is_active=True).values('bank_name', 'account_name', 'account_number')
        if company else []
    )

    context = {
        'products': products,
        'company': company,
        'pharmacy_info': pharmacy_info,
        'bank_accounts': bank_accounts,
        'report_date': timezone.now().strftime('%d/%m/%Y %H:%M'),
        'generated_by': request.user.get_full_name() or request.user.username,
        'search': search,
        'min_price': min_price,
        'max_price': max_price,
        'total_retail_value': products.aggregate(total=Sum('selling_price'))['total'] or 0,
    }
    return render(request, 'inventory/product_audit_print.html', context)


# ==============================================================================
# PRODUCT IMPORT (EXCEL)
# ==============================================================================

IMPORT_COLUMN_ALIASES = {
    'name': ['name', 'brand name', 'product name', 'product'],
    'generic_name': ['generic name', 'generic'],
    'ingredients': ['ingredients', 'active ingredient', 'active ingredient name', 'active ingredients'],
    'batch_number': ['batch number', 'batch no', 'batch'],
    'expiry_date': ['expiry date', 'exp date', 'expiration date', 'exp'],
    'pack_size': ['pack size', 'pack'],
    'purchase_price': ['purchase price', 'buying price', 'cost price'],
    'markup_percentage': ['markup', 'markup %', 'markup (%)', 'retail markup'],
    'selling_price': ['selling price', 'retail price', 'price'],
    'wholesale_markup_percentage': ['wholesale markup', 'wholesale markup %', 'wholesale markup (%)'],
    'wholesale_price': ['wholesale price'],
    'category': ['category', 'category name'],
    'product_type': ['product type', 'type'],
    'manufacturing_date': ['manufacturing date', 'mfg date', 'manufactured date'],
    'discount_percent': ['discount', 'discount %'],
    'vat_percent': ['vat', 'vat %'],
    'unit': ['unit', 'unit of measure'],
    'reorder_level': ['reorder level', 'reorder'],
    'reorder_quantity': ['reorder quantity'],
    'maximum_stock': ['maximum stock', 'max stock'],
    'minimum_stock': ['minimum stock', 'min stock'],
    'prescription_required': ['prescription', 'prescription required'],
    'is_controlled': ['controlled', 'is controlled'],
    'description': ['description'],
    'dosage': ['dosage', 'dose'],
    'storage_conditions': ['storage conditions', 'storage'],
}

IMPORT_TEMPLATE_COLUMNS = [
    # Product Information
    ('Brand Name', True, 'Paracetamol 500mg'),
    ('Generic Name', False, 'Paracetamol'),
    ('Product Type', False, 'Medicines'),
    ('Active Ingredient Name', False, 'Paracetamol 500mg'),
    ('Batch Number', False, 'B2024-001'),
    ('Expiry Date', False, '12/31/2026'),
    ('Pack Size', False, '10 tablets'),
    # Pricing Information
    ('Buying Price', True, '1000'),
    ('Markup (%)', False, '50'),
    ('Retail Price', False, '1300'),
    ('Wholesale Markup (%)', False, '10'),
    ('Wholesale Price', False, '1150'),
]


def _normalize_header(text):
    return ' '.join(str(text).strip().lower().split())


def _get_cell(row, col_map, field):
    idx = col_map.get(field)
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _str_or_default(value, default):
    if value is None or str(value).strip() == '':
        return default
    return str(value).strip()


def _str_or_none(value):
    result = _str_or_default(value, '')
    return result or None


def _parse_decimal(value):
    if value is None or str(value).strip() == '':
        return None
    try:
        return Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError):
        return None


def _parse_int(value):
    dec = _parse_decimal(value)
    if dec is None:
        return None
    try:
        return int(dec)
    except Exception:
        return None


def _parse_date(value):
    if value is None or str(value).strip() == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_bool(value):
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('yes', 'y', 'true', '1', 't')


def _parse_product_type(value):
    text = _normalize_header(value) if value is not None else ''
    mapping = {
        'medicine': 'medicines', 'medicines': 'medicines', 'medication': 'medicines',
        'drug': 'medicines', 'drugs': 'medicines',
        'supplement': 'supplements', 'supplements': 'supplements',
        'medical supply': 'medical_supplies', 'medical supplies': 'medical_supplies',
        'medical_supplies': 'medical_supplies',
        'equipment': 'medical_supplies', 'medical equipment': 'medical_supplies',
        'consumable': 'medical_supplies', 'consumables': 'medical_supplies',
        'cosmetic': 'medical_supplies', 'cosmetics': 'medical_supplies',
        'other': 'medical_supplies',
    }
    return mapping.get(text, 'medicines')


def _parse_prescription(value):
    text = _normalize_header(value) if value is not None else ''
    if 'controlled' in text:
        return 'controlled'
    if text in ('prescription', 'rx', 'required', 'prescription required'):
        return 'prescription'
    return 'none'


def _get_or_create_category(value):
    name = _str_or_default(value, '')
    if not name:
        return None
    category, _ = Category.objects.get_or_create(name=name)
    return category


def _import_products_from_excel(excel_file, request):
    """Parse an Excel file and create Product records. Returns result dict."""
    created = 0
    skipped_duplicates = 0
    duplicate_names = []
    errors = []

    try:
        workbook = openpyxl.load_workbook(excel_file, data_only=True)
    except Exception as e:
        return {'created': 0, 'skipped': 0, 'duplicate_names': [], 'errors': [('FILE', f'Could not read the Excel file. {e}')]}

    worksheet = workbook.active
    rows = list(worksheet.iter_rows(values_only=True))
    if not rows:
        return {'created': 0, 'skipped': 0, 'duplicate_names': [], 'errors': [('FILE', 'The Excel file is empty.')]}

    header_row = rows[0]
    col_map = {}
    for idx, cell in enumerate(header_row):
        if cell is None:
            continue
        key = _normalize_header(cell)
        for field, aliases in IMPORT_COLUMN_ALIASES.items():
            if key in aliases:
                col_map[field] = idx
                break

    if 'name' not in col_map:
        return {
            'created': 0,
            'skipped': 0,
            'duplicate_names': [],
            'errors': [('FILE', 'Could not find a "Brand Name" column. The first row must be the header row. Download the template to see the correct layout.')],
        }

    existing_keys = set(
        Product.objects.filter(is_active=True)
        .values_list('name', 'pack_size')
    )
    existing_keys_lower = {
        ((n or '').strip().lower(), (p or '').strip().lower())
        for n, p in existing_keys
    }
    seen_keys = set()

    for row_num, row in enumerate(rows[1:], start=2):
        if row is None or all(c is None or str(c).strip() == '' for c in row):
            continue

        name = _str_or_default(_get_cell(row, col_map, 'name'), '')
        if not name:
            errors.append((row_num, 'Brand Name is required.'))
            continue

        pack_size = _str_or_default(_get_cell(row, col_map, 'pack_size'), '')
        name_lower = name.strip().lower()
        pack_lower = pack_size.strip().lower()
        product_key = (name_lower, pack_lower)

        if product_key in existing_keys_lower or product_key in seen_keys:
            skipped_duplicates += 1
            duplicate_names.append(name)
            continue
        seen_keys.add(product_key)

        purchase_price = _parse_decimal(_get_cell(row, col_map, 'purchase_price'))
        if purchase_price is None or purchase_price <= 0:
            errors.append((row_num, 'Buying Price is required and must be greater than zero.'))
            continue

        markup = _parse_decimal(_get_cell(row, col_map, 'markup_percentage')) or Decimal('50')
        wholesale_markup = _parse_decimal(_get_cell(row, col_map, 'wholesale_markup_percentage')) or Decimal('10')

        selling_price = _parse_decimal(_get_cell(row, col_map, 'selling_price'))
        if selling_price is None:
            selling_price = (purchase_price * (Decimal('1') + markup / Decimal('100'))).quantize(Decimal('0.01'))

        wholesale_price = _parse_decimal(_get_cell(row, col_map, 'wholesale_price'))
        if wholesale_price is None:
            wholesale_price = (purchase_price * (Decimal('1') + wholesale_markup / Decimal('100'))).quantize(Decimal('0.01'))

        try:
            product = Product(
                name=name,
                generic_name=_str_or_default(_get_cell(row, col_map, 'generic_name'), ''),
                category=_get_or_create_category(_get_cell(row, col_map, 'category')),
                product_type=_parse_product_type(_get_cell(row, col_map, 'product_type')),
                batch_number=_str_or_none(_get_cell(row, col_map, 'batch_number')),
                manufacturing_date=_parse_date(_get_cell(row, col_map, 'manufacturing_date')),
                expiry_date=_parse_date(_get_cell(row, col_map, 'expiry_date')),
                pack_size=_str_or_default(_get_cell(row, col_map, 'pack_size'), ''),
                purchase_price=purchase_price,
                selling_price=selling_price,
                wholesale_price=wholesale_price,
                discount_percent=_parse_decimal(_get_cell(row, col_map, 'discount_percent')) or Decimal('0'),
                vat_percent=_parse_decimal(_get_cell(row, col_map, 'vat_percent')) or Decimal('18'),
                unit=_str_or_default(_get_cell(row, col_map, 'unit'), 'piece'),
                reorder_level=_parse_int(_get_cell(row, col_map, 'reorder_level')) or 10,
                reorder_quantity=_parse_int(_get_cell(row, col_map, 'reorder_quantity')) or 100,
                minimum_stock=_parse_int(_get_cell(row, col_map, 'minimum_stock')) or 5,
                maximum_stock=_parse_int(_get_cell(row, col_map, 'maximum_stock')) or 500,
                prescription_required=_parse_prescription(_get_cell(row, col_map, 'prescription_required')),
                is_controlled=_parse_bool(_get_cell(row, col_map, 'is_controlled')),
                description=_str_or_default(_get_cell(row, col_map, 'description'), ''),
                ingredients=_str_or_default(_get_cell(row, col_map, 'ingredients'), ''),
                dosage=_str_or_default(_get_cell(row, col_map, 'dosage'), ''),
                storage_conditions=_str_or_default(_get_cell(row, col_map, 'storage_conditions'), ''),
                current_stock=0,
                created_by=request.user,
            )
            product.save()

            ActivityLog.objects.create(
                user=request.user,
                action='import',
                model_name='Product',
                object_id=str(product.id),
                object_repr=product.name,
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            created += 1
        except Exception as e:
            errors.append((row_num, f'Error saving product: {e}'))

    return {'created': created, 'skipped': skipped_duplicates, 'duplicate_names': duplicate_names, 'errors': errors}


@login_required
def product_import_view(request):
    """Import products from an uploaded Excel file."""
    results = None
    if request.method == 'POST':
        excel_file = request.FILES.get('excel_file')
        if not excel_file:
            messages.error(request, 'Please select an Excel file to upload.')
        elif not excel_file.name.lower().endswith(('.xlsx', '.xlsm')):
            messages.error(request, 'Invalid file type. Please upload an .xlsx file.')
        else:
            results = _import_products_from_excel(excel_file, request)
            if results['created'] > 0:
                messages.success(request, f"{results['created']} product(s) imported successfully!")
            else:
                messages.warning(request, 'No products were imported. Please review the errors below.')
            if results['skipped'] > 0:
                messages.warning(request, f"{results['skipped']} brand name(s) with the same brand name and pack size were repeated and skipped because they already exist.")

    return render(request, 'inventory/product_import.html', {
        'results': results,
        'template_columns': IMPORT_TEMPLATE_COLUMNS,
    })


@login_required
def product_import_template_view(request):
    """Download an Excel template for product import."""
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Products"

    header_fill = PatternFill(start_color="0D5C3A", end_color="0D5C3A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    example_fill = PatternFill(start_color="F0F7F3", end_color="F0F7F3", fill_type="solid")
    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB'),
    )

    headers = [col[0] for col in IMPORT_TEMPLATE_COLUMNS]
    examples = [col[2] for col in IMPORT_TEMPLATE_COLUMNS]
    required = [col[1] for col in IMPORT_TEMPLATE_COLUMNS]

    worksheet.append(headers)
    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = thin_border
        if required[col_num - 1]:
            cell.comment = openpyxl.comments.Comment('REQUIRED COLUMN', 'Agentflow')

    worksheet.append(examples)
    for col_num in range(1, len(examples) + 1):
        cell = worksheet.cell(row=2, column=col_num)
        cell.fill = example_fill
        cell.border = thin_border

    for col in worksheet.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        worksheet.column_dimensions[col_letter].width = max(max_len + 3, 14)

    ws_instructions = workbook.create_sheet("Instructions")
    instructions = [
        ("HOW TO IMPORT PRODUCTS", ""),
        ("1. The first row must be the column headers (do not change or remove them).", ""),
        ("2. Each row below the header is one product.", ""),
        ("3. Required columns: Brand Name and Buying Price.", ""),
        ("4. Leave blank any columns you do not need - sensible defaults will be used.", ""),
        ("5. Expiry Date must be in MM/DD/YYYY format (e.g. 12/31/2026).", ""),
        ("6. Markup (%) defaults to 50 - the Retail Price is auto-calculated as Buying Price x markup.", ""),
        ("7. Wholesale Markup (%) defaults to 10 - the Wholesale Price is auto-calculated as Buying Price x markup.", ""),
        ("8. If you enter a Retail Price or Wholesale Price, that value is used instead of the auto-calculation.", ""),
        ("9. The example row can be deleted before uploading.", ""),
        ("10. Save as .xlsx and upload on the Import Products page.", ""),
    ]
    for row in instructions:
        ws_instructions.append(row)
    ws_instructions.column_dimensions['A'].width = 120
    ws_instructions['A1'].font = Font(bold=True, size=12, color="0D5C3A")

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"Product_Import_Template_{timezone.now().strftime('%Y%m%d')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    workbook.save(response)
    return response


@login_required
def product_create_view(request):
    """Create new product"""
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                product = form.save(commit=False)
                product.current_stock = 0
                product.created_by = request.user

                # Set default values if not provided
                if not product.unit:
                    product.unit = 'piece'
                if not product.reorder_level:
                    product.reorder_level = 10
                if not product.minimum_stock:
                    product.minimum_stock = 5
                if not product.maximum_stock:
                    product.maximum_stock = 500

                product.save()

                ActivityLog.objects.create(
                    user=request.user,
                    action='create',
                    model_name='Product',
                    object_id=str(product.id),
                    object_repr=product.name,
                    ip_address=request.META.get('REMOTE_ADDR')
                )

                messages.success(request, f'Product "{product.name}" created successfully!')
                return redirect('inventory:product_detail', pk=product.id)

            except Exception as e:
                messages.error(request, f'Error saving product: {str(e)}')
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f'{field}: {error}')
    else:
        form = ProductForm()

    context = {
        'form': form,
        'title': 'Add New Product',
    }
    return render(request, 'inventory/product_form.html', context)


@login_required
def product_detail_view(request, pk):
    """View product details"""
    product = get_object_or_404(Product, id=pk)

    # Get recent stock movements for this product
    movements = StockMovement.objects.filter(product=product).order_by('-created_at')[:10]

    context = {
        'product': product,
        'movements': movements,
    }
    return render(request, 'inventory/product_detail.html', context)


@login_required
def product_update_view(request, pk):
    """Update product"""
    product = get_object_or_404(Product, id=pk)

    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            try:
                updated_product = form.save(commit=False)
                updated_product.save()

                ActivityLog.objects.create(
                    user=request.user,
                    action='update',
                    model_name='Product',
                    object_id=str(product.id),
                    object_repr=product.name,
                    ip_address=request.META.get('REMOTE_ADDR')
                )

                messages.success(request, f'Product "{updated_product.name}" updated successfully!')
                return redirect('inventory:product_detail', pk=product.id)
            except Exception as e:
                messages.error(request, f'Error updating product: {str(e)}')
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f'{field}: {error}')
    else:
        form = ProductForm(instance=product)

    context = {
        'form': form,
        'product': product,
        'title': 'Edit Product',
    }
    return render(request, 'inventory/product_form.html', context)


@permission_required('can_delete_products')
def product_delete_view(request, pk):
    """Delete product"""
    product = get_object_or_404(Product, id=pk)

    if request.method == 'POST':
        product_name = product.name
        product.delete()

        ActivityLog.objects.create(
            user=request.user,
            action='delete',
            model_name='Product',
            object_id=str(pk),
            object_repr=product_name,
            ip_address=request.META.get('REMOTE_ADDR')
        )

        messages.success(request, f'Product "{product_name}" deleted successfully!')
        return redirect('inventory:product_list')

    return render(request, 'inventory/product_confirm_delete.html', {'product': product})


# ==============================================================================
# STOCK MANAGEMENT VIEWS
# ==============================================================================

@login_required
def stock_list_view(request):
    """Display current stock levels for all products"""
    products = Product.objects.select_related('category').filter(is_active=True)

    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) |
            Q(generic_name__icontains=search)
        )

    category_id = request.GET.get('category')
    if category_id:
        products = products.filter(category_id=category_id)

    low_stock = request.GET.get('low_stock')
    if low_stock:
        products = products.filter(current_stock__lte=F('reorder_level'))

    paginator = Paginator(products, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    categories = Category.objects.filter(is_active=True)

    context = {
        'products': page_obj,
        'search': search,
        'selected_category': category_id,
        'low_stock_filter': low_stock,
        'categories': categories,
    }

    return render(request, 'inventory/stock_list.html', context)

# ================================== stock_movements_fuctions ==================
@login_required
def stock_movement_view(request):
    """View stock movements with filtering by type, product (Name/SKU/UUID), and date range."""
    movements = (
        StockMovement.objects.select_related("product", "created_by")
        .all()
        .order_by("-created_at")
    )

    # 1. Filter by Movement Type (purchase, sale, adjustment, etc.)
    product_type = request.GET.get("product_type")
    if product_type:
        movements = movements.filter(product__product_type=product_type)

    # 2. Filter by Product Name, SKU, or UUID
    product_query = request.GET.get("product")
    if product_query:
        try:
            # Check if input is a valid UUID
            valid_uuid = uuid.UUID(product_query)
            movements = movements.filter(product_id=valid_uuid)
        except ValueError:
            # Not a UUID -> Search case-insensitively by Product Name or SKU
            movements = movements.filter(
                Q(product__name__icontains=product_query)
                | Q(product__sku__icontains=product_query)
            )

    # 3. Filter by Date Range
    date_from = request.GET.get("date_from")
    if date_from:
        movements = movements.filter(created_at__date__gte=date_from)

    date_to = request.GET.get("date_to")
    if date_to:
        movements = movements.filter(created_at__date__lte=date_to)

    # 4. Pagination
    paginator = Paginator(movements, 50)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "page_obj": page_obj,
        "movements": page_obj,
        # "selected_type": movement_type or "",
        "product_query": product_query or "",
        "product_type": product_type or "",
        "date_from": date_from or "",
        "date_to": date_to or "",
    }

    return render(request, "inventory/stock_movement.html", context)


# ================= stock_movement_print_view ===================================


@login_required
def stock_movement_print_view(request):
    """Print stock movements in invoice format (browser print)."""
    movements = (
        StockMovement.objects.select_related("product", "created_by")
        .all()
        .order_by("-created_at")
    )

    movement_type = request.GET.get("type")
    if movement_type:
        movements = movements.filter(movement_type=movement_type)

    product_query = request.GET.get("product")
    if product_query:
        try:
            valid_uuid = uuid.UUID(product_query)
            movements = movements.filter(product_id=valid_uuid)
        except ValueError:
            movements = movements.filter(
                Q(product__name__icontains=product_query)
                | Q(product__sku__icontains=product_query)
            )

    date_from = request.GET.get("date_from")
    if date_from:
        movements = movements.filter(created_at__date__gte=date_from)

    date_to = request.GET.get("date_to")
    if date_to:
        movements = movements.filter(created_at__date__lte=date_to)

    company = getattr(request, 'company', None) or Company.objects.first()

    pharmacy_info = {
        'name': company.name if company else 'Robby One Pharmacy',
        'p_o_box': getattr(company, 'p_o_box', '') if company else '',
        'address': (f"P.O.BOX {company.p_o_box} {company.location}" if company and company.p_o_box and company.location else
                    getattr(company, 'address', '') if company else ''),
        'phone': getattr(company, 'phone', '') if company else '',
        'email': getattr(company, 'email', '') if company else '',
        'tin': getattr(company, 'tax_id', '') if company else '',
        'location': getattr(company, 'location', '') if company else '',
    }

    bank_accounts = list(
        company.payment_methods.filter(is_active=True).values('bank_name', 'account_name', 'account_number')
        if company else []
    )

    total_movements = movements.count()
    total_quantity = movements.aggregate(total=Sum('quantity'))['total'] or 0
    type_totals_amount = movements.aggregate(total=Sum('total_amount'))['total'] or 0

    type_rows = movements.values('movement_type').annotate(
        count=Count('id'),
        total_qty=Sum('quantity'),
        total_amt=Sum('total_amount'),
    )
    type_labels = dict(StockMovement.MOVEMENT_TYPES)
    type_breakdown = []
    for row in type_rows:
        type_code = row['movement_type']
        type_breakdown.append({
            'type': type_labels.get(type_code, type_code),
            'count': row['count'],
            'total_qty': row['total_qty'] or 0,
            'total_amt': row['total_amt'] or 0,
        })

    context = {
        'movements': movements,
        'company': company,
        'pharmacy_info': pharmacy_info,
        'bank_accounts': bank_accounts,
        'report_date': timezone.now().strftime('%d/%m/%Y %H:%M'),
        'generated_by': request.user.get_full_name() or request.user.username,
        'total_movements': total_movements,
        'total_quantity': total_quantity,
        'type_totals_amount': type_totals_amount,
        'type_breakdown': type_breakdown,
        'date_from': date_from or '',
        'date_to': date_to or '',
        'selected_type': dict(StockMovement.MOVEMENT_TYPES).get(movement_type, '') if movement_type else '',
        'product_query': product_query or '',
    }
    return render(request, "inventory/stock_movement_print.html", context)


# ===================== stock_adjustment_fuction ===============================

@login_required
def stock_adjustment_view(request):
    """Adjust stock levels manually"""
    if request.method == 'POST':
        form = StockAdjustmentForm(request.POST)
        if form.is_valid():
            adjustment = form.save(commit=False)
            adjustment.created_by = request.user

            product = adjustment.product
            previous_quantity = product.current_stock

            adjustment.previous_quantity = previous_quantity

            adjustment_type = form.cleaned_data.get('adjustment_type')
            if adjustment_type == 'decrease':
                adjustment.new_quantity = previous_quantity - adjustment.quantity
            else:
                adjustment.new_quantity = previous_quantity + adjustment.quantity

            if adjustment.new_quantity < 0:
                messages.error(request, 'Cannot reduce stock below zero.')
                return render(request, 'inventory/stock_adjustment.html', {'form': form})

            adjustment.save()

            product.current_stock = adjustment.new_quantity
            product.save(update_fields=['current_stock'])

            StockMovement.objects.create(
                product=product,
                movement_type='adjustment',
                quantity=adjustment.quantity,
                previous_quantity=previous_quantity,
                new_quantity=adjustment.new_quantity,
                reference_type='Adjustment',
                reference_id=str(adjustment.id),
                notes=f"{adjustment_type.title()} ({adjustment.get_reason_display()}). {adjustment.notes}",
                created_by=request.user
            )

            ActivityLog.objects.create(
                user=request.user,
                action='update',
                model_name='InventoryAdjustment',
                object_id=str(adjustment.id),
                object_repr=f"{product.name} adjustment",
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, 'Stock adjusted successfully!')
            return redirect('inventory:stock_movement')
    else:
        form = StockAdjustmentForm()

    context = {'form': form}
    return render(request, 'inventory/stock_adjustment.html', context)


# ==================== stock_adjustment_history_fuction =======================


@login_required
def adjustment_list_view(request):
    """List every stock adjustment recorded for the active company."""
    adjustments = (
        InventoryAdjustment.objects.select_related(
            "product", "created_by", "approved_by"
        )
        .all()
        .order_by("-created_at")
    )

    product_query = request.GET.get("product", "")
    if product_query:
        adjustments = adjustments.filter(
            Q(adjustment_number__icontains=product_query)
            | Q(product__name__icontains=product_query)
            | Q(product__sku__icontains=product_query)
        )

    reason = request.GET.get("reason", "")
    if reason:
        adjustments = adjustments.filter(reason=reason)

    date_from = request.GET.get("date_from", "")
    if date_from:
        adjustments = adjustments.filter(created_at__date__gte=date_from)

    date_to = request.GET.get("date_to", "")
    if date_to:
        adjustments = adjustments.filter(created_at__date__lte=date_to)

    paginator = Paginator(adjustments, 50)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "adjustments": page_obj,
        "page_obj": page_obj,
        "reasons": InventoryAdjustment.ADJUSTMENT_REASONS,
        "product_query": product_query,
        "reason": reason,
        "date_from": date_from,
        "date_to": date_to,
        "total_adjustments": adjustments.count(),
        "increase_count": adjustments.filter(
            new_quantity__gt=F("previous_quantity")
        ).count(),
        "decrease_count": adjustments.filter(
            new_quantity__lt=F("previous_quantity")
        ).count(),
    }
    return render(request, "inventory/adjustment_list.html", context)


@login_required
def export_stock_pdf_view(request):
    """Generate PDF report of current stock levels based on active filters"""
    products = Product.objects.filter(is_active=True).select_related('category')

    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) |
            Q(generic_name__icontains=search) |
            Q(sku__icontains=search)
        )

    category_id = request.GET.get('category')
    if category_id:
        products = products.filter(category_id=category_id)

    low_stock = request.GET.get('low_stock')
    if low_stock:
        products = products.filter(current_stock__lte=F('reorder_level'))

    context = {
        'products': products,
        'search': search,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'total_items': products.count(),
    }

    template = get_template('inventory/stock_list_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Stock_List_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response


# ==============================================================================
# LOW STOCK REPORT VIEWS
# ==============================================================================

def _get_low_stock_products():
    """Helper to query all active low stock products"""
    return Product.objects.filter(
        current_stock__lte=F('reorder_level'),
        current_stock__gt=0,
        is_active=True
    ).select_related('category')


@login_required
def low_stock_report_view(request):
    """Generate low stock report page"""
    products = _get_low_stock_products()
    context = {'products': products}
    return render(request, 'inventory/low_stock_report.html', context)


@login_required
def export_low_stock_pdf_view(request):
    """Exports low stock report to PDF"""
    products = _get_low_stock_products()

    context = {
        'products': products,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'total_items': products.count(),
    }

    template = get_template('inventory/low_stock_report_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Low_Stock_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response


@login_required
def export_low_stock_excel_view(request):
    """Exports low stock report to Excel (.xlsx)"""
    products = _get_low_stock_products()

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Low Stock Report"

    header_fill = PatternFill(start_color="0D5C3A", end_color="0D5C3A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB')
    )

    headers = [
        "S/N",
        "Product Name",
        "Generic Name",
        "SKU",
        "Category",
        "Current Stock",
        "Reorder Level",
        "Shortage",
        "Supplier"
    ]

    worksheet.append(headers)

    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for idx, product in enumerate(products, start=1):
        category_name = product.category.name if product.category else "-"
        supplier_obj = getattr(product, 'supplier', None)
        supplier_name = supplier_obj.name if supplier_obj and hasattr(supplier_obj, 'name') else "-"
        shortage = getattr(product, 'reorder_quantity', None) or product.reorder_level

        row = [
            idx,
            product.name,
            product.generic_name or "-",
            product.sku,
            category_name,
            f"{product.current_stock} {product.unit}",
            f"{product.reorder_level} {product.unit}",
            f"{shortage} {product.unit}",
            supplier_name
        ]
        worksheet.append(row)

        row_num = idx + 1
        for col_num in range(1, len(headers) + 1):
            cell = worksheet.cell(row=row_num, column=col_num)
            cell.border = thin_border
            if col_num in [1, 4, 6, 7, 8]:
                cell.alignment = Alignment(horizontal="center")

    for col in worksheet.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        worksheet.column_dimensions[col_letter].width = max(max_len + 3, 12)

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"Low_Stock_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    workbook.save(response)
    return response


# ==============================================================================
# STOCK ALERTS VIEWS (low stock + expiring)
# ==============================================================================

def _active_alerts():
    """Sync alert state with current stock/expiry data, then return active
    low-stock and expiry alerts prepared for display and export.

    Running the sync here guarantees the page always reflects reality:
    alerts clear as soon as stock is added or expiry dates move out of the
    warning window, even if no signal fired in between.
    """
    generate_stock_alerts()
    today = timezone.now().date()

    low_alerts = list(
        StockAlert.objects.filter(
            status='active', alert_type__in=['out_of_stock', 'low_stock']
        ).select_related('product', 'product__category')
    )
    low_alerts.sort(key=lambda a: (
        0 if a.alert_type == 'out_of_stock' else 1,
        a.product.current_stock,
        a.product.name,
    ))

    expiry_alerts = list(
        StockAlert.objects.filter(
            status='active', alert_type__in=['expired', 'expiring_soon']
        ).select_related('product', 'product__category')
    )
    for alert in expiry_alerts:
        if alert.alert_type == 'expiring_soon':
            alert.days_left = alert.current_value
            alert.expiry_date = today + timedelta(days=alert.current_value)
        else:
            alert.days_left = -alert.current_value
            alert.expiry_date = today - timedelta(days=alert.current_value)
    expiry_alerts.sort(key=lambda a: (
        0 if a.alert_type == 'expired' else 1,
        a.days_left,
    ))

    return low_alerts, expiry_alerts


@login_required
def stock_alerts_view(request):
    """Alert centre: active low stock and short-expiring items in one place."""
    low_alerts, expiry_alerts = _active_alerts()
    out_count = sum(1 for a in low_alerts if a.alert_type == 'out_of_stock')
    expiring_count = sum(1 for a in expiry_alerts if a.alert_type == 'expiring_soon')

    context = {
        'low_alerts': low_alerts,
        'expiry_alerts': expiry_alerts,
        'out_of_stock_count': out_count,
        'low_stock_count': len(low_alerts) - out_count,
        'expiring_count': expiring_count,
        'expired_count': len(expiry_alerts) - expiring_count,
        'total_alerts': len(low_alerts) + len(expiry_alerts),
    }
    return render(request, 'inventory/stock_alerts.html', context)


@login_required
def export_alerts_pdf_view(request):
    """Exports the current low stock + expiry alerts to PDF."""
    low_alerts, expiry_alerts = _active_alerts()

    context = {
        'low_alerts': low_alerts,
        'expiry_alerts': expiry_alerts,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'low_count': len(low_alerts),
        'expiry_count': len(expiry_alerts),
    }

    template = get_template('inventory/alerts_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Stock_Alerts_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response


@login_required
def export_alerts_excel_view(request):
    """Exports the current low stock + expiry alerts to Excel (.xlsx)."""
    low_alerts, expiry_alerts = _active_alerts()

    workbook = openpyxl.Workbook()
    header_fill = PatternFill(start_color="0D5C3A", end_color="0D5C3A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB')
    )

    def write_sheet(ws, headers, rows, center_cols=()):
        ws.append(headers)
        for col_num in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_num)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for idx, row in enumerate(rows, start=2):
            ws.append(row)
            for col_num in range(1, len(headers) + 1):
                cell = ws.cell(row=idx, column=col_num)
                cell.border = thin_border
                if col_num in center_cols:
                    cell.alignment = Alignment(horizontal="center")
        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

    low_ws = workbook.active
    low_ws.title = "Low Stock"
    write_sheet(
        low_ws,
        ["S/N", "Product Name", "Generic Name", "SKU", "Category",
         "Current Stock", "Reorder Level", "Status"],
        [
            [
                idx,
                alert.product.name,
                alert.product.generic_name or "-",
                alert.product.sku,
                alert.product.category.name if alert.product.category else "-",
                f"{alert.product.current_stock} {alert.product.unit}",
                f"{alert.product.reorder_level} {alert.product.unit}",
                "Out of Stock" if alert.alert_type == 'out_of_stock' else "Low Stock",
            ]
            for idx, alert in enumerate(low_alerts, start=1)
        ],
        center_cols=(1, 6, 7, 8),
    )

    expiry_ws = workbook.create_sheet("Expiring & Expired")
    write_sheet(
        expiry_ws,
        ["S/N", "Product Name", "SKU", "Category", "Status", "Expiry Date",
         "Days Left", "Current Stock", "Details"],
        [
            [
                idx,
                alert.product.name,
                alert.product.sku,
                alert.product.category.name if alert.product.category else "-",
                "Expired" if alert.alert_type == 'expired' else "Expiring Soon",
                alert.expiry_date.strftime('%Y-%m-%d') if alert.expiry_date else "-",
                alert.days_left,
                f"{alert.product.current_stock} {alert.product.unit}",
                alert.message,
            ]
            for idx, alert in enumerate(expiry_alerts, start=1)
        ],
        center_cols=(1, 5, 6, 7, 8),
    )

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"Stock_Alerts_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    workbook.save(response)
    return response


# ==============================================================================
# CATEGORY & API VIEWS
# ==============================================================================

@login_required
def category_list_view(request):
    """List all categories"""
    categories = Category.objects.filter(parent__isnull=True)
    context = {'categories': categories}
    return render(request, 'inventory/category_list.html', context)


@login_required
def category_create_view(request):
    """Create a new category"""
    if request.method == 'POST':
        form = CategoryForm(request.POST)
        if form.is_valid():
            category = form.save()
            messages.success(request, f'Category "{category.name}" created successfully!')
            return redirect('inventory:category_list')
    else:
        form = CategoryForm()

    context = {'form': form, 'title': 'Add Category'}
    return render(request, 'inventory/category_form.html', context)


@login_required
def barcode_lookup_view(request):
    """Look up product by barcode"""
    if request.method == 'GET' and request.GET.get('barcode'):
        barcode = request.GET.get('barcode')
        try:
            product = Product.objects.get(barcode=barcode, is_active=True)
            data = {
                'id': str(product.id),
                'name': product.name,
                'generic_name': product.generic_name,
                'sku': product.sku,
                'price': float(product.selling_price) if product.selling_price else 0,
                'stock': product.current_stock,
            }
            return JsonResponse(data)
        except Product.DoesNotExist:
            return JsonResponse({'error': 'Product not found'}, status=404)

    return JsonResponse({'error': 'Invalid request'}, status=400)


@login_required
def api_product_stock(request, product_id):
    """API endpoint to get product stock information"""
    try:
        product = get_object_or_404(Product, id=product_id)
        return JsonResponse({
            'id': str(product.id),
            'name': product.name,
            'current_stock': product.current_stock,
            'purchase_price': float(product.purchase_price),
            'selling_price': float(product.selling_price) if product.selling_price else 0,
            'markup_percent': float(product.discount_percent) if product.discount_percent else 0,
            'batch_number': product.batch_number or '',
            'expiry_date': product.expiry_date.isoformat() if product.expiry_date else '',
            'reorder_level': product.reorder_level,
            'is_low_stock': product.current_stock <= product.reorder_level,
            'is_out_of_stock': product.current_stock <= 0,
        })
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)


@login_required
def api_product_create(request):
    """AJAX endpoint to create a product inline (e.g. while creating a purchase order)
    without leaving/navigating away from the current form."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': {'__all__': ['Invalid request.']}}, status=400)

    form = ProductForm(request.POST, request.FILES)
    if not form.is_valid():
        errors = {field: [str(e) for e in errs] for field, errs in form.errors.items()}
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    try:
        product = form.save(commit=False)
        product.current_stock = 0
        product.created_by = request.user

        # Set default values if not provided (mirror product_create_view)
        if not product.unit:
            product.unit = 'piece'
        if not product.reorder_level:
            product.reorder_level = 10
        if not product.minimum_stock:
            product.minimum_stock = 5
        if not product.maximum_stock:
            product.maximum_stock = 500

        product.save()

        ActivityLog.objects.create(
            user=request.user,
            action='create',
            model_name='Product',
            object_id=str(product.id),
            object_repr=product.name,
            ip_address=request.META.get('REMOTE_ADDR')
        )

        markup = request.POST.get('markup_percentage')
        wholesale_markup = request.POST.get('wholesale_markup_percentage')
        return JsonResponse({
            'success': True,
            'product': {
                'id': str(product.id),
                'name': product.name,
                'sku': product.sku,
                'generic_name': product.generic_name,
                'purchase_price': float(product.purchase_price),
                'selling_price': float(product.selling_price) if product.selling_price else 0,
                'markup_percent': float(markup) if markup else 0,
                'wholesale_price': float(product.wholesale_price) if product.wholesale_price else 0,
                'wholesale_markup_percent': float(wholesale_markup) if wholesale_markup else 0,
                'batch_number': product.batch_number or '',
                'expiry_date': product.expiry_date.isoformat() if product.expiry_date else '',
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'errors': {'__all__': [f'Error saving product: {str(e)}']}}, status=400)


# ==============================================================================
# SALES REPORT VIEWS & EXPORTS
# ==============================================================================

def _get_filtered_sales(request):
    """Helper function to filter sales items based on request parameters"""
    queryset = SaleItem.objects.select_related('sale', 'sale__customer', 'product').order_by('-sale__created_at')

    # Search filter (Product name or Customer name)
    search = request.GET.get('search', '').strip()
    if search:
        queryset = queryset.filter(
            Q(product__name__icontains=search) |
            Q(sale__customer__first_name__icontains=search) |
            Q(sale__customer__last_name__icontains=search) |
            Q(sale__customer_name__icontains=search)
        )

    # Payment Status filter
    payment_status = request.GET.get('payment_status', '').strip()
    if payment_status:
        queryset = queryset.filter(sale__payment_status__iexact=payment_status)

    # Date Range filters
    date_from = request.GET.get('date_from', '').strip()
    if date_from:
        queryset = queryset.filter(sale__created_at__date__gte=date_from)

    date_to = request.GET.get('date_to', '').strip()
    if date_to:
        queryset = queryset.filter(sale__created_at__date__lte=date_to)

    return queryset


def _get_item_amount_paid(item):
    """Helper to safely extract or calculate the amount paid for a line item"""
    if hasattr(item, 'total_price') and item.total_price is not None:
        return float(item.total_price)
    if hasattr(item, 'amount_paid') and item.amount_paid is not None:
        return float(item.amount_paid)
    if hasattr(item, 'unit_price') and item.unit_price is not None:
        return float(item.quantity * item.unit_price)
    if item.product and hasattr(item.product, 'selling_price') and item.product.selling_price:
        return float(item.quantity * item.product.selling_price)
    return 0.0


@login_required
def sales_report_view(request):
    """Renders the interactive Sales Report page with filters and pagination"""
    sales_items_qs = _get_filtered_sales(request)

    # Aggregate summaries across all matching filtered records
    total_records = sales_items_qs.count()
    aggregated = sales_items_qs.aggregate(
        total_qty=Sum('quantity'),
        total_amt=Sum('subtotal')
    )
    total_quantity = aggregated['total_qty'] or 0
    total_amount_paid = float(aggregated['total_amt'] or 0)

    paginator = Paginator(sales_items_qs, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    # Attach calculated amount paid for current page display
    for item in page_obj:
        item.calculated_amount_paid = _get_item_amount_paid(item)

    context = {
        'sales_items': page_obj,
        'search': request.GET.get('search', ''),
        'payment_status': request.GET.get('payment_status', ''),
        'date_from': request.GET.get('date_from', ''),
        'date_to': request.GET.get('date_to', ''),
        'total_records': total_records,
        'total_quantity': total_quantity,
        'total_amount_paid': total_amount_paid,
    }
    return render(request, 'inventory/sales_report.html', context)


@login_required
def export_sales_pdf_view(request):
    """Exports filtered sales report to PDF using xhtml2pdf"""
    sales_items_qs = _get_filtered_sales(request)

    sales_items_list = []
    total_quantity = 0
    total_amount_paid = 0.0

    for item in sales_items_qs:
        amt = _get_item_amount_paid(item)
        item.calculated_amount_paid = amt
        sales_items_list.append(item)
        total_quantity += item.quantity
        total_amount_paid += amt

    context = {
        'sales_items': sales_items_list,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'total_records': len(sales_items_list),
        'total_quantity': total_quantity,
        'total_amount_paid': total_amount_paid,
        'search': request.GET.get('search', ''),
        'payment_status': request.GET.get('payment_status', ''),
        'date_from': request.GET.get('date_from', ''),
        'date_to': request.GET.get('date_to', ''),
    }

    template = get_template('inventory/sales_report_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Sales_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response


@login_required
def export_sales_excel_view(request):
    """Exports filtered sales report to Excel (.xlsx) using openpyxl"""
    sales_items_qs = _get_filtered_sales(request)

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Sales Report"
    worksheet.views.sheetView[0].showGridLines = True

    # Header & Row Styles
    header_fill = PatternFill(start_color="0D5C3A", end_color="0D5C3A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")
    total_fill = PatternFill(start_color="E6F0EC", end_color="E6F0EC", fill_type="solid")
    total_font = Font(name="Calibri", size=11, bold=True, color="0D5C3A")

    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB')
    )
    total_border = Border(
        top=Side(style='thin', color='0D5C3A'),
        bottom=Side(style='double', color='0D5C3A'),
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB')
    )

    headers = [
        "S/N",
        "Date & Time",
        "Product Name",
        "Customer Name",
        "Quantity Sold",
        "Amount Paid",
        "Payment Status"
    ]

    worksheet.append(headers)

    # Style Headers
    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # Add Data Rows
    start_row = 2
    for idx, item in enumerate(sales_items_qs, start=1):
        sale = item.sale

        # Resolve customer name
        if sale.customer:
            cust_name = sale.customer.get_full_name() if hasattr(sale.customer, 'get_full_name') and sale.customer.get_full_name() else str(sale.customer)
        else:
            cust_name = getattr(sale, 'customer_name', None) or 'Walk-in Customer'

        # Format creation date
        formatted_date = sale.created_at.strftime('%Y-%m-%d %H:%M') if sale.created_at else 'N/A'

        # Extract payment status & amount
        status = getattr(sale, 'payment_status', None) or getattr(sale, 'status', 'N/A')
        amount_paid = _get_item_amount_paid(item)

        row = [
            idx,
            formatted_date,
            item.product.name if item.product else 'Unknown Product',
            cust_name,
            item.quantity,
            amount_paid,
            str(status).capitalize()
        ]
        worksheet.append(row)

        row_num = start_row + idx - 1
        is_even = idx % 2 == 0

        for col_num in range(1, len(headers) + 1):
            cell = worksheet.cell(row=row_num, column=col_num)
            cell.border = thin_border
            if is_even:
                cell.fill = zebra_fill

            if col_num in [1, 2, 7]:
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_num in [5, 6]:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                if col_num == 6:
                    cell.number_format = 'TZS #,##0.00'

    # Summary Row
    last_data_row = start_row + len(sales_items_qs) - 1
    total_row_num = last_data_row + 1

    total_label_cell = worksheet.cell(row=total_row_num, column=1, value="TOTAL")
    total_label_cell.alignment = Alignment(horizontal="center", vertical="center")

    total_qty_cell = worksheet.cell(row=total_row_num, column=5, value=f"=SUM(E{start_row}:E{last_data_row})")
    total_qty_cell.alignment = Alignment(horizontal="right", vertical="center")

    total_amt_cell = worksheet.cell(row=total_row_num, column=6, value=f"=SUM(F{start_row}:F{last_data_row})")
    total_amt_cell.number_format = 'TZS #,##0.00'
    total_amt_cell.alignment = Alignment(horizontal="right", vertical="center")

    for col_num in range(1, len(headers) + 1):
        cell = worksheet.cell(row=total_row_num, column=col_num)
        cell.font = total_font
        cell.fill = total_fill
        cell.border = total_border

    # Auto-adjust Column Widths
    for col in worksheet.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        worksheet.column_dimensions[col_letter].width = max(max_len + 4, 12)

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"Sales_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    workbook.save(response)
    return response


# ==============================================================================
# PRICELIST VIEWS
# ==============================================================================

def pisa_link_callback(uri, rel):
    """Resolve local media/static URLs to filesystem paths for xhtml2pdf."""
    if uri.startswith(settings.MEDIA_URL):
        path = os.path.join(settings.MEDIA_ROOT, uri.replace(settings.MEDIA_URL, '', 1))
    elif uri.startswith(settings.STATIC_URL):
        path = os.path.join(settings.STATIC_ROOT, uri.replace(settings.STATIC_URL, '', 1))
    elif uri.startswith('/') and not uri.startswith('http'):
        path = os.path.join(settings.MEDIA_ROOT, uri.lstrip('/').replace('media/', '', 1))
    else:
        return uri
    return path if os.path.exists(path) else uri


@login_required
def pricelist_view(request):
    """Render selection page to choose price type for the pricelist PDF"""
    return render(request, 'inventory/pricelist.html')


@login_required
def pricelist_pdf_view(request):
    """Generate a PDF of all active products, showing retail or wholesale price"""
    price_type = request.GET.get('price_type', 'retail')
    if price_type not in ('retail', 'wholesale'):
        price_type = 'retail'

    price_type_label = 'Retail Price' if price_type == 'retail' else 'Wholesale Price'

    products = Product.objects.filter(is_active=True).select_related('category').order_by('name')

    company = getattr(request, 'company', None) or Company.objects.first()

    pharmacy_info = {
        'name': company.name if company else 'Robby One Pharmacy',
        'p_o_box': getattr(company, 'p_o_box', '') if company else '',
        'address': (f"P.O.BOX {company.p_o_box} {company.location}" if company and company.p_o_box and company.location else
                    getattr(company, 'address', '') if company else ''),
        'phone': getattr(company, 'phone', '') if company else '',
        'email': getattr(company, 'email', '') if company else '',
        'tin': getattr(company, 'tax_id', '') if company else '',
        'location': getattr(company, 'location', '') if company else '',
    }

    context = {
        'products': products,
        'price_type': price_type,
        'price_type_label': price_type_label,
        'company': company,
        'pharmacy_info': pharmacy_info,
        'generated_at': timezone.now(),
        'generated_by': request.user.get_full_name() or request.user.username,
        'total_items': products.count(),
    }

    template = get_template('inventory/pricelist_pdf.html')
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"Pricelist_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response, link_callback=pisa_link_callback)
    if pisa_status.err:
        return HttpResponse('Error generating PDF', status=500)

    return response