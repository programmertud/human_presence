#ifndef GSM_SIM900A_H
#define GSM_SIM900A_H

#include <Arduino.h>

enum class SmsSendResult {
    SUBMITTED,          // Modem returned +CMGS: and OK (accepted by carrier SMSC)
    NOT_REGISTERED,     // Modem not registered on GSM network
    MODEM_NOT_READY,    // Modem did not respond to AT commands
    SEND_FAILED         // AT+CMGS failed or timed out
};

class Sim900aClient {
public:
    Sim900aClient(HardwareSerial& serial, uint8_t rxPin, uint8_t txPin, uint32_t baud);

    bool begin();
    bool isModemReady();
    bool isNetworkRegistered();
    SmsSendResult sendSms(const char* recipient, const char* message, String& detailOut);

    static const char* resultToStatusString(SmsSendResult result);

private:
    HardwareSerial& _serial;
    uint8_t _rxPin;
    uint8_t _txPin;
    uint32_t _baud;

    void flushInput();
    bool sendAtCommand(const String& cmd, const char* expected, uint32_t timeoutMs, String& responseOut);
    String readResponse(uint32_t timeoutMs, const char* stopToken = nullptr);
};

#endif // GSM_SIM900A_H
