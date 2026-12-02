#ifndef EVENT_QUEUE_H
#define EVENT_QUEUE_H

#include <Arduino.h>
#include <Preferences.h>
#include "config.h"

struct PendingEvent {
    String eventId;
    String eventType;       // "DETECTED" or "CLEAR"
    bool presenceStatus;
    String detectedAtIso;   // Empty if NTP not yet synced
    int wifiRssi;
    String smsStatus;       // "SUBMITTED", "FAILED", or ""
    String smsRecipient;
    String smsMessage;
    String smsDetail;
};

class EventQueue {
public:
    void begin();
    bool enqueue(const PendingEvent& ev);
    bool peek(PendingEvent& out) const;
    bool pop();
    size_t size() const;
    bool isEmpty() const;

private:
    PendingEvent _items[MAX_PENDING_EVENTS];
    size_t _head = 0;
    size_t _tail = 0;
    size_t _count = 0;

    void saveToNvs();
    void loadFromNvs();
};

#endif // EVENT_QUEUE_H
