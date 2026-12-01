from .views import _unread_queryset


def unread_notifications(request):
    """Exposes `chat_unread_count` (unread chat messages) to all templates.

    Register in settings.TEMPLATES.OPTIONS.context_processors:
        "chatting.context_processors.unread_notifications"
    """
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {"chat_unread_count": 0}
    return {"chat_unread_count": _unread_queryset(user).count()}
