from django.db import models
from django.contrib.auth.models import User


class Meeting(models.Model):
    room_id = models.CharField(max_length=100, unique=True)
    participants = models.ManyToManyField(User, related_name='meetings')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.room_id


class MeetingInsight(models.Model):
    """Stores AI-generated meeting transcripts, summaries, action items, and embeddings."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='meeting_insights')
    room_id = models.CharField(max_length=100, blank=True, default='')
    title = models.CharField(max_length=200, default='Meeting Notes')
    recording_filename = models.CharField(max_length=255, blank=True, default='')
    transcript = models.TextField(blank=True, default='')
    summary = models.TextField(blank=True, default='')
    action_items = models.JSONField(default=list, blank=True)
    decisions = models.JSONField(default=list, blank=True)
    chapters = models.JSONField(default=list, blank=True)
    embedding = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} ({self.room_id or 'Uploaded'})"


class ScheduledMeeting(models.Model):
    """Stores AI-parsed scheduled meetings and invitees."""

    host = models.ForeignKey(User, on_delete=models.CASCADE, related_name='scheduled_meetings')
    title = models.CharField(max_length=200)
    room_id = models.CharField(max_length=100)
    scheduled_for = models.CharField(max_length=120, blank=True, default='Upcoming')
    invitees = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} - Room {self.room_id}"
