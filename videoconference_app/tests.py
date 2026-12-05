from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.contrib.messages import get_messages

class ViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='test@example.com',
            email='test@example.com',
            password='testpassword123',
            first_name='Test',
            last_name='User'
        )

    def test_index_view(self):
        response = self.client.get(reverse('index'))
        self.assertEqual(response.status_code, 200)

    def test_login_view_get(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)

    def test_register_view_get(self):
        response = self.client.get(reverse('register'))
        self.assertEqual(response.status_code, 200)

    def test_features_view(self):
        response = self.client.get(reverse('features'))
        self.assertEqual(response.status_code, 200)

    def test_contact_view_get(self):
        response = self.client.get(reverse('contact'))
        self.assertEqual(response.status_code, 200)

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_dashboard_authenticated(self):
        self.client.login(username='test@example.com', password='testpassword123')
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test")
        self.assertContains(response, "New Meeting")
        self.assertContains(response, "Join Meeting")
        self.assertContains(response, "Random Call")

    def test_meeting_authenticated(self):
        self.client.login(username='test@example.com', password='testpassword123')
        response = self.client.get(reverse('meeting'))
        self.assertEqual(response.status_code, 200)

    def test_join_room_view_get_authenticated(self):
        self.client.login(username='test@example.com', password='testpassword123')
        response = self.client.get(reverse('join_room'))
        self.assertEqual(response.status_code, 200)

    def test_join_room_post_redirects_to_meeting(self):
        self.client.login(username='test@example.com', password='testpassword123')
        response = self.client.post(reverse('join_room'), {'roomID': '9999'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/meeting?roomID=9999', response.url)

    def test_random_call_authenticated(self):
        self.client.login(username='test@example.com', password='testpassword123')
        response = self.client.get(reverse('random_call'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/meeting?roomID=', response.url)

    def test_logout_redirects_to_home_with_message(self):
        self.client.login(username='test@example.com', password='testpassword123')
        response = self.client.get(reverse('logout'), follow=True)
        # Check redirection to Home page
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.resolver_match.url_name, 'index')
        # Check success message on home page
        messages = list(response.context['messages'])
        self.assertEqual(len(messages), 1)
        self.assertEqual(str(messages[0]), "Logged out successfully!")
        self.assertContains(response, "Logged out successfully!")

    def test_protected_pages_blocked_after_logout(self):
        self.client.login(username='test@example.com', password='testpassword123')
        self.client.get(reverse('logout'))
        # Try accessing dashboard after logout
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)
        # Try accessing meeting after logout
        response = self.client.get(reverse('meeting'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)


class AIFeatureTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='ai@example.com',
            email='ai@example.com',
            password='testpassword123',
            first_name='Alex',
            last_name='Dev'
        )
        self.client.login(username='ai@example.com', password='testpassword123')

    def test_ai_endpoints_require_login(self):
        self.client.logout()
        for name in ['ai_summarize_meeting', 'ai_ask_meetings', 'ai_copilot', 'ai_caption_translate', 'ai_schedule_meeting']:
            resp = self.client.post(reverse(name))
            self.assertEqual(resp.status_code, 302)

    def test_smart_match_room_and_icebreakers_fallback(self):
        from unittest.mock import patch
        from videoconference_app import ai_service
        rooms = {
            '1111': {'count': 1, 'topics': 'cooking recipes', 'embedding': [1.0, 0.0]},
            '2222': {'count': 1, 'topics': 'django python ai', 'embedding': [0.0, 1.0]},
        }
        with patch('videoconference_app.ai_service.get_genai_client', return_value=None):
            matched = ai_service.smart_match_room('django python', rooms)
            self.assertEqual(matched, '2222')
            icebreakers = ai_service.generate_icebreakers('django')
            self.assertEqual(len(icebreakers), 3)

    def test_ai_summarize_and_rag_with_mocked_service(self):
        from unittest.mock import patch
        from videoconference_app.models import MeetingInsight

        mock_result = {
            'ok': True,
            'ai_configured': True,
            'title': 'Sprint Planning',
            'summary': 'Discussed Q2 roadmap and assigned API tasks.',
            'transcript': 'Alex: Let us ship the Gemini integration.',
            'action_items': ['Alex to deploy API'],
            'decisions': ['Use gemini-3.8-flash'],
            'chapters': [{'timestamp': '00:00', 'topic': 'Roadmap'}],
            'embedding': [0.5, 0.5],
        }
        with patch('videoconference_app.ai_service.analyze_meeting_media', return_value=mock_result):
            resp = self.client.post(reverse('ai_summarize_meeting'), {
                'room_id': '4321',
                'transcript_text': 'Alex: Let us ship the Gemini integration.',
            })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(MeetingInsight.objects.filter(user=self.user).count(), 1)

        with patch('videoconference_app.ai_service.ask_meetings_rag', return_value={
            'ok': True, 'ai_configured': True, 'answer': 'Use gemini-3.8-flash.', 'sources': []
        }):
            rag_resp = self.client.post(
                reverse('ai_ask_meetings'),
                data='{"question": "What model did we choose?"}',
                content_type='application/json'
            )
        self.assertEqual(rag_resp.status_code, 200)
        self.assertIn('gemini-3.8-flash', rag_resp.json()['answer'])

    def test_ai_schedule_and_ics_download(self):
        from unittest.mock import patch
        from videoconference_app.models import ScheduledMeeting

        with patch('videoconference_app.ai_service.parse_meeting_schedule', return_value={
            'ok': True,
            'ai_configured': True,
            'title': 'Design Review',
            'scheduled_for': 'Tomorrow at 4 PM',
            'invitees': ['alex@example.com'],
            'notes': 'Review dashboard UI',
        }):
            resp = self.client.post(
                reverse('ai_schedule_meeting'),
                data='{"prompt": "Design review tomorrow 4 PM"}',
                content_type='application/json'
            )
        self.assertEqual(resp.status_code, 200)
        meeting_id = resp.json()['meeting']['id']
        self.assertEqual(ScheduledMeeting.objects.filter(host=self.user).count(), 1)

        ics_resp = self.client.get(reverse('ai_schedule_ics', args=[meeting_id]))
        self.assertEqual(ics_resp.status_code, 200)
        self.assertIn('BEGIN:VCALENDAR', ics_resp.content.decode())
        self.assertIn('Design Review', ics_resp.content.decode())

    def test_support_triage_validation_and_unconfigured_graceful(self):
        from unittest.mock import patch
        resp_empty = self.client.post(
            reverse('ai_support_triage'),
            data='{"message": ""}',
            content_type='application/json'
        )
        self.assertEqual(resp_empty.status_code, 400)

        with patch('videoconference_app.ai_service.get_genai_client', return_value=None):
            resp = self.client.post(
                reverse('ai_support_triage'),
                data='{"name": "Alex", "email": "alex@example.com", "message": "Mic not working"}',
                content_type='application/json'
            )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()['ok'])
        self.assertFalse(resp.json()['ai_configured'])

    def test_error_formatting_and_reaction_consumer(self):
        import asyncio
        from videoconference_app import ai_service
        from videoconference_app.consumers import RandomCallConsumer

        msg = ai_service._format_gemini_error(Exception("Error 403 reported as leaked"), "Copilot")
        self.assertIn("reported as leaked", msg)
        self.assertIn("Google AI Studio", msg)

        # Verify reaction consumer method serializes reaction payload
        sent = []
        consumer = RandomCallConsumer()
        async def fake_send(text_data=None, bytes_data=None):
            sent.append(text_data)
        consumer.send = fake_send
        asyncio.run(consumer.emoji_reaction({'sender': 'Alex', 'emoji': '👏', 'raised': False}))
        self.assertEqual(len(sent), 1)
        self.assertIn('"type": "reaction"', sent[0])
        self.assertIn('"sender": "Alex"', sent[0])
