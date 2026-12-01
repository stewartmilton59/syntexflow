from django.urls import path
from . import views
from .views import (
    PurchaseRequestCreateView,
    PurchaseRequestListView,
    SupplierCreateView
)

app_name = 'purchases'

urlpatterns = [
    # Purchase Order URLs
    path('', views.purchase_order_list_view, name='purchase_order_list'),
    path('orders/', views.purchase_order_list_view, name='purchase_order_list'),
    path('orders/create/', views.purchase_order_create_view, name='purchase_order_create'),
    path('orders/<uuid:pk>/', views.purchase_order_detail_view, name='purchase_order_detail'),
    path('orders/<uuid:pk>/cancel/', views.purchase_order_cancel_view, name='purchase_order_cancel'),
    path('orders/<uuid:pk>/pdf/', views.purchase_order_pdf_view, name='purchase_order_pdf'),
    path('Purchase_Request_List/', PurchaseRequestListView.as_view(), name='purchase_request_list'),
    path('create/', PurchaseRequestCreateView.as_view(), name='purchase_request_create'),
    path('request/<int:pk>/approve/', views.purchase_request_approve_view, name='purchase_request_approve'),
    path('request/<int:pk>/edit/', views.purchase_request_edit_view, name='purchase_request_edit'),
    path('request/<int:pk>/print/', views.purchase_request_print_view, name='purchase_request_print'),
    path('supplier/add/', SupplierCreateView.as_view(), name='supplier_create'),
    path('suppliers/', views.supplier_list, name='supplier_list'),
    path('suppliers/export/<str:format>/', views.supplier_spend_export, name='supplier_spend_export'),
    path('supplier/<int:pk>/export/<str:format>/', views.supplier_spend_export, name='supplier_detail_spend_export'),
    path('supplier/<int:pk>/', views.SupplierDetailView.as_view(), name='supplier_detail'),
]