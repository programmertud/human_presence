# Human Presence Detection and Monitoring System
**ESP32 + HLK-LD2410C mmWave Radar + SIM900A GSM + Django Web Dashboard**

An academic Computer Engineering IoT monitoring system that detects human presence using 24 GHz mmWave radar, provides immediate local LED feedback, sends GSM SMS alerts on new presence events, and streams real-time status, heartbeats, and event history to a Django web application.

---

## 1. Project Overview

The system monitors a target area for human presence (both moving and stationary) using the **HLK-LD2410C** mmWave radar sensor connected to an **ESP32 (30-pin Type-C)** microcontroller. When a person enters or leaves the monitored area:

1. **Local Indication:** Red and Green LEDs immediately reflect `DETECTED` (Red ON, Green OFF) or `CLEAR` (Red OFF, Green ON) states—even if Wi-Fi is offline.
2. **SMS Alerting:** On a new `CLEAR -> DETECTED` transition, the **SIM900A** GSM module sends one SMS alert to the configured recipient without spamming while the person remains in the room.
3. **Cloud/Server Telemetry:** The ESP32 transmits presence transitions (`POST /api/presence/`) and periodic 10-second heartbeats (`POST /api/heartbeat/`) to a **Django** backend over Wi-Fi.
4. **Resilient Queuing:** If Wi-Fi disconnects, events are queued in ESP32 NVS flash (`Preferences`) with unique `event_id`s and retried automatically upon reconnection without creating duplicate database records.

---

## 2. System Architecture

```text
+-----------------------+        Digital OUT (GPIO 27)        +------------------------+
|  HLK-LD2410C mmWave   | ----------------------------------> |                        |
|  Presence Radar (5V)  |                                     |     ESP32 (30-pin)     |
+-----------------------+                                     |                        |
                                                              |  GPIO 25 -> Red LED    |
+-----------------------+    UART2 RX=16 / TX=17 (9600 bps)   |  GPIO 26 -> Green LED  |
|  SIM900A GSM Module   | <---------------------------------> |                        |
|  (External 5V/2A PSU) |                                     |  Wi-Fi HTTP REST + NTP |
+-----------------------+                                     +-----------+------------+
                                                                          |
                                                          HTTPS / HTTP (X-Device-Token)
                                                                          v
+-----------------------+        AJAX Polling (3s/5s)         +------------------------+
|   Web Browser UI      | <---------------------------------> |   Django Backend       |
|  Bootstrap 5 + Chart  |                                     |   SQLite / ORM / APIs  |
+-----------------------+                                     +------------------------+
```

---

## 3. Hardware Component List

| Qty | Component | Notes |
|---|---|---|
| 1 | ESP32 Type-C Development Board (30-pin) | Main microcontroller (3.3V logic) |
| 1 | HLK-LD2410C mmWave Human Presence Sensor | 24 GHz radar, digital `OUT` pin |
| 1 | SIM900A GSM/GPRS Module | Requires active 2G-compatible SIM card |
| 1 | Red LED (5mm) | Presence detected indicator |
| 1 | Green LED (5mm) | Area clear indicator |
| 2 | 220-ohm Resistors | Current-limiting resistors for LEDs |
| 1 | External Power Supply for SIM900A | Capable of 2A peak current bursts |
| 1 | Breadboard & Jumper Wires | Common ground required across all modules |
| Opt | Logic Level Shifter (3.3V <-> 5V) | Recommended if SIM900A UART runs at 5V |

---

## 4. Hardware Wiring Connections

### Pin-Connection Table

| Component Pin | ESP32 Pin | Notes |
|---|---|---|
| LD2410C `VCC` | `5V / VIN` (or external 5V) | Typical 5V operating voltage |
| LD2410C `GND` | `GND` | Common ground |
| LD2410C `OUT` | `GPIO 27` | 3.3V digital presence output (`HIGH` = present) |
| SIM900A `TXD` | `GPIO 16` (`RX2`) | ESP32 receives from SIM900A |
| SIM900A `RXD` | `GPIO 17` (`TX2`) | ESP32 transmits to SIM900A (check 3.3V compatibility) |
| SIM900A `GND` | `GND` | Common ground with ESP32 and external PSU |
| SIM900A `VCC` | External 5V/2A PSU | **Do NOT power from ESP32 3.3V pin** |
| Red LED Anode (+) | `GPIO 25` via 220-ohm resistor | Cathode (-) to `GND` |
| Green LED Anode (+) | `GPIO 26` via 220-ohm resistor | Cathode (-) to `GND` |

### Power & Safety Notes
- A bare SIM900A modem draws up to **2A current bursts** during GSM transmission. Always use a dedicated external power supply rated for at least 2A.
- Connect the `GND` of the ESP32, HLK-LD2410C, SIM900A, and external power supply together.
- Verify your SIM900A carrier board's UART logic level; if it outputs 5V on `TXD`, use a voltage divider or bidirectional logic level shifter before `GPIO 16`.

---

## 5. PlatformIO Installation

1. Install **Visual Studio Code**.
2. Open the Extensions view (`Ctrl+Shift+X`) and install **PlatformIO IDE**.
3. Wait for PlatformIO Core to finish initializing, then restart VS Code.

---

## 6. ESP32 Firmware Setup

1. Open the `HumanPresenceDetection/` folder in VS Code (PlatformIO).
2. Copy `include/secrets.h.example` to `include/secrets.h` (already created with placeholders) and update:
   - `WIFI_SSID` and `WIFI_PASSWORD`
   - `BACKEND_BASE_URL` (e.g., `http://192.168.1.100:8000` on local LAN)
   - `DEVICE_ID` (e.g., `ESP32-PRESENCE-01`)
   - `DEVICE_API_TOKEN` (must match the token configured in Django)
   - `SMS_RECIPIENT_NUM` (e.g., `+639171234567`)
3. Review `include/config.h` if you want to adjust `RADAR_DEBOUNCE_MS` (`1500` ms) or `ENABLE_CLEARANCE_SMS` (`false`).

---

## 7. Django Installation

```bash
cd human_presence_backend
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# Linux / macOS:
# source venv/bin/activate

pip install -r requirements.txt
```

---

## 8. Database Migration Commands

```bash
cd human_presence_backend
python manage.py makemigrations monitoring
python manage.py migrate
python manage.py createsuperuser
```

---

## 9. Environment Configuration

Copy `.env.example` to `.env` inside `human_presence_backend/`:

```bash
cp .env.example .env
```

Edit `.env` with a strong `DJANGO_SECRET_KEY`, your `DJANGO_ALLOWED_HOSTS` (include your server's LAN IP so the ESP32 can reach it, e.g., `127.0.0.1,localhost,192.168.1.100`), and `DEVICE_API_TOKENS` (or register devices directly in the web UI under **Devices**).

---

## 10. Running the Backend

For local LAN testing with an ESP32 on the same Wi-Fi network, bind to `0.0.0.0:8000`:

```bash
cd human_presence_backend
python manage.py runserver 0.0.0.0:8000
```

---

## 11. Uploading Firmware to ESP32

1. Connect the ESP32 Type-C board to your computer via USB.
2. In VS Code PlatformIO, click **Build** (`✓`) to verify compilation (`ArduinoJson` will be downloaded automatically).
3. Click **Upload** (`→`) to flash the firmware.
4. Open **Serial Monitor** (`115200` baud) to observe radar, GSM, Wi-Fi, and HTTP logs.

---

## 12. Accessing the Dashboard

1. Open a browser and navigate to `http://127.0.0.1:8000/` (or `http://<server-ip>:8000/`).
2. Sign in with the superuser account created in Step 8.
3. Navigate to **Devices** to register your ESP32 and copy its generated API token (if not using `DEVICE_API_TOKENS` in `.env`).

---

## 13. API Documentation

All device endpoints authenticate using `X-Device-ID` and `X-Device-Token` (or `Authorization: Bearer <token>`).

| Endpoint | Method | Auth | Description |
|---|---|---|---|
| `/api/presence/` | `POST` | Device Token | Records `DETECTED` or `CLEAR` transitions; prevents duplicate `event_id`s |
| `/api/heartbeat/` | `POST` | Device Token | Updates `last_seen`, `is_online`, and `wifi_rssi` every 10s |
| `/api/notifications/` | `POST` | Device Token | Logs SMS submission/delivery/failure status |
| `/api/dashboard/` | `GET` | Web Session | Returns live device state, latest events, and today's counts |
| `/api/events/` | `GET` | Web Session | Paginated event history (`q`, `event_type`, `device_id`, `start_date`, `end_date`, `format=csv`) |
| `/api/statistics/` | `GET` | Web Session | Daily, weekly, and monthly Chart.js datasets and uptime summary |

### Timestamp Accuracy & Wi-Fi Outages
- The project is configured for `Asia/Manila` (`UTC+8`).
- Each event stores both `detected_at` (ESP32 NTP-synced timestamp) and `received_at` (Django server timestamp).
- **During Wi-Fi outages:** If the ESP32 has already synced NTP before disconnecting, its internal RTC continues tracking `detected_at`; otherwise `detected_at` is omitted and Django records `received_at` when the queued event is flushed.

---

## 14. Troubleshooting Guide

- **SIM900A not responding (`AT` fails):** Verify external 5V/2A power supply, common `GND`, and swap check `TXD`/`RXD` (`GPIO 16` <-> `TXD`, `GPIO 17` <-> `RXD`).
- **SIM900A `+CREG` not registered:** Check SIM card insertion, PIN lock (disable SIM PIN), and 2G GSM network coverage.
- **ESP32 HTTP `-1` or `400/403`:** Ensure `BACKEND_BASE_URL` uses your PC's LAN IP (not `127.0.0.1`), `DJANGO_ALLOWED_HOSTS` includes that IP, Windows Firewall allows port `8000`, and `DEVICE_API_TOKEN` matches.
- **SMS Submission vs Delivery:** `+CMGS:` confirms the carrier SMSC accepted the message (`SUBMITTED`), not final handset delivery (`DELIVERED`).

---

## 15. Deployment & Hardware Verification

### Production Deployment
- Set `DJANGO_DEBUG=False` and configure a strong `DJANGO_SECRET_KEY` in `.env`.
- Serve Django behind **Nginx + Gunicorn/Waitress** with **HTTPS (TLS)** enabled (`DJANGO_SECURE_SSL_REDIRECT=True`, `DJANGO_SESSION_COOKIE_SECURE=True`, `DJANGO_CSRF_COOKIE_SECURE=True`).
- Back up `db.sqlite3` regularly (or migrate to PostgreSQL) using scheduled snapshots.

### Hardware Verification Checklist (Requires Physical Hardware)
- [ ] Verify LD2410C `OUT` triggers `GPIO 27` (`HIGH` on presence, `LOW` on clear)
- [ ] Verify Red LED (`GPIO 25`) and Green LED (`GPIO 26`) invert correctly on transitions
- [ ] Verify SIM900A sends one SMS per new detection event
- [ ] Verify Wi-Fi disconnection queues events in NVS and flushes without duplicates upon reconnect
