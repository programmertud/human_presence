#include "gsm_sim900a.h"

Sim900aClient::Sim900aClient(HardwareSerial& serial, uint8_t rxPin, uint8_t txPin, uint32_t baud)
    : _serial(serial), _rxPin(rxPin), _txPin(txPin), _baud(baud) {}

void Sim900aClient::flushInput() {
    while (_serial.available() > 0) {
        _serial.read();
    }
}

String Sim900aClient::readResponse(uint32_t timeoutMs, const char* stopToken) {
    String resp;
    uint32_t start = millis();
    while (millis() - start < timeoutMs) {
        while (_serial.available() > 0) {
            char c = static_cast<char>(_serial.read());
            resp += c;
        }
        if (stopToken && resp.indexOf(stopToken) != -1) {
            break;
        }
        if (resp.indexOf("ERROR") != -1 || resp.indexOf("+CMS ERROR") != -1) {
            // Read the rest of the error line (up to newline or 150ms)
            uint32_t errStart = millis();
            while (millis() - errStart < 150) {
                while (_serial.available() > 0) {
                    char c = static_cast<char>(_serial.read());
                    resp += c;
                }
                if (resp.endsWith("\n")) {
                    break;
                }
                delay(5);
            }
            break;
        }
        delay(10);
    }
    return resp;
}

bool Sim900aClient::sendAtCommand(
    const String& cmd,
    const char* expected,
    uint32_t timeoutMs,
    String& responseOut
) {
    flushInput();
    _serial.println(cmd);
    responseOut = readResponse(timeoutMs, expected);
    return responseOut.indexOf(expected) != -1;
}

bool Sim900aClient::begin() {
    _serial.begin(_baud, SERIAL_8N1, _rxPin, _txPin);
    delay(500);

    if (!isModemReady()) {
        Serial.println("[GSM] Warning: SIM900A did not respond to initial AT check.");
        return false;
    }

    String resp;
    sendAtCommand("ATE0", "OK", 1000, resp);          // Disable command echo
    sendAtCommand("AT+CMEE=2", "OK", 1000, resp);     // Enable verbose error messages
    sendAtCommand("AT+CMGF=1", "OK", 1000, resp);     // Text mode SMS
    sendAtCommand("AT+CSCS=\"GSM\"", "OK", 1000, resp);
    sendAtCommand("AT+CGSMS=1", "OK", 1000, resp);    // Force SMS over Circuit-Switched GSM (prevents "PS busy")
    if (sendAtCommand("AT+CSCA?", "OK", 1000, resp)) {
        resp.replace('\r', ' ');
        resp.replace('\n', ' ');
        resp.trim();
        Serial.printf("[GSM] SMSC Center: %s\n", resp.c_str());
    }

    bool registered = isNetworkRegistered();
    Serial.printf("[GSM] Initialized. Network registered: %s\n", registered ? "YES" : "NO");
    return true;
}

bool Sim900aClient::isModemReady() {
    String resp;
    for (int attempt = 0; attempt < 3; ++attempt) {
        if (sendAtCommand("AT", "OK", 1000, resp)) {
            return true;
        }
        delay(250);
    }
    return false;
}

bool Sim900aClient::isNetworkRegistered() {
    String resp;
    if (!sendAtCommand("AT+CREG?", "OK", 1500, resp)) {
        Serial.println("[GSM] AT+CREG? did not respond.");
        return false;
    }
    String clean = resp;
    clean.replace('\r', ' ');
    clean.replace('\n', ' ');
    clean.trim();
    Serial.printf("[GSM] Registration status: %s\n", clean.c_str());
    // +CREG: 0,1 (home network) or +CREG: 0,5 (roaming)
    return (resp.indexOf(",1") != -1 || resp.indexOf(",5") != -1);
}

SmsSendResult Sim900aClient::sendSms(const char* recipient, const char* message, String& detailOut) {
    Serial.printf("[GSM] Preparing SMS to %s...\n", recipient);

    if (!isModemReady()) {
        detailOut = "SIM900A modem did not respond to AT.";
        Serial.println("[GSM] SMS FAILED: Modem not responding to AT.");
        return SmsSendResult::MODEM_NOT_READY;
    }

    if (!isNetworkRegistered()) {
        detailOut = "SIM900A not registered on GSM network (+CREG).";
        Serial.println("[GSM] SMS FAILED: Not registered on GSM network.");
        return SmsSendResult::NOT_REGISTERED;
    }

    String csqResp;
    if (sendAtCommand("AT+CSQ", "OK", 1000, csqResp)) {
        csqResp.replace('\r', ' ');
        csqResp.replace('\n', ' ');
        csqResp.trim();
        Serial.printf("[GSM] Signal quality: %s\n", csqResp.c_str());
    }

    String resp;
    sendAtCommand("AT+CMGF=1", "OK", 1000, resp);
    sendAtCommand("AT+CGSMS=1", "OK", 1000, resp);

    String sendResp;
    for (int attempt = 1; attempt <= 2; ++attempt) {
        flushInput();
        _serial.print("AT+CMGS=\"");
        _serial.print(recipient);
        _serial.println("\"");

        String promptResp = readResponse(3000, ">");
        if (promptResp.indexOf('>') == -1) {
            detailOut = "Modem did not return '>' prompt for AT+CMGS.";
            Serial.println("[GSM] SMS FAILED: No '>' prompt from modem.");
            _serial.write(0x1B); // ESC to cancel
            return SmsSendResult::SEND_FAILED;
        }

        delay(100);
        _serial.print(message);
        delay(100);
        _serial.write(0x1A); // Ctrl+Z to submit SMS

        // Submission confirmation (+CMGS: <mr> + OK) indicates carrier SMSC acceptance,
        // not final handset delivery (which requires optional +CDS status reports).
        sendResp = readResponse(25000, "OK");
        if (sendResp.indexOf("+CMGS:") != -1 && sendResp.indexOf("OK") != -1) {
            detailOut = "Submitted to carrier SMSC (+CMGS confirmed); handset delivery unconfirmed.";
            Serial.printf("[GSM] SMS SENT SUCCESSFULLY to %s! (+CMGS confirmed)\n", recipient);
            return SmsSendResult::SUBMITTED;
        }

        if (attempt == 1 && sendResp.indexOf("PS busy") != -1) {
            Serial.println("[GSM] Carrier returned 'PS busy', retrying in 1.5s...");
            delay(1500);
            continue;
        }
        break;
    }

    if (sendResp.length() == 0) {
        detailOut = "No response after Ctrl+Z (25s timeout or modem power brownout/reset).";
    } else {
        detailOut = "SMS submission failed: " + sendResp;
        detailOut.replace('\r', ' ');
        detailOut.replace('\n', ' ');
    }
    Serial.printf("[GSM] SMS FAILED: %s\n", detailOut.c_str());
    return SmsSendResult::SEND_FAILED;
}

const char* Sim900aClient::resultToStatusString(SmsSendResult result) {
    switch (result) {
        case SmsSendResult::SUBMITTED:
            return "SUBMITTED";
        case SmsSendResult::NOT_REGISTERED:
        case SmsSendResult::MODEM_NOT_READY:
        case SmsSendResult::SEND_FAILED:
        default:
            return "FAILED";
    }
}
