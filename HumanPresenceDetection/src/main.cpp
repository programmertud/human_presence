#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <WiFi.h>
#include <time.h>

#include "config.h"
#include "event_queue.h"
#include "gsm_sim900a.h"
#include "secrets.h"

// ============================================================================
// Global State & Subsystems
// ============================================================================
HardwareSerial sim900Serial(2);
Sim900aClient gsm(sim900Serial, PIN_SIM900_RX, PIN_SIM900_TX, SIM900_BAUD);
EventQueue eventQueue;

enum class PresenceState {
    CLEAR,
    DETECTED
};

PresenceState confirmedState = PresenceState::CLEAR;
bool lastRawReading = false;
uint32_t lastRawChangeMs = 0;

uint32_t bootCounter = 0;
uint32_t eventSequence = 0;
bool ntpConfigured = false;

uint32_t lastHeartbeatMs = 0;
uint32_t lastWifiCheckMs = 0;
uint32_t lastQueueFlushMs = 0;
bool initialHeartbeatSent = false;

String activeSmsRecipient = SMS_RECIPIENT_NUM;
bool activeDetectionSmsEnabled = ENABLE_DETECTION_SMS;
bool activeClearanceSmsEnabled = ENABLE_CLEARANCE_SMS;

// ============================================================================
// Helper Functions
// ============================================================================
void updateIndicatorLeds(PresenceState state) {
    if (state == PresenceState::DETECTED) {
        digitalWrite(PIN_LED_RED, HIGH);
        digitalWrite(PIN_LED_GREEN, LOW);
    } else {
        digitalWrite(PIN_LED_RED, LOW);
        digitalWrite(PIN_LED_GREEN, HIGH);
    }
}

void beepBuzzer(uint8_t count = 3, uint16_t onMs = 150, uint16_t offMs = 100) {
    for (uint8_t i = 0; i < count; ++i) {
        if (BUZZER_IS_PASSIVE) {
            tone(PIN_BUZZER, BUZZER_TONE_HZ);
            delay(onMs);
            noTone(PIN_BUZZER);
        } else {
            digitalWrite(PIN_BUZZER, HIGH);
            delay(onMs);
            digitalWrite(PIN_BUZZER, LOW);
        }
        if (i + 1 < count) {
            delay(offMs);
        }
    }
}

uint32_t incrementBootCounter() {
    Preferences prefs;
    uint32_t count = 1;
    if (prefs.begin("sys_meta", false)) {
        count = prefs.getUInt("boot_cnt", 0) + 1;
        prefs.putUInt("boot_cnt", count);
        prefs.end();
    }
    return count;
}

String getIsoTimestampOrEmpty() {
    struct tm timeinfo;
    if (!getLocalTime(&timeinfo, 10)) {
        return "";
    }
    if (timeinfo.tm_year + 1900 < 2024) {
        return "";
    }
    char buf[32];
    strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%S+08:00", &timeinfo);
    return String(buf);
}

String generateUniqueEventId() {
    eventSequence++;
    time_t now = time(nullptr);
    if (now >= 1700000000) {
        return String(DEVICE_ID) + "-" + String(static_cast<unsigned long>(now)) + "-" + String(eventSequence);
    }
    return String(DEVICE_ID) + "-B" + String(bootCounter) + "-" + String(eventSequence);
}

void ensureWifiConnectedNonBlocking() {
    if (WiFi.status() == WL_CONNECTED) {
        if (!ntpConfigured) {
            configTime(NTP_GMT_OFFSET_SEC, NTP_DAYLIGHT_OFFSET_SEC, NTP_SERVER_PRIMARY, NTP_SERVER_SECONDARY);
            ntpConfigured = true;
            Serial.println("[NTP] Time synchronization requested (Asia/Manila UTC+8).");
        }
        return;
    }

    uint32_t now = millis();
    if (now - lastWifiCheckMs >= WIFI_RECONNECT_MS) {
        lastWifiCheckMs = now;
        Serial.println("[WiFi] Disconnected. Attempting reconnect...");
        WiFi.disconnect(false);
        WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
}

bool postJsonToBackend(const char* endpointPath, const String& jsonBody, int& httpCodeOut, String* responseOut = nullptr) {
    if (WiFi.status() != WL_CONNECTED) {
        httpCodeOut = -1;
        return false;
    }

    HTTPClient http;
    String url = String(BACKEND_BASE_URL) + endpointPath;
    http.setTimeout(HTTP_TIMEOUT_MS);

    if (!http.begin(url)) {
        httpCodeOut = -2;
        return false;
    }

    http.addHeader("Content-Type", "application/json");
    http.addHeader("X-Device-ID", DEVICE_ID);
    http.addHeader("X-Device-Token", DEVICE_API_TOKEN);

    httpCodeOut = http.POST(jsonBody);
    String responseBody = http.getString();
    http.end();

    if (responseOut) {
        *responseOut = responseBody;
    }

    if (httpCodeOut >= 200 && httpCodeOut < 300) {
        return true;
    }

    Serial.printf("[HTTP] POST %s failed (code=%d): %s\n", endpointPath, httpCodeOut, responseBody.c_str());
    return false;
}

void sendHeartbeat() {
    if (WiFi.status() != WL_CONNECTED) {
        return;
    }

    JsonDocument doc;
    doc["device_id"] = DEVICE_ID;
    doc["presence_status"] = (confirmedState == PresenceState::DETECTED);
    doc["wifi_rssi"] = WiFi.RSSI();
    doc["connection_status"] = "ONLINE";
    doc["queued_events"] = eventQueue.size();

    String payload;
    serializeJson(doc, payload);

    int httpCode = 0;
    String responseBody;
    if (postJsonToBackend("/api/heartbeat/", payload, httpCode, &responseBody)) {
        Serial.printf("[Heartbeat] OK (RSSI=%d dBm)\n", WiFi.RSSI());

        JsonDocument respDoc;
        if (!deserializeJson(respDoc, responseBody)) {
            const char* serverRecipient = respDoc["sms_recipient_number"] | "";
            if (strlen(serverRecipient) >= 7 && activeSmsRecipient != String(serverRecipient)) {
                activeSmsRecipient = String(serverRecipient);
                Preferences prefs;
                if (prefs.begin("sys_meta", false)) {
                    prefs.putString("sms_num", activeSmsRecipient);
                    prefs.end();
                }
                Serial.printf("[Config] Synced SMS recipient from server: %s\n", activeSmsRecipient.c_str());
            }
            if (!respDoc["sms_enabled"].isNull()) {
                activeDetectionSmsEnabled = respDoc["sms_enabled"];
            }
            if (!respDoc["sms_clearance_enabled"].isNull()) {
                activeClearanceSmsEnabled = respDoc["sms_clearance_enabled"];
            }
        }
    }
}

void flushPendingEvents() {
    if (WiFi.status() != WL_CONNECTED || eventQueue.isEmpty()) {
        return;
    }

    PendingEvent ev;
    if (!eventQueue.peek(ev)) {
        return;
    }

    JsonDocument doc;
    doc["device_id"] = DEVICE_ID;
    doc["event_id"] = ev.eventId;
    doc["event_type"] = ev.eventType;
    doc["presence_status"] = ev.presenceStatus;
    if (ev.detectedAtIso.length() > 0) {
        doc["detected_at"] = ev.detectedAtIso;
    }
    doc["wifi_rssi"] = ev.wifiRssi;
    doc["connection_status"] = "ONLINE";
    if (ev.smsStatus.length() > 0) {
        doc["sms_status"] = ev.smsStatus;
        doc["sms_recipient"] = ev.smsRecipient;
        doc["sms_message"] = ev.smsMessage;
        doc["sms_detail"] = ev.smsDetail;
    }

    String payload;
    serializeJson(doc, payload);

    int httpCode = 0;
    bool ok = postJsonToBackend("/api/presence/", payload, httpCode);
    if (ok || httpCode == 400) {
        // 200 (duplicate_ignored) or 201 (recorded) -> safely remove from queue.
        // 400 indicates malformed payload that will never succeed on retry.
        Serial.printf("[Queue] Transmitted event %s (HTTP %d). Remaining: %u\n",
                      ev.eventId.c_str(), httpCode, static_cast<unsigned>(eventQueue.size() - 1));
        eventQueue.pop();
    }
}

void handlePresenceTransition(PresenceState newState) {
    confirmedState = newState;
    updateIndicatorLeds(confirmedState);

    PendingEvent ev;
    ev.eventId = generateUniqueEventId();
    ev.eventType = (newState == PresenceState::DETECTED) ? "DETECTED" : "CLEAR";
    ev.presenceStatus = (newState == PresenceState::DETECTED);
    ev.detectedAtIso = getIsoTimestampOrEmpty();
    ev.wifiRssi = (WiFi.status() == WL_CONNECTED) ? WiFi.RSSI() : 0;

    Serial.printf("[Radar] State transition -> %s (event_id=%s)\n",
                  ev.eventType.c_str(), ev.eventId.c_str());

    if (newState == PresenceState::DETECTED) {
        beepBuzzer(3, 150, 100);
    }

    if (newState == PresenceState::DETECTED && activeDetectionSmsEnabled) {
        String smsDetail;
        SmsSendResult res = gsm.sendSms(activeSmsRecipient.c_str(), SMS_DETECTION_TEXT, smsDetail);
        ev.smsStatus = Sim900aClient::resultToStatusString(res);
        ev.smsRecipient = activeSmsRecipient;
        ev.smsMessage = SMS_DETECTION_TEXT;
        ev.smsDetail = smsDetail;
        Serial.printf("[GSM] Detection SMS %s: %s\n", ev.smsStatus.c_str(), smsDetail.c_str());
    } else if (newState == PresenceState::CLEAR && activeClearanceSmsEnabled) {
        String smsDetail;
        SmsSendResult res = gsm.sendSms(activeSmsRecipient.c_str(), SMS_CLEARANCE_TEXT, smsDetail);
        ev.smsStatus = Sim900aClient::resultToStatusString(res);
        ev.smsRecipient = activeSmsRecipient;
        ev.smsMessage = SMS_CLEARANCE_TEXT;
        ev.smsDetail = smsDetail;
        Serial.printf("[GSM] Clearance SMS %s: %s\n", ev.smsStatus.c_str(), smsDetail.c_str());
    }

    eventQueue.enqueue(ev);
    flushPendingEvents();
}

// ============================================================================
// Arduino Setup & Main Loop
// ============================================================================
void setup() {
    Serial.begin(SERIAL_DEBUG_BAUD);
    delay(300);
    Serial.println("\n=== Human Presence Detection System Starting ===");

    pinMode(PIN_RADAR_OUT, INPUT_PULLDOWN);
    pinMode(PIN_LED_RED, OUTPUT);
    pinMode(PIN_LED_GREEN, OUTPUT);
    pinMode(PIN_BUZZER, OUTPUT);
    digitalWrite(PIN_BUZZER, LOW);

    bootCounter = incrementBootCounter();
    {
        Preferences prefs;
        if (prefs.begin("sys_meta", true)) {
            String savedNum = prefs.getString("sms_num", "");
            if (savedNum.length() >= 7) {
                activeSmsRecipient = savedNum;
            }
            prefs.end();
        }
    }
    eventQueue.begin();

    // Initialize LEDs according to initial sensor reading
    bool initialRaw = (digitalRead(PIN_RADAR_OUT) == HIGH);
    confirmedState = initialRaw ? PresenceState::DETECTED : PresenceState::CLEAR;
    lastRawReading = initialRaw;
    lastRawChangeMs = millis();
    updateIndicatorLeds(confirmedState);

    // Initialize GSM SIM900A
    gsm.begin();

    // Connect Wi-Fi (non-blocking)
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    lastWifiCheckMs = millis();

    Serial.printf("[System] Device ID: %s | Initial state: %s\n",
                  DEVICE_ID,
                  confirmedState == PresenceState::DETECTED ? "DETECTED" : "CLEAR");
}

void loop() {
    uint32_t now = millis();

    // 1. Read LD2410C OUT signal with non-blocking debounce
    bool rawReading = (digitalRead(PIN_RADAR_OUT) == HIGH);
    if (rawReading != lastRawReading) {
        lastRawReading = rawReading;
        lastRawChangeMs = now;
        Serial.printf("[Radar] Raw OUT changed -> %s\n", rawReading ? "HIGH" : "LOW");
    } else if (now - lastRawChangeMs >= RADAR_DEBOUNCE_MS) {
        PresenceState targetState = rawReading ? PresenceState::DETECTED : PresenceState::CLEAR;
        if (targetState != confirmedState) {
            handlePresenceTransition(targetState);
        }
    }

    // 2. Maintain Wi-Fi & NTP sync without blocking radar detection
    ensureWifiConnectedNonBlocking();

    // 3. Flush queued events if Wi-Fi is available
    if (!eventQueue.isEmpty() && (now - lastQueueFlushMs >= QUEUE_RETRY_INTERVAL_MS)) {
        lastQueueFlushMs = now;
        flushPendingEvents();
    }

    // 4. Send initial sync heartbeat on Wi-Fi connect, then every 10s
    if (WiFi.status() == WL_CONNECTED && (!initialHeartbeatSent || (now - lastHeartbeatMs >= HEARTBEAT_INTERVAL_MS))) {
        lastHeartbeatMs = now;
        initialHeartbeatSent = true;
        sendHeartbeat();
    }

    delay(25);
}
