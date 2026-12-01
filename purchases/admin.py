from django.contrib import admin
from django.utils.html import format_html
from unfold.admin import ModelAdmin, TabularInline
from core.forms import TenantInlineFormSet
from .models import PurchaseOrder, PurchaseOrderItem, PurchaseRequest, Supplier


class PurchaseOrderItemInline(TabularInline):
    model = PurchaseOrderItem
    extra = 1
    formset = TenantInlineFormSet
    fields = ['product', 'quantity', 'unit_price', 'subtotal']
    readonly_fields = ['subtotal']


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(ModelAdmin):
    list_display = ['po_number', 'order_date', 'status', 'total_amount', 'created_at']
    list_filter = ['status', 'order_date', 'created_at']
    search_fields = ['po_number', 'notes']
    readonly_fields = ['po_number', 'subtotal', 'total_amount', 'created_at', 'updated_at']
    fieldsets = (
        ('Order Information', {
            'fields': ('po_number', 'order_date', 'supplier', 'status', 'notes')
        }),
        ('Financial', {
            'fields': ('subtotal', 'total_amount')
        }),
        ('Tracking', {
            'fields': ('created_by', 'created_at', 'updated_at')
        }),
    )
    inlines = [PurchaseOrderItemInline]
    list_per_page = 25


@admin.register(PurchaseOrderItem)
class PurchaseOrderItemAdmin(ModelAdmin):
    list_display = ['purchase_order', 'product', 'quantity', 'unit_price', 'subtotal']
    list_filter = ['purchase_order__status']
    search_fields = ['purchase_order__po_number', 'product__name']
    readonly_fields = ['subtotal']


@admin.register(PurchaseRequest)
class PurchaseRequestAdmin(ModelAdmin):
    list_display = ['id', 'product', 'supplier', 'quantity', 'status', 'created_by', 'approved_by', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['product__name', 'supplier__name']
    readonly_fields = ['created_at', 'created_by', 'approved_by']
    fieldsets = (
        ('Request Details', {
            'fields': ('product', 'supplier', 'quantity', 'estimated_buying_price', 'status')
        }),
        ('Tracking', {
            'fields': ('created_by', 'approved_by', 'created_at')
        }),
    )
    list_per_page = 25


@admin.register(Supplier)
class SupplierAdmin(ModelAdmin):
    list_display = ['name', 'contact_person', 'phone', 'email', 'category', 'credit_limit', 'is_active']
    list_filter = ['is_active', 'category']
    search_fields = ['name', 'contact_person', 'phone', 'email', 'tax_id']
    list_editable = ['is_active']
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'tax_id', 'contact_person', 'category', 'is_active')
        }),
        ('Contact', {
            'fields': ('phone', 'email', 'address')
        }),
        ('Financial', {
            'fields': ('payment_terms', 'credit_limit')
        }),
    )
    list_per_page = 25
