import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from .models import Conversation, Message


class ChatConsumer(AsyncWebsocketConsumer):
    """Real-time chat over WebSockets at ws(s)://host/ws/chat/<conversation_id>/"""

    async def connect(self):
        self.user = self.scope.get("user")
        if self.user is None or not self.user.is_authenticated:
            await self.close()
            return

        self.conversation_id = self.scope["url_route"]["kwargs"]["conversation_id"]
        self.room_group_name = f"chat_{self.conversation_id}"

        if not await self.user_can_access(self.user.id, self.conversation_id):
            await self.close()
            return

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def receive(self, text_data):
        data = json.loads(text_data)
        content = (data.get("message") or "").strip()
        if not content:
            return

        saved = await self.save_message(self.conversation_id, self.user.id, content)
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                "message": saved["content"],
                "sender_id": saved["sender_id"],
                "sender_name": saved["sender_name"],
                "created_at": saved["created_at"],
            },
        )

    async def chat_message(self, event):
        await self.send(
            text_data=json.dumps(
                {
                    "message": event["message"],
                    "sender_id": event["sender_id"],
                    "sender_name": event["sender_name"],
                    "created_at": event["created_at"],
                }
            )
        )

    @database_sync_to_async
    def user_can_access(self, user_id, conversation_id):
        try:
            conversation = Conversation.objects.get(pk=conversation_id)
        except Conversation.DoesNotExist:
            return False
        return (
            conversation.customer_id == user_id
            or conversation.agent_id == user_id
            or (conversation.agent_id is None and user_id == conversation.customer_id)
            or self.user.is_staff
            or self.user.is_superuser
        )

    @database_sync_to_async
    def save_message(self, conversation_id, user_id, content):
        message = Message.objects.create(
            conversation_id=conversation_id, sender_id=user_id, content=content
        )
        return {
            "content": message.content,
            "sender_id": message.sender_id,
            "sender_name": message.sender.get_full_name() or message.sender.username,
            "created_at": message.created_at.strftime("%H:%M"),
        }
