import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Device, PresenceEvent, SmsNotification, SystemSettings


class MonitoringApiAndWebTests(TestCase):
    def setUp(self):
        self.raw_token = 'test-device-secret-token-123'
        self.device = Device(
            device_id='ESP32-TEST-01',
            device_name='Test Entrance Node',
            location='Main Door',
        )
        self.device.set_token(self.raw_token)
        self.device.save()

        self.user = User.objects.create_user(
            username='admin',
            password='strongpassword123',
        )

    def _auth_headers(self, token=None, device_id=None):
        return {
            'HTTP_X_DEVICE_ID': device_id or self.device.device_id,
            'HTTP_X_DEVICE_TOKEN': token if token is not None else self.raw_token,
        }

    def test_presence_requires_valid_token(self):
        res_missing = self.client.post(
            reverse('api_presence'),
            data=json.dumps({'device_id': self.device.device_id, 'event_id': 'E1', 'event_type': 'DETECTED'}),
            content_type='application/json',
        )
        self.assertEqual(res_missing.status_code, 401)

        res_bad = self.client.post(
            reverse('api_presence'),
            data=json.dumps({'device_id': self.device.device_id, 'event_id': 'E1', 'event_type': 'DETECTED'}),
            content_type='application/json',
            **self._auth_headers(token='wrong-token'),
        )
        self.assertEqual(res_bad.status_code, 403)

    def test_presence_detection_clearance_and_duplicate_prevention(self):
        payload = {
            'device_id': self.device.device_id,
            'event_id': 'EVT-001',
            'event_type': 'DETECTED',
            'presence_status': True,
            'detected_at': '2026-11-28T20:00:00+08:00',
            'wifi_rssi': -55,
            'sms_status': 'SUBMITTED',
            'sms_recipient': '+639171234567',
            'sms_message': 'ALERT: Human presence detected in the monitored area.',
        }
        res = self.client.post(
            reverse('api_presence'),
            data=json.dumps(payload),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(res.status_code, 201)
        self.device.refresh_from_db()
        self.assertEqual(self.device.presence_status, Device.PresenceState.DETECTED)
        self.assertTrue(self.device.is_online)
        self.assertEqual(PresenceEvent.objects.count(), 1)
        self.assertEqual(SmsNotification.objects.count(), 1)

        # Retry same event_id -> duplicate_ignored, no second row
        res_dup = self.client.post(
            reverse('api_presence'),
            data=json.dumps(payload),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(res_dup.status_code, 200)
        self.assertEqual(res_dup.json()['status'], 'duplicate_ignored')
        self.assertEqual(PresenceEvent.objects.count(), 1)

        # Clearance transition
        clear_payload = {
            'device_id': self.device.device_id,
            'event_id': 'EVT-002',
            'event_type': 'CLEAR',
            'presence_status': False,
            'detected_at': '2026-11-28T20:05:00+08:00',
        }
        res_clr = self.client.post(
            reverse('api_presence'),
            data=json.dumps(clear_payload),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(res_clr.status_code, 201)
        self.device.refresh_from_db()
        self.assertEqual(self.device.presence_status, Device.PresenceState.CLEAR)
        self.assertEqual(PresenceEvent.objects.count(), 2)

    def test_heartbeat_updates_online_without_creating_events(self):
        res = self.client.post(
            reverse('api_heartbeat'),
            data=json.dumps({'device_id': self.device.device_id, 'wifi_rssi': -61}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(res.status_code, 200)
        self.device.refresh_from_db()
        self.assertTrue(self.device.is_online)
        self.assertEqual(self.device.wifi_rssi, -61)
        self.assertEqual(PresenceEvent.objects.count(), 0)

        # Simulate timeout exceeded
        settings_obj = SystemSettings.get_solo()
        self.device.last_seen = timezone.now() - timedelta(seconds=settings_obj.heartbeat_timeout + 15)
        self.device.save()
        self.assertFalse(self.device.effective_is_online(settings_obj.heartbeat_timeout))

    def test_web_pages_and_dashboard_apis(self):
        self.client.force_login(self.user)

        for route_name in ('dashboard', 'events', 'devices', 'notifications', 'reports', 'settings'):
            res = self.client.get(reverse(route_name))
            self.assertEqual(res.status_code, 200, f'Failed loading {route_name}')

        dash_res = self.client.get(reverse('api_dashboard'))
        self.assertEqual(dash_res.status_code, 200)
        self.assertIn('today_detection_count', dash_res.json())

        stats_res = self.client.get(reverse('api_statistics'))
        self.assertEqual(stats_res.status_code, 200)
        self.assertIn('daily', stats_res.json())

        csv_res = self.client.get(reverse('api_events') + '?format=csv')
        self.assertEqual(csv_res.status_code, 200)
        self.assertEqual(csv_res['Content-Type'], 'text/csv')

        excel_res = self.client.get(reverse('reports') + '?export=excel&period=daily')
        self.assertEqual(excel_res.status_code, 200)
        self.assertEqual(
            excel_res['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        self.assertTrue(excel_res.content.startswith(b'PK'))
