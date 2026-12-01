from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "chatting"

urlpatterns = [
    path("", views.chat_list, name="chat_list"),
    path("new/", views.start_chat, name="start_chat"),
    path("chat/<int:conversation_id>/", views.chat_room, name="chat_room"),
    path("chat/<int:conversation_id>/send/", views.send_message, name="send_message"),
    path("notifications/", views.notifications, name="notifications"),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(template_name="chatting/login.html"),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
]
