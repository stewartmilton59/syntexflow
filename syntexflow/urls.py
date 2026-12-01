from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.views.static import serve as serve_file

# Custom error handlers
handler400 = 'core.views.bad_request'
handler403 = 'core.views.permission_denied'
handler404 = 'core.views.page_not_found'
handler500 = 'core.views.server_error'

urlpatterns = [
    path('dev/', admin.site.urls),
    path('', include('core.urls')),
    path('accounts/', include('accounts.urls')),
    path('inventory/', include('inventory.urls')),
    path('purchases/', include('purchases.urls')),
    path('finance/', include('finance.urls')),
    path('chatting/', include('chatting.urls')),
    # Legacy POS aliases. The first include owns the "sales" namespace; the
    # aliases get their own namespace so reverse('sales:...') stays unambiguous.
    path('pos', include(('sales.urls', 'sales'), namespace='sales_pos')),
    path('pos/', include('sales.urls')),
    path('possales/', include(('sales.urls', 'sales'), namespace='sales_legacy')),
    path('possales', include(('sales.urls', 'sales'), namespace='sales_legacy_noslash')),
    # Progresive web app Url
    path('', include('pwa.urls')),
]

# Uploaded media (avatars, documents, imports) must stay reachable even when
# DEBUG is False - static files are already served by WhiteNoise, and on
# PythonAnywhere there is no separate media server, so serve them from Django.
urlpatterns += [
    re_path(r'^media/(?P<path>.*)$', serve_file, {'document_root': settings.MEDIA_ROOT}),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
