from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import Conversation, Message


def is_support(user):
    """Support agents are identified as staff. Swap for a group/flag if needed."""
    return user.is_staff or user.is_superuser


def _unread_queryset(user):
    """Messages addressed to `user` that are still unread."""
    if is_support(user):
        conversations = Conversation.objects.filter(status=Conversation.STATUS_OPEN) | Conversation.objects.filter(
            agent=user
        )
        conversations = conversations.distinct()
    else:
        conversations = Conversation.objects.filter(customer=user)
    return (
        Message.objects.filter(conversation__in=conversations, is_read=False)
        .exclude(sender=user)
        .select_related("sender", "conversation")
    )


def _visible_conversations(user):
    if is_support(user):
        return Conversation.objects.all()
    return Conversation.objects.filter(customer=user)


@login_required
def chat_list(request):
    """Landing page with a hero CTA and a list of the user's conversations."""
    conversations = _visible_conversations(request.user)
    return render(
        request,
        "chatting/chat_list.html",
        {
            "conversations": conversations,
        },
    )


@login_required
def start_chat(request):
    """Reuse an open conversation for the customer, or create a new one."""
    user = request.user
    if is_support(user):
        return redirect("chatting:chat_list")

    # GET: show the start-chat form first; the chat is only created on submit.
    if request.method == "POST":
        topic = request.POST.get("topic", "").strip()
        first_message = request.POST.get("message", "").strip()

        conversation = Conversation.objects.create(customer=user, topic=topic)
        if first_message:
            Message.objects.create(
                conversation=conversation, sender=user, content=first_message
            )
        return redirect("chatting:chat_room", conversation_id=conversation.id)

    return render(
        request,
        "chatting/start_chat.html",
        {
            "conversations": _visible_conversations(request.user),
        },
    )


@login_required
def chat_room(request, conversation_id):
    conversation = get_object_or_404(Conversation, pk=conversation_id)
    can_view = (
        is_support(request.user)
        or conversation.customer_id == request.user.id
        or conversation.agent_id == request.user.id
    )
    if not can_view:
        return redirect("chatting:chat_list")

    conversation.messages.exclude(sender=request.user).update(is_read=True)

    return render(
        request,
        "chatting/chatting.html",
        {
            "conversation": conversation,
            "messages": conversation.messages.select_related("sender"),
            "conversations": _visible_conversations(request.user),
        },
    )


@login_required
@require_POST
def send_message(request, conversation_id):
    """HTTP path for sending a message (used as fallback or by the form)."""
    conversation = get_object_or_404(Conversation, pk=conversation_id)
    can_send = (
        is_support(request.user)
        or conversation.customer_id == request.user.id
        or conversation.agent_id == request.user.id
    )
    if not can_send:
        return HttpResponseForbidden("You are not allowed to send messages here.")

    content = (request.POST.get("content") or "").strip()
    if content:
        Message.objects.create(
            conversation=conversation, sender=request.user, content=content
        )

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"ok": True})
    return redirect("chatting:chat_room", conversation_id=conversation.id)


@login_required
def notifications(request):
    unread = _unread_queryset(request.user)
    return render(
        request,
        "chatting/notifications.html",
        {
            "unread": unread,
        },
    )
