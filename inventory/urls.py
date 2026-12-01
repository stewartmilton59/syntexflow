# inventory/urls.py

from django.urls import path
from . import views

app_name = 'inventory'

urlpatterns = [
    # Product URLs
    path('', views.product_list_view, name='product_list'),
    path('products/', views.product_list_view, name='product_list'),
    path('audit/', views.product_audit_view, name='product_audit'),
    path('audit/print/', views.product_audit_print_view, name='product_audit_print'),
    path('import/products/', views.product_import_view, name='product_import'),
    path('import/products/template/', views.product_import_template_view, name='product_import_template'),
    path('products/create/', views.product_create_view, name='product_create'),
    path('products/merge/', views.product_merge_view, name='product_merge'),
    path('products/<uuid:pk>/', views.product_detail_view, name='product_detail'),
    path('products/<uuid:pk>/update/', views.product_update_view, name='product_update'),
    path('products/<uuid:pk>/delete/', views.product_delete_view, name='product_delete'),

    # Stock URLs
    path('stock/', views.stock_list_view, name='stock_list'),
    path('stock/export-pdf/', views.export_stock_pdf_view, name='export_stock_pdf'),
    path('stock/movements/', views.stock_movement_view, name='stock_movement'),
    path('stock/movements/print/', views.stock_movement_print_view, name='stock_movement_print'),
    path('stock/adjustments/', views.stock_adjustment_view, name='stock_adjustment'),
    path('stock/adjustments/history/', views.adjustment_list_view, name='adjustment_list'),
    path('stock/alerts/', views.stock_alerts_view, name='stock_alerts'),
    path('stock/alerts/export-pdf/', views.export_alerts_pdf_view, name='export_alerts_pdf'),
    path('stock/alerts/export-excel/', views.export_alerts_excel_view, name='export_alerts_excel'),

    # Reports
    path('reports/low-stock/', views.low_stock_report_view, name='low_stock_report'),
    path('reports/low-stock/export-pdf/', views.export_low_stock_pdf_view, name='export_low_stock_pdf'),
    path('reports/low-stock/export-excel/', views.export_low_stock_excel_view, name='export_low_stock_excel'),
    path('reports/sales/', views.sales_report_view, name='sales_report'),
    path('reports/sales/export-pdf/', views.export_sales_pdf_view, name='export_sales_pdf'),
    path('reports/sales/export-excel/', views.export_sales_excel_view, name='export_sales_excel'),

    # API URLs
    path('api/product/<uuid:product_id>/stock/', views.api_product_stock, name='api_product_stock'),
    path('api/product/create/', views.api_product_create, name='api_product_create'),
    path('api/barcode-lookup/', views.barcode_lookup_view, name='barcode_lookup'),

    # Category URLs
    path('categories/', views.category_list_view, name='category_list'),
    path('categories/create/', views.category_create_view, name='category_create'),

    # Price List
    path('pricelist/', views.pricelist_view, name='pricelist'),
    path('pricelist/pdf/', views.pricelist_pdf_view, name='pricelist_pdf'),
]