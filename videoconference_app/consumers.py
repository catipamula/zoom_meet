import json
from channels.generic.websocket import AsyncWebsocketConsumer


class RandomCallConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.room_name = self.scope['url_route']['kwargs']['room_id']
        self.room_group_name = f'randomcall_{self.room_name}'
        query_bytes = self.scope.get('query_string', b'')
        self.is_random = b'random=1' in query_bytes

        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name,
        )
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name,
        )

        if self.is_random:
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'user_left',
                    'message': 'Peer has left the random call.',
                },
            )

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
        except json.JSONDecodeError:
            return

        msg_type = data.get('type', 'chat')

        if msg_type == 'reaction':
            emoji = (data.get('emoji') or '').strip()[:16]
            if emoji:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'emoji_reaction',
                        'sender': data.get('sender', 'Participant'),
                        'emoji': emoji,
                        'raised': bool(data.get('raised', False)),
                    },
                )
            return

        if msg_type == 'caption':
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'live_caption',
                    'speaker': data.get('speaker', 'Participant'),
                    'text': data.get('text', ''),
                    'language': data.get('language', 'en'),
                },
            )
            return

        if msg_type == 'moderation_alert':
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'moderation_warning',
                    'reason': data.get('reason', 'Inappropriate message detected.'),
                },
            )
            return

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'chat_message',
                'sender': data.get('sender', 'Participant'),
                'message': data.get('message', ''),
                'is_ai': bool(data.get('is_ai', False)),
            },
        )

    async def emoji_reaction(self, event):
        await self.send(text_data=json.dumps({
            'type': 'reaction',
            'sender': event.get('sender', 'Participant'),
            'emoji': event.get('emoji', '👍'),
            'raised': bool(event.get('raised', False)),
        }))

    async def chat_message(self, event):
        await self.send(text_data=json.dumps({
            'type': 'chat',
            'sender': event.get('sender', 'Participant'),
            'message': event.get('message', ''),
            'is_ai': event.get('is_ai', False),
        }))

    async def live_caption(self, event):
        await self.send(text_data=json.dumps({
            'type': 'caption',
            'speaker': event.get('speaker', 'Participant'),
            'text': event.get('text', ''),
            'language': event.get('language', 'en'),
        }))

    async def moderation_warning(self, event):
        await self.send(text_data=json.dumps({
            'type': 'moderation_warning',
            'reason': event.get('reason', ''),
        }))

    async def user_left(self, event):
        await self.send(text_data=json.dumps({
            'leave': True,
            'message': event.get('message', 'User has left the room'),
        }))
