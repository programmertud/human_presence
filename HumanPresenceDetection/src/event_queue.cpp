#include "event_queue.h"
#include <ArduinoJson.h>

static const char* NVS_NAMESPACE = "presence_q";
static const char* NVS_KEY_DATA = "queue_json";

void EventQueue::begin() {
    loadFromNvs();
    Serial.printf("[Queue] Loaded %u pending event(s) from NVS.\n", static_cast<unsigned>(_count));
}

bool EventQueue::enqueue(const PendingEvent& ev) {
    if (_count >= MAX_PENDING_EVENTS) {
        // Drop oldest to preserve newest transitions if offline for extended periods
        _head = (_head + 1) % MAX_PENDING_EVENTS;
        _count--;
        Serial.println("[Queue] Full: dropped oldest pending event.");
    }
    _items[_tail] = ev;
    _tail = (_tail + 1) % MAX_PENDING_EVENTS;
    _count++;
    saveToNvs();
    return true;
}

bool EventQueue::peek(PendingEvent& out) const {
    if (_count == 0) {
        return false;
    }
    out = _items[_head];
    return true;
}

bool EventQueue::pop() {
    if (_count == 0) {
        return false;
    }
    _items[_head] = PendingEvent{};
    _head = (_head + 1) % MAX_PENDING_EVENTS;
    _count--;
    saveToNvs();
    return true;
}

size_t EventQueue::size() const {
    return _count;
}

bool EventQueue::isEmpty() const {
    return _count == 0;
}

void EventQueue::saveToNvs() {
    JsonDocument doc;
    JsonArray arr = doc.to<JsonArray>();

    for (size_t i = 0; i < _count; ++i) {
        size_t idx = (_head + i) % MAX_PENDING_EVENTS;
        const PendingEvent& ev = _items[idx];
        JsonObject obj = arr.add<JsonObject>();
        obj["id"] = ev.eventId;
        obj["type"] = ev.eventType;
        obj["pres"] = ev.presenceStatus;
        obj["ts"] = ev.detectedAtIso;
        obj["rssi"] = ev.wifiRssi;
        obj["sms_st"] = ev.smsStatus;
        obj["sms_rc"] = ev.smsRecipient;
        obj["sms_msg"] = ev.smsMessage;
        obj["sms_dt"] = ev.smsDetail;
    }

    String serialized;
    serializeJson(doc, serialized);

    Preferences prefs;
    if (prefs.begin(NVS_NAMESPACE, false)) {
        prefs.putString(NVS_KEY_DATA, serialized);
        prefs.end();
    }
}

void EventQueue::loadFromNvs() {
    Preferences prefs;
    if (!prefs.begin(NVS_NAMESPACE, true)) {
        return;
    }
    String serialized = prefs.getString(NVS_KEY_DATA, "[]");
    prefs.end();

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, serialized);
    if (err || !doc.is<JsonArray>()) {
        return;
    }

    _head = 0;
    _tail = 0;
    _count = 0;

    for (JsonObject obj : doc.as<JsonArray>()) {
        if (_count >= MAX_PENDING_EVENTS) {
            break;
        }
        PendingEvent ev;
        ev.eventId = obj["id"] | "";
        ev.eventType = obj["type"] | "";
        ev.presenceStatus = obj["pres"] | false;
        ev.detectedAtIso = obj["ts"] | "";
        ev.wifiRssi = obj["rssi"] | 0;
        ev.smsStatus = obj["sms_st"] | "";
        ev.smsRecipient = obj["sms_rc"] | "";
        ev.smsMessage = obj["sms_msg"] | "";
        ev.smsDetail = obj["sms_dt"] | "";
        if (ev.eventId.length() > 0 && ev.eventType.length() > 0) {
            _items[_tail] = ev;
            _tail = (_tail + 1) % MAX_PENDING_EVENTS;
            _count++;
        }
    }
}
