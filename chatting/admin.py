from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from core.forms import TenantInlineFormSet
from .models import Conversation, Message


class MessageInline(TabularInline):
    model = Message
    extra = 0
    formset = TenantInlineFormSet
    fields = ("sender", "content", "is_read", "created_at")
    readonly_fields = ("sender", "content", "is_read", "created_at")
    
    # 1. Enable inline deletion checkbox
    can_delete = True
    
    # Optional: explicitly allow deletion if object permissions restrict it
    def has_delete_permission(self, request, obj=None):
        return True


@admin.register(Conversation)
class ConversationAdmin(ModelAdmin):
    list_display = ("id", "customer", "agent", "topic", "status", "updated_at")
    list_filter = ("status", "created_at")
    search_fields = ("customer__username", "customer__email", "topic")
    inlines = [MessageInline]
    
    # Enable standard bulk delete action
    actions = ["delete_selected"]


@admin.register(Message)
class MessageAdmin(ModelAdmin):
    list_display = ("id", "conversation", "sender", "content", "is_read", "created_at")
    list_filter = ("is_read", "created_at")
    search_fields = ("content", "sender__username")
    readonly_fields = ("created_at",)
    
    # Enable standard bulk delete action
    actions = ["delete_selected"]