from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('features/', views.features, name='features'),
    path('register/', views.register, name='register'),
    path('login/', views.login_view, name='login'),
    path('contact/', views.contact, name='contact'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('logout/', views.logout_view, name='logout'),
    path('meeting/', views.videocall, name='meeting'),
    path('join_room/', views.join_room, name='join_room'),
    path('random_call/', views.random_call, name='random_call'),
    path('save-recording/', views.save_recording, name='save_recording'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(
        template_name='password_reset_confirm.html'
    ), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(
        template_name='password_reset_done.html'
    ), name='password_reset_complete'),

    # Gemini AI endpoints
    path('api/ai/summarize/', views.ai_summarize_meeting, name='ai_summarize_meeting'),
    path('api/ai/ask-meetings/', views.ai_ask_meetings, name='ai_ask_meetings'),
    path('api/ai/copilot/', views.ai_copilot, name='ai_copilot'),
    path('api/ai/caption-translate/', views.ai_caption_translate, name='ai_caption_translate'),
    path('api/ai/moderate/', views.ai_moderate, name='ai_moderate'),
    path('api/ai/schedule/', views.ai_schedule_meeting, name='ai_schedule_meeting'),
    path('api/ai/schedule/<int:pk>/ics/', views.ai_schedule_ics, name='ai_schedule_ics'),
    path('api/ai/support-triage/', views.ai_support_triage, name='ai_support_triage'),
]
