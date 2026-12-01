import uuid
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator
from django.utils import timezone
from decimal import Decimal

from core.managers import TenantModel


class PurchaseOrder(TenantModel):
    """Purchase Order for ordering products - Simplified"""
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    po_number = models.CharField(max_length=50, blank=True)
    invoice_number = models.CharField(max_length=100, blank=True, null=True)
    supplier = models.ForeignKey(
        'Supplier',
        on_delete=models.PROTECT,
        related_name='purchase_orders',
        null=True,
        blank=True,
        verbose_name="Supplier",
    )
    # Keep historical supplier names that could not be linked to a Supplier.
    supplier_name = models.CharField(max_length=200, blank=True)

    # Order Details
    order_date = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)

    # Financial
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')

    # Tracking
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='pos_created')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['company', 'po_number'], name='po_company_po_number_uniq'),
            models.UniqueConstraint(fields=['company', 'invoice_number'], name='po_company_invoice_uniq'),
        ]
        indexes = [
            models.Index(fields=['po_number']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.po_number}"

    def save(self, *args, **kwargs):
        if not self.po_number:
            year = timezone.now().strftime('%Y')
            month = timezone.now().strftime('%m')
            prefix = f"PO{year}{month}"
            last_po = PurchaseOrder.objects.filter(
                po_number__startswith=prefix
            ).order_by('-po_number').first()

            if last_po:
                last_number = int(last_po.po_number[-4:])
                new_number = last_number + 1
            else:
                new_number = 1

            self.po_number = f"{prefix}{str(new_number).zfill(4)}"

        super().save(*args, **kwargs)

    def calculate_totals(self):
        """Calculate order totals"""
        items = self.items.all()
        self.subtotal = sum(item.subtotal for item in items)
        self.total_amount = self.subtotal
        self.save(update_fields=['subtotal', 'total_amount'])


class PurchaseOrderItem(TenantModel):
    """Items in purchase order"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey('inventory.Product', on_delete=models.CASCADE, related_name='purchase_items')

    quantity = models.IntegerField(validators=[MinValueValidator(1)])
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    markup_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    selling_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    batch_number = models.CharField(max_length=100, blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f"{self.purchase_order.po_number} - {self.product.name}"

    def save(self, *args, **kwargs):
        self.subtotal = self.quantity * self.unit_price

        if self.selling_price is None and self.markup_percent:
            self.selling_price = self.unit_price * (Decimal('1') + (self.markup_percent / Decimal('100')))

        if self.selling_price is None:
            self.selling_price = self.product.selling_price or self.unit_price

        super().save(*args, **kwargs)

# ==============================================================================
# ============ supplier Inf ====================================================
class Supplier(TenantModel):
    name = models.CharField(max_length=255, verbose_name="Supplier Name")
    tax_id = models.CharField(max_length=50, blank=True, null=True, verbose_name="Tax ID / TIN Number")
    contact_person = models.CharField(max_length=255, blank=True, null=True, verbose_name="Contact Person")
    category = models.CharField(max_length=100, blank=True, null=True, verbose_name="Category")
    phone = models.CharField(max_length=20, verbose_name="Phone Number")
    email = models.EmailField(verbose_name="Email Address", blank=True, null=True)
    address = models.TextField(verbose_name="Physical Address", blank=True, null=True)
    payment_terms = models.CharField(max_length=100, blank=True, null=True, verbose_name="Payment Terms")
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name="Credit Limit")
    is_active = models.BooleanField(default=True, verbose_name="Active Vendor")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['company', 'tax_id'], name='supplier_company_tax_id_uniq'),
        ]

    def __str__(self):
        return self.name


class Product(TenantModel):
    name = models.CharField(max_length=255, verbose_name="Medicine Name")
    purchase_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
        verbose_name="Purchase Price"
    )

    def __str__(self):
        return f"{self.name} - ${self.purchase_price}"


class PurchaseRequest(TenantModel):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    product = models.ForeignKey(
        'inventory.Product',
        on_delete=models.CASCADE,
        related_name='purchase_requests',
        verbose_name="Medicine"
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE,
        related_name='purchase_requests',
        verbose_name="Supplier"
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        verbose_name="Quantity"
    )
    estimated_buying_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name="Estimated Buying Price"
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_purchase_requests',
        verbose_name="Created By"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_purchase_requests',
        verbose_name="Approved By"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        # Automatically pull purchase price from Product if not explicitly provided
        if not self.estimated_buying_price and self.product:
            self.estimated_buying_price = self.product.purchase_price * self.quantity
        super().save(*args, **kwargs)

    def __str__(self):
        return f"PR #{self.id} - {self.product.name} ({self.quantity})"