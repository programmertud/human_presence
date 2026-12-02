import os
import secrets
from typing import Optional, Tuple

from django.http import JsonResponse

from .models import Device


def _parse_env_tokens() -> dict[str, str]:
    """Parse DEVICE_API_TOKENS env var formatted as 'id1:tok1,id2:tok2'."""
    raw = os.environ.get('DEVICE_API_TOKENS', '')
    tokens: dict[str, str] = {}
    for entry in raw.split(','):
        entry = entry.strip()
        if ':' not in entry:
            continue
        dev_id, tok = entry.split(':', 1)
        dev_id = dev_id.strip()
        tok = tok.strip()
        if dev_id and tok:
            tokens[dev_id] = tok
    return tokens


def extract_bearer_or_header_token(request) -> str:
    """Extract device token from X-Device-Token or Authorization: Bearer <token>."""
    header_token = request.headers.get('X-Device-Token', '').strip()
    if header_token:
        return header_token
    auth_header = request.headers.get('Authorization', '').strip()
    if auth_header.lower().startswith('bearer '):
        return auth_header[7:].strip()
    return ''


def authenticate_device_request(
    request,
    payload: dict,
) -> Tuple[Optional[Device], Optional[JsonResponse]]:
    """
    Validate device_id and API token from an incoming ESP32 request.
    Checks the hashed token stored on the Device record first, then falls back
    to DEVICE_API_TOKENS from environment variables.
    """
    device_id = (
        request.headers.get('X-Device-ID', '').strip()
        or str(payload.get('device_id', '')).strip()
    )
    token = extract_bearer_or_header_token(request)

    if not device_id or not token:
        return None, JsonResponse(
            {'error': 'Missing device_id or authentication token.'},
            status=401,
        )

    device = Device.objects.filter(device_id=device_id).first()
    if device and device.api_token_hash:
        if device.verify_token(token):
            return device, None
        return None, JsonResponse({'error': 'Invalid device token.'}, status=403)

    env_tokens = _parse_env_tokens()
    expected_token = env_tokens.get(device_id)
    if expected_token and secrets.compare_digest(expected_token, token):
        if device is None:
            device = Device.objects.create(
                device_id=device_id,
                device_name=str(payload.get('device_name', device_id))[:120],
                location=str(payload.get('location', 'Monitored Area'))[:160],
            )
            device.set_token(token)
            device.save(update_fields=['api_token_hash'])
        return device, None

    return None, JsonResponse({'error': 'Unauthorized device.'}, status=403)
