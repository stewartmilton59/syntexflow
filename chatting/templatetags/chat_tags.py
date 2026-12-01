from django import template

register = template.Library()


@register.filter
def unread_for(conversation, user):
    """Usage: {{ conversation|unread_for:request.user }}"""
    return conversation.unread_count_for(user)
