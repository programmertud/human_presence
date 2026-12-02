#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>

// ============================================================================
// Hardware GPIO Assignments (ESP32-S3 DevKitC-1)
// Avoids SPI Flash/PSRAM pins (GPIO 26-37), USB (19-20), and strapping pins.
// ============================================================================
constexpr uint8_t PIN_RADAR_OUT = 4;    // HLK-LD2410C digital OUT pin
constexpr uint8_t PIN_SIM900_RX = 16;   // ESP32-S3 RX2 <- SIM900A 3V3TX
constexpr uint8_t PIN_SIM900_TX = 17;   // ESP32-S3 TX2 -> SIM900A 3V3RX
constexpr uint8_t PIN_LED_RED   = 5;    // Red LED (with 220-ohm resistor)
constexpr uint8_t PIN_LED_GREEN = 6;    // Green LED (with 220-ohm resistor)
constexpr uint8_t PIN_BUZZER    = 7;    // Active (or passive) buzzer (+) pin

// Set to true if using a passive piezo buzzer; false for a standard active DC buzzer
constexpr bool BUZZER_IS_PASSIVE = false;
constexpr uint16_t BUZZER_TONE_HZ = 2000;

// ============================================================================
// UART & Timing Configuration
// ============================================================================
constexpr uint32_t SERIAL_DEBUG_BAUD         = 115200;
constexpr uint32_t SIM900_BAUD               = 9600;
constexpr uint32_t RADAR_DEBOUNCE_MS         = 1500;   // Debounce window for OUT transitions
constexpr uint32_t HEARTBEAT_INTERVAL_MS     = 10000;  // 10 seconds
constexpr uint32_t WIFI_RECONNECT_MS         = 10000;  // 10 seconds between reconnect attempts
constexpr uint32_t QUEUE_RETRY_INTERVAL_MS   = 5000;   // 5 seconds between HTTP queue retries
constexpr uint32_t HTTP_TIMEOUT_MS           = 5000;

// ============================================================================
// NTP Timezone Configuration (Asia/Manila = UTC+8)
// ============================================================================
constexpr long     NTP_GMT_OFFSET_SEC        = 8 * 3600;
constexpr int      NTP_DAYLIGHT_OFFSET_SEC   = 0;
constexpr const char* NTP_SERVER_PRIMARY     = "pool.ntp.org";
constexpr const char* NTP_SERVER_SECONDARY   = "time.nist.gov";

// ============================================================================
// SMS Behavior Configuration
// ============================================================================
constexpr bool ENABLE_DETECTION_SMS = true;
constexpr bool ENABLE_CLEARANCE_SMS = false;
constexpr const char* SMS_DETECTION_TEXT = "ALERT: Human presence detected in the monitored area.";
constexpr const char* SMS_CLEARANCE_TEXT = "INFO: Monitored area is now clear (no human present).";

// ============================================================================
// Persistent Event Queue Capacity
// ============================================================================
constexpr size_t MAX_PENDING_EVENTS = 25;

#endif // CONFIG_H
