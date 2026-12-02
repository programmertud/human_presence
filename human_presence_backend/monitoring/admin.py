from django.contrib import admin

from .models import Device, PresenceEvent, SmsNotification, SystemSettings


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = (
        'device_id',
        'device_name',
        'location',
        'presence_status',
        'is_online',
        'last_seen',
        'wifi_rssi',
    )
    list_filter = ('presence_status', 'is_online')
    search_fields = ('device_id', 'device_name', 'location')
    readonly_fields = ('created_at', 'updated_at', 'api_token_hash')


@admin.register(PresenceEvent)
class PresenceEventAdmin(admin.ModelAdmin):
    list_display = (
        'event_id',
        'device',
        'event_type',
        'presence_status',
        'detected_at',
        'received_at',
    )
    list_filter = ('event_type', 'device')
    search_fields = ('event_id', 'device__device_id', 'device__device_name')
    readonly_fields = ('received_at',)


@admin.register(SmsNotification)
class SmsNotificationAdmin(admin.ModelAdmin):
    list_display = ('recipient', 'device', 'status', 'created_at')
    list_filter = ('status', 'device')
    search_fields = ('recipient', 'message')


@admin.register(SystemSettings)
class SystemSettingsAdmin(admin.ModelAdmin):
    list_display = (
        'system_name',
        'sms_enabled',
        'sms_recipient_number',
        'heartbeat_timeout',
        'updated_at',
    )
