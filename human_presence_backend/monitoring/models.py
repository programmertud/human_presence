import hashlib
import secrets
from datetime import timedelta

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class Device(models.Model):
    """Represents a physical ESP32 + LD2410C + SIM900A monitoring node."""

    class PresenceState(models.TextChoices):
        DETECTED = 'DETECTED', 'Human Detected'
        CLEAR = 'CLEAR', 'No Human Present'

    device_id = models.CharField(max_length=64, unique=True, db_index=True)
    device_name = models.CharField(max_length=120)
    location = models.CharField(max_length=160, blank=True, default='')
    presence_status = models.CharField(
        max_length=16,
        choices=PresenceState.choices,
        default=PresenceState.CLEAR,
    )
    is_online = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True, db_index=True)
    wifi_rssi = models.IntegerField(null=True, blank=True, help_text='Wi-Fi RSSI in dBm')
    connection_status = models.CharField(max_length=32, default='OFFLINE')
    api_token_hash = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['device_name', 'device_id']

    def __str__(self) -> str:
        return f'{self.device_name} ({self.device_id})'

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()

    def set_token(self, raw_token: str) -> None:
        self.api_token_hash = self.hash_token(raw_token)

    def verify_token(self, raw_token: str) -> bool:
        if not raw_token or not self.api_token_hash:
            return False
        candidate_hash = self.hash_token(raw_token)
        return secrets.compare_digest(self.api_token_hash, candidate_hash)

    def effective_is_online(self, timeout_seconds: int = 30) -> bool:
        if not self.last_seen:
            return False
        cutoff = timezone.now() - timedelta(seconds=timeout_seconds)
        return self.last_seen >= cutoff


class PresenceEvent(models.Model):
    """Records human presence detection and clearance state transitions."""

    class EventType(models.TextChoices):
        DETECTED = 'DETECTED', 'Detected'
        CLEAR = 'CLEAR', 'Cleared'

    device = models.ForeignKey(
        Device,
        on_delete=models.CASCADE,
        related_name='events',
    )
    event_id = models.CharField(max_length=96, db_index=True)
    event_type = models.CharField(
        max_length=16,
        choices=EventType.choices,
        db_index=True,
    )
    presence_status = models.BooleanField(
        help_text='True when human is detected, False when cleared',
    )
    detected_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text='Device-side NTP timestamp when the transition occurred',
    )
    received_at = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        help_text='Server-side timestamp when the event was received',
    )
    wifi_rssi = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ['-received_at']
        constraints = [
            models.UniqueConstraint(
                fields=['device', 'event_id'],
                name='uniq_device_event_id',
            ),
        ]
        indexes = [
            models.Index(fields=['device', '-received_at']),
            models.Index(fields=['event_type', '-received_at']),
        ]

    def __str__(self) -> str:
        return f'{self.device.device_id} [{self.event_type}] {self.event_id}'

    @property
    def effective_timestamp(self):
        return self.detected_at or self.received_at


class SmsNotification(models.Model):
    """Tracks SMS alert submissions and delivery status reported by the device."""

    class SmsStatus(models.TextChoices):
        QUEUED = 'QUEUED', 'Queued'
        SUBMITTED = 'SUBMITTED', 'Submitted'
        DELIVERED = 'DELIVERED', 'Delivered'
        FAILED = 'FAILED', 'Failed'

    device = models.ForeignKey(
        Device,
        on_delete=models.CASCADE,
        related_name='notifications',
    )
    event = models.ForeignKey(
        PresenceEvent,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notifications',
    )
    recipient = models.CharField(max_length=32)
    message = models.TextField()
    status = models.CharField(
        max_length=16,
        choices=SmsStatus.choices,
        default=SmsStatus.QUEUED,
        db_index=True,
    )
    status_detail = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'{self.recipient} ({self.status})'


class SystemSettings(models.Model):
    """Global system, SMS, and heartbeat configuration."""

    system_name = models.CharField(
        max_length=120,
        default='Human Presence Monitoring System',
    )
    sms_enabled = models.BooleanField(default=True)
    sms_clearance_enabled = models.BooleanField(default=False)
    sms_recipient_number = models.CharField(max_length=32, default='+639124492121')
    heartbeat_timeout = models.PositiveIntegerField(
        default=30,
        validators=[MinValueValidator(10), MaxValueValidator(3600)],
        help_text='Seconds without heartbeat before marking device offline',
    )
    debounce_ms = models.PositiveIntegerField(
        default=1500,
        validators=[MinValueValidator(100), MaxValueValidator(30000)],
        help_text='Recommended radar debounce window in milliseconds',
    )
    device_config = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'System Settings'
        verbose_name_plural = 'System Settings'

    def __str__(self) -> str:
        return self.system_name

    @classmethod
    def get_solo(cls) -> 'SystemSettings':
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
