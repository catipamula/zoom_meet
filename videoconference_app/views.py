import json
import os
import random
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordResetForm
from django.core.mail import send_mail
from django.db import IntegrityError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from . import ai_service
from .forms import RegisterForm
from .models import MeetingInsight, ScheduledMeeting

# Track active random-call rooms: room_id -> {"count": int, "topics": str, "embedding": list}
active_rooms = {}


def forgot_password(request):
    if request.method == 'POST':
        form = PasswordResetForm(request.POST)
        if form.is_valid():
            form.save(
                request=request,
                use_https=request.is_secure(),
                from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
                email_template_name='password_reset_email.html',
            )
            return render(request, 'forgot_password.html', {
                'success': 'If this email exists, a password reset link has been sent.'
            })
        return render(request, 'forgot_password.html', {
            'error': 'Enter a valid registered email.'
        })
    return render(request, 'forgot_password.html')


def features(request):
    return render(request, 'features.html')


def contact(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        email = request.POST.get('email', '').strip()
        message = request.POST.get('message', '').strip()

        triage = ai_service.triage_support_message(name, email, message)
        triage_line = ""
        if triage.get('ok'):
            triage_line = (
                f"\n[AI Triage: {triage.get('category')} | Urgency: {triage.get('urgency')}]\n"
                f"AI Summary: {triage.get('summary')}\n"
            )

        subject = f"New Contact Message from {name}"
        body = f"Name: {name}\nEmail: {email}\n{triage_line}\nMessage:\n{message}"

        try:
            from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', getattr(settings, 'EMAIL_HOST_USER', 'your_email@gmail.com'))
            recipient_email = getattr(settings, 'EMAIL_HOST_USER', 'chakravarthy.atipamula@gmail.com')
            send_mail(
                subject,
                body,
                from_email,
                [recipient_email],
                fail_silently=False,
            )
            return JsonResponse({
                'status': 'success',
                'message': 'Message sent successfully!',
                'triage': triage if triage.get('ok') else None,
            })
        except Exception:
            return JsonResponse({
                'status': 'error',
                'message': 'Failed to send message. Please try again.',
                'triage': triage if triage.get('ok') else None,
            })

    return render(request, 'contact.html', {'ai_configured': ai_service.is_ai_configured()})


def index(request):
    return render(request, 'index.html')


def register(request):
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            try:
                form.save()
                return render(request, 'login.html', {'success': "Registration successful. Please login."})
            except IntegrityError:
                error_message = "A user with that username already exists."
                return render(request, 'register.html', {'error': error_message, 'form': form})
        else:
            error_message = form.errors.as_text()
            return render(request, 'register.html', {'error': error_message, 'form': form})

    return render(request, 'register.html', {'form': RegisterForm()})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("/dashboard")
    if request.method == "POST":
        email = request.POST.get('email')
        password = request.POST.get('password')
        user = authenticate(request, username=email, password=password)
        if user is not None:
            login(request, user)
            next_url = request.GET.get('next') or request.POST.get('next') or "/dashboard"
            return redirect(next_url)
        else:
            return render(request, 'login.html', {'error': "Invalid credentials. Please try again."})

    return render(request, 'login.html')


@login_required
def dashboard(request):
    display_name = request.user.first_name or request.user.username.split('@')[0]
    insights = MeetingInsight.objects.filter(user=request.user)[:10]
    scheduled_meetings = ScheduledMeeting.objects.filter(host=request.user)[:6]
    return render(request, 'dashboard.html', {
        'name': display_name,
        'user': request.user,
        'insights': insights,
        'scheduled_meetings': scheduled_meetings,
        'ai_configured': ai_service.is_ai_configured(),
    })


@login_required
def videocall(request):
    full_name = f"{request.user.first_name} {request.user.last_name}".strip()
    is_random = request.GET.get('random') == '1'
    topics = request.GET.get('topics', '').strip()
    icebreakers = ai_service.generate_icebreakers(topics) if is_random else []
    return render(request, 'videocall.html', {
        'name': full_name or request.user.username,
        'is_random': is_random,
        'topics': topics,
        'icebreakers_json': json.dumps(icebreakers),
        'ai_configured': ai_service.is_ai_configured(),
    })


def logout_view(request):
    if request.user.is_authenticated:
        logout(request)
        messages.success(request, "Logged out successfully!")
    return redirect("index")


@login_required
def join_room(request):
    if request.method == 'POST':
        room_id = request.POST.get('roomID', '').strip()
        return redirect(f"/meeting?roomID={room_id}")
    return render(request, 'joinroom.html', {
        'prefill_room': request.GET.get('roomID', '').strip(),
    })


@login_required
def random_call(request):
    global active_rooms
    topics = request.GET.get('topics', '').strip()

    room_id = ai_service.smart_match_room(topics, active_rooms)
    if room_id is not None:
        active_rooms[room_id]['count'] += 1
        if active_rooms[room_id]['count'] >= 2:
            del active_rooms[room_id]
    else:
        room_id = str(random.randint(1000, 9999))
        active_rooms[room_id] = {
            'count': 1,
            'topics': topics,
            'embedding': ai_service.compute_embedding(topics) if topics else [],
        }

    url = f"/meeting?roomID={room_id}&random=1"
    if topics:
        url += f"&topics={quote(topics)}"
    return redirect(url)


@api_view(['POST'])
@parser_classes([MultiPartParser])
def save_recording(request):
    if request.method == 'POST' and request.FILES.get('file'):
        recording_file = request.FILES['file']

        upload_dir = os.path.join(settings.BASE_DIR, 'media', 'recordings')
        os.makedirs(upload_dir, exist_ok=True)

        safe_name = os.path.basename(recording_file.name)
        file_path = os.path.join(upload_dir, safe_name)

        with open(file_path, 'wb+') as destination:
            for chunk in recording_file.chunks():
                destination.write(chunk)

        return Response({
            'message': 'Recording saved successfully',
            'filename': safe_name,
        }, status=200)

    return Response({'error': 'File missing or incorrect method'}, status=400)


# ==================== Gemini AI Endpoints ====================

def _parse_json_body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


@login_required
@require_POST
def ai_summarize_meeting(request):
    """Analyze an uploaded audio/video recording and/or transcript text and save MeetingInsight."""
    room_id = request.POST.get('room_id', '').strip()
    title = request.POST.get('title', '').strip()
    transcript_text = request.POST.get('transcript_text', '').strip()
    uploaded = request.FILES.get('file')

    file_path = None
    mime_type = None
    filename = ''

    if uploaded:
        upload_dir = os.path.join(settings.BASE_DIR, 'media', 'recordings')
        os.makedirs(upload_dir, exist_ok=True)
        filename = os.path.basename(uploaded.name)
        file_path = os.path.join(upload_dir, filename)
        mime_type = uploaded.content_type
        with open(file_path, 'wb+') as dest:
            for chunk in uploaded.chunks():
                dest.write(chunk)

    if not file_path and not transcript_text:
        return JsonResponse({'ok': False, 'error': 'Provide a recording file or meeting transcript/notes.'}, status=400)

    result = ai_service.analyze_meeting_media(
        file_path=file_path,
        mime_type=mime_type,
        transcript_text=transcript_text,
        title=title or (f"Meeting {room_id}" if room_id else "Meeting Notes"),
    )
    if not result.get('ok'):
        return JsonResponse(result, status=200)

    insight = MeetingInsight.objects.create(
        user=request.user,
        room_id=room_id,
        title=result['title'][:200],
        recording_filename=filename,
        transcript=result['transcript'],
        summary=result['summary'],
        action_items=result['action_items'],
        decisions=result['decisions'],
        chapters=result['chapters'],
        embedding=result['embedding'],
    )

    return JsonResponse({
        'ok': True,
        'insight': {
            'id': insight.id,
            'title': insight.title,
            'room_id': insight.room_id,
            'summary': insight.summary,
            'transcript': insight.transcript,
            'action_items': insight.action_items,
            'decisions': insight.decisions,
            'chapters': insight.chapters,
            'created_at': insight.created_at.strftime('%b %d, %Y %H:%M'),
        },
    })


@login_required
@require_POST
def ai_ask_meetings(request):
    body = _parse_json_body(request)
    question = (body.get('question') or '').strip()
    if not question:
        return JsonResponse({'ok': False, 'error': 'Please enter a question.'}, status=400)

    insights = list(MeetingInsight.objects.filter(user=request.user)[:30])
    result = ai_service.ask_meetings_rag(question, insights)
    return JsonResponse(result)


@login_required
@require_POST
def ai_copilot(request):
    body = _parse_json_body(request)
    prompt = (body.get('prompt') or '').strip()
    if not prompt:
        return JsonResponse({'ok': False, 'error': 'Please enter a prompt for @AI.'}, status=400)

    result = ai_service.meeting_copilot_reply(
        prompt=prompt,
        room_id=(body.get('room_id') or '').strip(),
        transcript_context=body.get('transcript_context') or '',
        image_base64=body.get('image_base64'),
        image_mime=body.get('image_mime') or 'image/jpeg',
    )
    return JsonResponse(result)


@login_required
@require_POST
def ai_caption_translate(request):
    body = _parse_json_body(request)
    text = (body.get('text') or '').strip()
    audio_b64 = body.get('audio_base64')
    target_language = (body.get('target_language') or 'English').strip()
    if not text and not audio_b64:
        return JsonResponse({'ok': False, 'error': 'No speech or text supplied.'}, status=400)

    result = ai_service.transcribe_and_translate(
        text=text,
        audio_base64=audio_b64,
        audio_mime=body.get('audio_mime') or 'audio/webm',
        target_language=target_language,
    )
    return JsonResponse(result)


@login_required
@require_POST
def ai_moderate(request):
    body = _parse_json_body(request)
    text = (body.get('text') or '').strip()
    return JsonResponse(ai_service.moderate_message(text))


@login_required
@require_POST
def ai_schedule_meeting(request):
    body = _parse_json_body(request)
    prompt_text = (body.get('prompt') or '').strip()
    if not prompt_text:
        return JsonResponse({'ok': False, 'error': 'Describe the meeting you want to schedule.'}, status=400)

    parsed = ai_service.parse_meeting_schedule(prompt_text)
    if not parsed.get('ok'):
        return JsonResponse(parsed)

    room_id = str(random.randint(100000, 999999))
    meeting = ScheduledMeeting.objects.create(
        host=request.user,
        title=parsed['title'][:200],
        room_id=room_id,
        scheduled_for=parsed['scheduled_for'][:120],
        invitees=parsed['invitees'],
        notes=parsed['notes'],
    )
    return JsonResponse({
        'ok': True,
        'meeting': {
            'id': meeting.id,
            'title': meeting.title,
            'room_id': meeting.room_id,
            'scheduled_for': meeting.scheduled_for,
            'invitees': meeting.invitees,
            'notes': meeting.notes,
        },
    })


@login_required
def ai_schedule_ics(request, pk):
    meeting = get_object_or_404(ScheduledMeeting, pk=pk, host=request.user)
    ics_content = "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Zoom AI Scheduler//EN",
        "BEGIN:VEVENT",
        f"UID:zoom-{meeting.room_id}-{meeting.id}@zoomclone.local",
        f"SUMMARY:{meeting.title}",
        f"DESCRIPTION:Room ID: {meeting.room_id} | When: {meeting.scheduled_for} | {meeting.notes}",
        f"LOCATION:Room {meeting.room_id}",
        "END:VEVENT",
        "END:VCALENDAR",
    ])
    resp = HttpResponse(ics_content, content_type='text/calendar')
    resp['Content-Disposition'] = f'attachment; filename="meeting-{meeting.room_id}.ics"'
    return resp


@require_POST
def ai_support_triage(request):
    body = _parse_json_body(request)
    name = (body.get('name') or '').strip()
    email = (body.get('email') or '').strip()
    message = (body.get('message') or '').strip()
    if not message:
        return JsonResponse({'ok': False, 'error': 'Please describe your issue first.'}, status=400)
    return JsonResponse(ai_service.triage_support_message(name, email, message))
