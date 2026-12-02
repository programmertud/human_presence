import csv
import json
import logging
import secrets
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Count, Q
from django.db.models.functions import TruncDate, TruncMonth, TruncWeek
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .auth import authenticate_device_request
from .excel_export import build_xlsx_bytes
from .models import Device, PresenceEvent, SmsNotification, SystemSettings

logger = logging.getLogger('monitoring')


def _parse_json_body(request) -> tuple[dict | None, JsonResponse | None]:
    try:
        raw = request.body.decode('utf-8') if request.body else '{}'
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None, JsonResponse({'error': 'JSON object expected.'}, status=400)
        return data, None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JsonResponse({'error': 'Invalid JSON payload.'}, status=400)


def _parse_device_timestamp(raw_ts) -> datetime | None:
    """Parse ISO-8601 string or Unix epoch seconds into a timezone-aware datetime."""
    if raw_ts is None or raw_ts == '':
        return None
    if isinstance(raw_ts, (int, float)):
        if raw_ts < 1_600_000_000:
            # Unsynced RTC/millis value; ignore as wall-clock timestamp
            return None
        return datetime.fromtimestamp(float(raw_ts), tz=dt_timezone.utc)
    if isinstance(raw_ts, str):
        raw_str = raw_ts.strip()
        if raw_str.isdigit():
            val = int(raw_str)
            if val < 1_600_000_000:
                return None
            return datetime.fromtimestamp(val, tz=dt_timezone.utc)
        dt = parse_datetime(raw_str)
        if dt is not None:
            if timezone.is_naive(dt):
                return timezone.make_aware(dt, timezone.get_current_timezone())
            return dt
    return None


def _parse_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().upper()
        if v in ('1', 'TRUE', 'YES', 'DETECTED', 'PRESENT'):
            return True
        if v in ('0', 'FALSE', 'NO', 'CLEAR', 'VACANT'):
            return False
    return default


def _sync_device_online_states(timeout_seconds: int) -> list[Device]:
    devices = list(Device.objects.all())
    now = timezone.now()
    cutoff = now - timedelta(seconds=timeout_seconds)
    for dev in devices:
        online = bool(dev.last_seen and dev.last_seen >= cutoff)
        if dev.is_online != online:
            dev.is_online = online
            if not online:
                dev.connection_status = 'OFFLINE'
            dev.save(update_fields=['is_online', 'connection_status'])
    return devices


def _serialize_event(event: PresenceEvent) -> dict:
    local_tz = timezone.get_current_timezone()
    effective = event.effective_timestamp.astimezone(local_tz)
    received = event.received_at.astimezone(local_tz)
    detected = event.detected_at.astimezone(local_tz) if event.detected_at else None
    return {
        'id': event.id,
        'event_id': event.event_id,
        'device_id': event.device.device_id,
        'device_name': event.device.device_name,
        'location': event.device.location,
        'event_type': event.event_type,
        'presence_status': event.presence_status,
        'detected_at': detected.isoformat() if detected else None,
        'received_at': received.isoformat(),
        'effective_at': effective.isoformat(),
        'date_display': effective.strftime('%Y-%m-%d'),
        'time_display': effective.strftime('%I:%M:%S %p'),
        'wifi_rssi': event.wifi_rssi,
    }


def _serialize_device(device: Device, timeout_seconds: int) -> dict:
    local_tz = timezone.get_current_timezone()
    online = device.effective_is_online(timeout_seconds)
    last_seen_local = device.last_seen.astimezone(local_tz) if device.last_seen else None
    return {
        'device_id': device.device_id,
        'device_name': device.device_name,
        'location': device.location,
        'presence_status': device.presence_status,
        'is_online': online,
        'connection_status': 'ONLINE' if online else 'OFFLINE',
        'last_seen': last_seen_local.isoformat() if last_seen_local else None,
        'last_seen_display': (
            last_seen_local.strftime('%Y-%m-%d %I:%M:%S %p')
            if last_seen_local
            else 'Never'
        ),
        'wifi_rssi': device.wifi_rssi,
    }


# ---------------------------------------------------------------------------
# Device REST API Endpoints (Token-authenticated)
# ---------------------------------------------------------------------------


@csrf_exempt
@require_POST
def api_presence(request):
    """Receive human presence detection or clearance events from an ESP32."""
    payload, err = _parse_json_body(request)
    if err:
        return err

    device, auth_err = authenticate_device_request(request, payload)
    if auth_err:
        return auth_err

    event_id = str(payload.get('event_id', '')).strip()
    raw_event_type = str(payload.get('event_type', '')).strip().upper()

    if not event_id:
        return JsonResponse({'error': 'event_id is required.'}, status=400)

    if raw_event_type not in (PresenceEvent.EventType.DETECTED, PresenceEvent.EventType.CLEAR):
        return JsonResponse(
            {'error': 'event_type must be DETECTED or CLEAR.'},
            status=400,
        )

    is_present = _parse_bool(
        payload.get('presence_status'),
        default=(raw_event_type == PresenceEvent.EventType.DETECTED),
    )

    existing = PresenceEvent.objects.filter(device=device, event_id=event_id).first()
    if existing:
        return JsonResponse(
            {
                'status': 'duplicate_ignored',
                'event_id': event_id,
                'server_time': timezone.now().isoformat(),
            },
            status=200,
        )

    detected_at = _parse_device_timestamp(
        payload.get('detected_at') or payload.get('timestamp')
    )
    received_at = timezone.now()
    wifi_rssi = payload.get('wifi_rssi')
    if wifi_rssi is not None:
        try:
            wifi_rssi = int(wifi_rssi)
        except (TypeError, ValueError):
            wifi_rssi = None

    latest_existing = PresenceEvent.objects.filter(device=device).order_by('-received_at').first()

    try:
        event = PresenceEvent.objects.create(
            device=device,
            event_id=event_id,
            event_type=raw_event_type,
            presence_status=is_present,
            detected_at=detected_at,
            received_at=received_at,
            wifi_rssi=wifi_rssi,
        )
    except IntegrityError:
        return JsonResponse(
            {
                'status': 'duplicate_ignored',
                'event_id': event_id,
                'server_time': timezone.now().isoformat(),
            },
            status=200,
        )

    # Update device live state only if this event is not older than a newer already-recorded event
    should_update_state = True
    if latest_existing and detected_at:
        latest_ref = latest_existing.detected_at or latest_existing.received_at
        if detected_at < latest_ref:
            should_update_state = False

    if should_update_state:
        device.presence_status = (
            Device.PresenceState.DETECTED
            if raw_event_type == PresenceEvent.EventType.DETECTED
            else Device.PresenceState.CLEAR
        )
    device.last_seen = received_at
    device.is_online = True
    device.connection_status = str(payload.get('connection_status', 'ONLINE'))[:32]
    if wifi_rssi is not None:
        device.wifi_rssi = wifi_rssi
    device.save()

    # Optional inline SMS status logging from ESP32
    sms_status = str(payload.get('sms_status', '')).strip().upper()
    if sms_status in SmsNotification.SmsStatus.values:
        SmsNotification.objects.create(
            device=device,
            event=event,
            recipient=str(payload.get('sms_recipient', ''))[:32] or 'Configured Recipient',
            message=str(payload.get('sms_message', ''))[:500]
            or 'ALERT: Human presence detected in the monitored area.',
            status=sms_status,
            status_detail=str(payload.get('sms_detail', ''))[:255],
        )

    logger.info(
        'Presence event recorded: device=%s event_id=%s type=%s',
        device.device_id,
        event_id,
        raw_event_type,
    )

    return JsonResponse(
        {
            'status': 'recorded',
            'event_id': event.event_id,
            'event_type': event.event_type,
            'received_at': received_at.isoformat(),
            'server_time': received_at.isoformat(),
        },
        status=201,
    )


@csrf_exempt
@require_POST
def api_heartbeat(request):
    """Update device last_seen and online status without creating presence events."""
    payload, err = _parse_json_body(request)
    if err:
        return err

    device, auth_err = authenticate_device_request(request, payload)
    if auth_err:
        return auth_err

    now = timezone.now()
    device.last_seen = now
    device.is_online = True
    device.connection_status = str(payload.get('connection_status', 'ONLINE'))[:32]

    wifi_rssi = payload.get('wifi_rssi')
    if wifi_rssi is not None:
        try:
            device.wifi_rssi = int(wifi_rssi)
        except (TypeError, ValueError):
            pass

    update_fields = ['last_seen', 'is_online', 'connection_status', 'wifi_rssi', 'updated_at']
    if 'presence_status' in payload:
        is_present = _parse_bool(payload.get('presence_status'), default=False)
        device.presence_status = (
            Device.PresenceState.DETECTED if is_present else Device.PresenceState.CLEAR
        )
        update_fields.append('presence_status')

    device.save(update_fields=update_fields)

    sys_settings = SystemSettings.get_solo()
    return JsonResponse(
        {
            'status': 'ok',
            'device_id': device.device_id,
            'server_time': now.isoformat(),
            'unix_timestamp': int(now.timestamp()),
            'heartbeat_timeout': sys_settings.heartbeat_timeout,
            'sms_enabled': sys_settings.sms_enabled,
            'sms_clearance_enabled': sys_settings.sms_clearance_enabled,
            'sms_recipient_number': sys_settings.sms_recipient_number,
        },
        status=200,
    )


@csrf_exempt
@require_POST
def api_notifications(request):
    """Allow ESP32 to report SMS submission, failure, or delivery status."""
    payload, err = _parse_json_body(request)
    if err:
        return err

    device, auth_err = authenticate_device_request(request, payload)
    if auth_err:
        return auth_err

    status_val = str(payload.get('status', 'SUBMITTED')).strip().upper()
    if status_val not in SmsNotification.SmsStatus.values:
        return JsonResponse({'error': 'Invalid SMS status.'}, status=400)

    event_id = str(payload.get('event_id', '')).strip()
    event = (
        PresenceEvent.objects.filter(device=device, event_id=event_id).first()
        if event_id
        else None
    )

    notification = SmsNotification.objects.create(
        device=device,
        event=event,
        recipient=str(payload.get('recipient', ''))[:32] or 'Configured Recipient',
        message=str(payload.get('message', ''))[:500]
        or 'ALERT: Human presence detected in the monitored area.',
        status=status_val,
        status_detail=str(payload.get('status_detail', ''))[:255],
    )

    return JsonResponse(
        {
            'status': 'logged',
            'notification_id': notification.id,
            'sms_status': notification.status,
        },
        status=201,
    )


# ---------------------------------------------------------------------------
# Web Dashboard JSON APIs (Session-authenticated)
# ---------------------------------------------------------------------------


@login_required
@require_GET
def api_dashboard(request):
    """Return live dashboard state, latest event, device status, and today's stats."""
    sys_settings = SystemSettings.get_solo()
    devices = _sync_device_online_states(sys_settings.heartbeat_timeout)
    local_now = timezone.localtime(timezone.now())
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)

    today_events = PresenceEvent.objects.filter(received_at__gte=today_start)
    today_detections = today_events.filter(event_type=PresenceEvent.EventType.DETECTED).count()
    today_clearances = today_events.filter(event_type=PresenceEvent.EventType.CLEAR).count()

    latest_event = PresenceEvent.objects.select_related('device').first()
    last_detected = (
        PresenceEvent.objects.select_related('device')
        .filter(event_type=PresenceEvent.EventType.DETECTED)
        .first()
    )
    last_cleared = (
        PresenceEvent.objects.select_related('device')
        .filter(event_type=PresenceEvent.EventType.CLEAR)
        .first()
    )

    recent_events = [
        _serialize_event(ev)
        for ev in PresenceEvent.objects.select_related('device')[:12]
    ]

    serialized_devices = [
        _serialize_device(d, sys_settings.heartbeat_timeout) for d in devices
    ]
    primary_device = serialized_devices[0] if serialized_devices else None

    return JsonResponse(
        {
            'system_name': sys_settings.system_name,
            'server_time': local_now.strftime('%Y-%m-%d %I:%M:%S %p'),
            'timezone': str(timezone.get_current_timezone()),
            'heartbeat_timeout': sys_settings.heartbeat_timeout,
            'primary_device': primary_device,
            'devices': serialized_devices,
            'any_online': any(d['is_online'] for d in serialized_devices),
            'any_detected': any(
                d['presence_status'] == Device.PresenceState.DETECTED
                for d in serialized_devices
            ),
            'today_detection_count': today_detections,
            'today_clearance_count': today_clearances,
            'latest_event': _serialize_event(latest_event) if latest_event else None,
            'last_detected_event': _serialize_event(last_detected) if last_detected else None,
            'last_cleared_event': _serialize_event(last_cleared) if last_cleared else None,
            'recent_events': recent_events,
        }
    )


def _filtered_events_queryset(request):
    qs = PresenceEvent.objects.select_related('device').all()
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(event_id__icontains=q)
            | Q(device__device_name__icontains=q)
            | Q(device__device_id__icontains=q)
            | Q(device__location__icontains=q)
        )
    event_type = request.GET.get('event_type', '').strip().upper()
    if event_type in (PresenceEvent.EventType.DETECTED, PresenceEvent.EventType.CLEAR):
        qs = qs.filter(event_type=event_type)

    device_id = request.GET.get('device_id', '').strip()
    if device_id:
        qs = qs.filter(device__device_id=device_id)

    start_date = parse_date(request.GET.get('start_date', '').strip())
    if start_date:
        qs = qs.filter(received_at__date__gte=start_date)

    end_date = parse_date(request.GET.get('end_date', '').strip())
    if end_date:
        qs = qs.filter(received_at__date__lte=end_date)

    return qs


@login_required
@require_GET
def api_events(request):
    """Return paginated event history or CSV export."""
    qs = _filtered_events_queryset(request)

    export_format = request.GET.get('format', '').lower()
    if export_format in ('excel', 'xlsx'):
        headers = [
            'Event ID',
            'Device ID',
            'Device Name',
            'Location',
            'Event Type',
            'Presence Status',
            'Device Timestamp (Asia/Manila)',
            'Server Received (Asia/Manila)',
            'Wi-Fi RSSI (dBm)',
        ]
        rows = []
        for ev in qs[:5000]:
            data = _serialize_event(ev)
            rows.append([
                data['event_id'],
                data['device_id'],
                data['device_name'],
                data['location'],
                data['event_type'],
                'Present' if data['presence_status'] else 'Vacant',
                data['detected_at'] or '',
                data['received_at'],
                data['wifi_rssi'] if data['wifi_rssi'] is not None else '',
            ])
        xlsx_bytes = build_xlsx_bytes('Event History', headers, rows)
        response = HttpResponse(
            xlsx_bytes,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = 'attachment; filename="presence_events.xlsx"'
        return response

    if export_format == 'csv':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="presence_events.csv"'
        writer = csv.writer(response)
        writer.writerow([
            'Event ID',
            'Device ID',
            'Device Name',
            'Location',
            'Event Type',
            'Presence Status',
            'Device Timestamp (Asia/Manila)',
            'Server Received (Asia/Manila)',
            'Wi-Fi RSSI (dBm)',
        ])
        for ev in qs[:5000]:
            data = _serialize_event(ev)
            writer.writerow([
                data['event_id'],
                data['device_id'],
                data['device_name'],
                data['location'],
                data['event_type'],
                'Present' if data['presence_status'] else 'Vacant',
                data['detected_at'] or '',
                data['received_at'],
                data['wifi_rssi'] if data['wifi_rssi'] is not None else '',
            ])
        return response

    try:
        page_num = int(request.GET.get('page', 1))
    except ValueError:
        page_num = 1
    try:
        page_size = min(max(int(request.GET.get('page_size', 20)), 5), 100)
    except ValueError:
        page_size = 20

    paginator = Paginator(qs, page_size)
    page_obj = paginator.get_page(page_num)

    return JsonResponse(
        {
            'count': paginator.count,
            'num_pages': paginator.num_pages,
            'page': page_obj.number,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'results': [_serialize_event(ev) for ev in page_obj.object_list],
        }
    )


def _build_statistics_payload() -> dict:
    local_now = timezone.localtime(timezone.now())
    tz = timezone.get_current_timezone()

    # Daily (last 7 days)
    seven_days_ago = (local_now - timedelta(days=6)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    daily_rows = (
        PresenceEvent.objects.filter(received_at__gte=seven_days_ago)
        .annotate(day=TruncDate('received_at', tzinfo=tz))
        .values('day')
        .annotate(
            detections=Count('id', filter=Q(event_type=PresenceEvent.EventType.DETECTED)),
            clearances=Count('id', filter=Q(event_type=PresenceEvent.EventType.CLEAR)),
        )
        .order_by('day')
    )
    daily_map = {r['day']: r for r in daily_rows}
    daily_labels, daily_detections, daily_clearances = [], [], []
    for offset in range(7):
        day_date = (seven_days_ago + timedelta(days=offset)).date()
        row = daily_map.get(day_date, {'detections': 0, 'clearances': 0})
        daily_labels.append(day_date.strftime('%b %d'))
        daily_detections.append(row['detections'])
        daily_clearances.append(row['clearances'])

    # Weekly (last 8 weeks)
    eight_weeks_ago = (local_now - timedelta(weeks=7)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    weekly_rows = (
        PresenceEvent.objects.filter(received_at__gte=eight_weeks_ago)
        .annotate(week=TruncWeek('received_at', tzinfo=tz))
        .values('week')
        .annotate(
            detections=Count('id', filter=Q(event_type=PresenceEvent.EventType.DETECTED)),
            clearances=Count('id', filter=Q(event_type=PresenceEvent.EventType.CLEAR)),
        )
        .order_by('week')
    )
    weekly_labels = [
        r['week'].strftime('Wk %W (%b %d)') if r['week'] else 'Unknown'
        for r in weekly_rows
    ]
    weekly_detections = [r['detections'] for r in weekly_rows]
    weekly_clearances = [r['clearances'] for r in weekly_rows]

    # Monthly (last 6 months)
    six_months_ago = (local_now - timedelta(days=180)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    monthly_rows = (
        PresenceEvent.objects.filter(received_at__gte=six_months_ago)
        .annotate(month=TruncMonth('received_at', tzinfo=tz))
        .values('month')
        .annotate(
            detections=Count('id', filter=Q(event_type=PresenceEvent.EventType.DETECTED)),
            clearances=Count('id', filter=Q(event_type=PresenceEvent.EventType.CLEAR)),
        )
        .order_by('month')
    )
    monthly_labels = [
        r['month'].strftime('%b %Y') if r['month'] else 'Unknown'
        for r in monthly_rows
    ]
    monthly_detections = [r['detections'] for r in monthly_rows]
    monthly_clearances = [r['clearances'] for r in monthly_rows]

    total_detections = PresenceEvent.objects.filter(
        event_type=PresenceEvent.EventType.DETECTED
    ).count()
    total_clearances = PresenceEvent.objects.filter(
        event_type=PresenceEvent.EventType.CLEAR
    ).count()

    sys_settings = SystemSettings.get_solo()
    devices = _sync_device_online_states(sys_settings.heartbeat_timeout)
    online_count = sum(1 for d in devices if d.is_online)
    uptime_pct = round((online_count / len(devices)) * 100, 1) if devices else 0.0

    return {
        'daily': {
            'labels': daily_labels,
            'detections': daily_detections,
            'clearances': daily_clearances,
        },
        'weekly': {
            'labels': weekly_labels,
            'detections': weekly_detections,
            'clearances': weekly_clearances,
        },
        'monthly': {
            'labels': monthly_labels,
            'detections': monthly_detections,
            'clearances': monthly_clearances,
        },
        'summary': {
            'total_detections': total_detections,
            'total_clearances': total_clearances,
            'total_events': total_detections + total_clearances,
            'device_count': len(devices),
            'online_devices': online_count,
            'uptime_percentage': uptime_pct,
        },
    }


@login_required
@require_GET
def api_statistics(request):
    """Return daily, weekly, and monthly presence statistics."""
    return JsonResponse(_build_statistics_payload())


# ---------------------------------------------------------------------------
# Web Application Views
# ---------------------------------------------------------------------------


@login_required
def dashboard_view(request):
    sys_settings = SystemSettings.get_solo()
    return render(
        request,
        'monitoring/dashboard.html',
        {
            'active_page': 'dashboard',
            'sys_settings': sys_settings,
        },
    )


@login_required
def events_view(request):
    sys_settings = SystemSettings.get_solo()
    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'delete':
            event = get_object_or_404(PresenceEvent, pk=request.POST.get('event_pk'))
            event.delete()
            messages.success(request, 'Event record deleted.')
            return redirect('events')
        elif action == 'clear_all':
            deleted_count, _ = PresenceEvent.objects.all().delete()
            messages.success(request, f'Cleared {deleted_count} event record(s).')
            return redirect('events')

    devices = Device.objects.all()
    return render(
        request,
        'monitoring/events.html',
        {
            'active_page': 'events',
            'sys_settings': sys_settings,
            'devices': devices,
        },
    )


@login_required
def devices_view(request):
    sys_settings = SystemSettings.get_solo()
    generated_token = None
    generated_device_id = None

    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'create':
            device_id = request.POST.get('device_id', '').strip()
            device_name = request.POST.get('device_name', '').strip()
            location = request.POST.get('location', '').strip()
            if not device_id or not device_name:
                messages.error(request, 'Device ID and Device Name are required.')
            elif Device.objects.filter(device_id=device_id).exists():
                messages.error(request, f'Device "{device_id}" already exists.')
            else:
                raw_token = secrets.token_urlsafe(24)
                device = Device(
                    device_id=device_id,
                    device_name=device_name,
                    location=location,
                )
                device.set_token(raw_token)
                device.save()
                generated_token = raw_token
                generated_device_id = device_id
                messages.success(
                    request,
                    f'Device "{device_name}" registered. Copy its API token now; it will not be shown again.',
                )
        elif action == 'update':
            device = get_object_or_404(Device, pk=request.POST.get('device_pk'))
            device_name = request.POST.get('device_name', '').strip()
            location = request.POST.get('location', '').strip()
            if not device_name:
                messages.error(request, 'Device Name cannot be empty.')
            else:
                device.device_name = device_name
                device.location = location
                device.save(update_fields=['device_name', 'location', 'updated_at'])
                messages.success(request, f'Updated device "{device.device_id}".')
        elif action == 'delete':
            device = get_object_or_404(Device, pk=request.POST.get('device_pk'))
            dev_id = device.device_id
            device.delete()
            messages.success(request, f'Deleted device "{dev_id}" and its associated logs.')
        elif action == 'rotate_token':
            device = get_object_or_404(Device, pk=request.POST.get('device_pk'))
            raw_token = secrets.token_urlsafe(24)
            device.set_token(raw_token)
            device.save(update_fields=['api_token_hash', 'updated_at'])
            generated_token = raw_token
            generated_device_id = device.device_id
            messages.success(
                request,
                f'API token rotated for "{device.device_id}". Update your ESP32 configuration.',
            )

    devices = _sync_device_online_states(sys_settings.heartbeat_timeout)
    serialized_devices = [
        {
            'pk': d.pk,
            **_serialize_device(d, sys_settings.heartbeat_timeout),
        }
        for d in devices
    ]

    return render(
        request,
        'monitoring/devices.html',
        {
            'active_page': 'devices',
            'sys_settings': sys_settings,
            'devices': serialized_devices,
            'generated_token': generated_token,
            'generated_device_id': generated_device_id,
        },
    )


@login_required
def notifications_view(request):
    sys_settings = SystemSettings.get_solo()
    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'delete':
            item = get_object_or_404(SmsNotification, pk=request.POST.get('notification_pk'))
            item.delete()
            messages.success(request, 'Notification record deleted.')
            return redirect('notifications')
        elif action == 'clear_all':
            deleted_count, _ = SmsNotification.objects.all().delete()
            messages.success(request, f'Cleared {deleted_count} notification record(s).')
            return redirect('notifications')

    qs = SmsNotification.objects.select_related('device', 'event').all()
    status_filter = request.GET.get('status', '').strip().upper()
    if status_filter in SmsNotification.SmsStatus.values:
        qs = qs.filter(status=status_filter)

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    return render(
        request,
        'monitoring/notifications.html',
        {
            'active_page': 'notifications',
            'sys_settings': sys_settings,
            'page_obj': page_obj,
            'status_filter': status_filter,
        },
    )


@login_required
def reports_view(request):
    sys_settings = SystemSettings.get_solo()
    stats = _build_statistics_payload()

    export_fmt = request.GET.get('export', '').lower()
    period = request.GET.get('period', 'daily').lower()
    if period not in ('daily', 'weekly', 'monthly'):
        period = 'daily'

    if export_fmt in ('excel', 'xlsx'):
        section = stats[period]
        rows = [
            [label, det, clr, det + clr]
            for label, det, clr in zip(
                section['labels'], section['detections'], section['clearances']
            )
        ]
        xlsx_bytes = build_xlsx_bytes(
            sheet_name=f'{period.title()} Report',
            headers=['Period', 'Detection Events', 'Clearance Events', 'Total Events'],
            rows=rows,
        )
        response = HttpResponse(
            xlsx_bytes,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="presence_report_{period}.xlsx"'
        return response

    if export_fmt == 'csv':
        section = stats[period]
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="presence_report_{period}.csv"'
        writer = csv.writer(response)
        writer.writerow(['Period', 'Detection Events', 'Clearance Events', 'Total Events'])
        for label, det, clr in zip(
            section['labels'], section['detections'], section['clearances']
        ):
            writer.writerow([label, det, clr, det + clr])
        return response

    return render(
        request,
        'monitoring/reports.html',
        {
            'active_page': 'reports',
            'sys_settings': sys_settings,
            'stats': stats,
            'stats_json': json.dumps(stats),
        },
    )


@login_required
def settings_view(request):
    sys_settings = SystemSettings.get_solo()

    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        if action == 'reset_data':
            PresenceEvent.objects.all().delete()
            SmsNotification.objects.all().delete()
            Device.objects.update(
                presence_status=Device.PresenceState.CLEAR,
                is_online=False,
                last_seen=None,
                connection_status='OFFLINE',
            )
            messages.success(request, 'All events, notifications, and device counters have been reset to zero.')
            return redirect('settings')

        system_name = request.POST.get('system_name', '').strip()
        recipient = request.POST.get('sms_recipient_number', '').strip()
        try:
            heartbeat_timeout = int(request.POST.get('heartbeat_timeout', 30))
            debounce_ms = int(request.POST.get('debounce_ms', 1500))
        except ValueError:
            messages.error(request, 'Heartbeat timeout and debounce must be valid integers.')
            return redirect('settings')

        if not system_name:
            messages.error(request, 'System name cannot be empty.')
            return redirect('settings')
        if not (10 <= heartbeat_timeout <= 3600):
            messages.error(request, 'Heartbeat timeout must be between 10 and 3600 seconds.')
            return redirect('settings')
        if not (100 <= debounce_ms <= 30000):
            messages.error(request, 'Debounce must be between 100 and 30000 ms.')
            return redirect('settings')

        # Normalize Philippine 09xxxxxxxxx format to +639xxxxxxxxx for SIM900A
        if recipient.startswith('09') and len(recipient) == 11 and recipient.isdigit():
            recipient = '+63' + recipient[1:]

        sys_settings.system_name = system_name
        sys_settings.sms_enabled = request.POST.get('sms_enabled') == 'on'
        sys_settings.sms_clearance_enabled = request.POST.get('sms_clearance_enabled') == 'on'
        sys_settings.sms_recipient_number = recipient or sys_settings.sms_recipient_number
        sys_settings.heartbeat_timeout = heartbeat_timeout
        sys_settings.debounce_ms = debounce_ms
        sys_settings.save()
        messages.success(request, 'System settings saved. ESP32 will sync on its next 10s heartbeat.')
        return redirect('settings')

    return render(
        request,
        'monitoring/settings.html',
        {
            'active_page': 'settings',
            'sys_settings': sys_settings,
        },
    )
