#include "net_client.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>

#include <algorithm>

#include "board_config.h"
#include "protocol.h"
#include "root_ca.h"

namespace {
HeadNet* g_active = nullptr;
}  // namespace

std::string HeadNet::origin() const {
    char buf[160];
    const bool defaultPort = (cfg_.tls && cfg_.port == 443) || (!cfg_.tls && cfg_.port == 80);
    if (defaultPort) {
        snprintf(buf, sizeof(buf), "%s://%s", cfg_.tls ? "https" : "http", cfg_.host.c_str());
    } else {
        snprintf(buf, sizeof(buf), "%s://%s:%u", cfg_.tls ? "https" : "http", cfg_.host.c_str(),
                 static_cast<unsigned>(cfg_.port));
    }
    return std::string(buf);
}

void HeadNet::begin(const NetConfig& cfg, TextHandler onText, LinkHandler onLink) {
    cfg_ = cfg;
    onText_ = std::move(onText);
    onLink_ = std::move(onLink);
    g_active = this;

    ws_.onEvent(&HeadNet::eventThunk);
    // 库自身的重连只作为握手阶段的节流；真正的退避与重新登录由本类管理。
    ws_.setReconnectInterval(5000);

    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.persistent(false);
    WiFi.begin(cfg_.wifiSsid.c_str(), cfg_.wifiPass.c_str());
    lastWifiBegin_ = millis();
    Serial.printf("[net] WiFi connecting to %s\n", cfg_.wifiSsid.c_str());
}

bool HeadNet::sendText(const std::string& json) {
    if (phase_ != Phase::Up) return false;
    return ws_.sendTXT(json.c_str());
}

bool HeadNet::wifiUp() const { return WiFi.status() == WL_CONNECTED; }

void HeadNet::dropLink() {
    cookie_.clear();
    if (linkWasUp_) {
        linkWasUp_ = false;
        if (onLink_) onLink_(false);
    }
}

void HeadNet::scheduleReconnect(uint32_t now) {
    phase_ = Phase::Backoff;
    nextAction_ = now + backoff_;
    phaseSince_ = now;
    backoff_ = std::min<uint32_t>(backoff_ * 2, 15000);
    Serial.printf("[net] reconnect in %lu ms\n", static_cast<unsigned long>(nextAction_ - now));
}

bool HeadNet::login() {
    const std::string base = origin();
    const std::string url = base + "/login";

    JsonDocument doc;
    doc["username"] = cfg_.user;
    doc["password"] = cfg_.pass;
    std::string body;
    serializeJson(doc, body);

    HTTPClient http;
    WiFiClient plain;
    WiFiClientSecure secure;
    bool begun = false;
    if (cfg_.tls) {
        if (cfg_.tlsInsecure) {
            secure.setInsecure();
        } else {
            secure.setCACert(ROOT_CA_ISRG_X1);
        }
        http.setConnectTimeout(8000);
        begun = http.begin(secure, url.c_str());
    } else {
        http.setConnectTimeout(5000);
        begun = http.begin(plain, url.c_str());
    }
    if (!begun) {
        Serial.println("[net] login: http.begin failed");
        return false;
    }
    http.setTimeout(8000);
    http.addHeader("Origin", base.c_str());
    http.addHeader("Content-Type", "application/json");
    if (!cfg_.tunnelKey.empty()) {
        http.addHeader("X-Tunnel-Key", cfg_.tunnelKey.c_str());
    }
    static const char* kKeys[] = {"Set-Cookie"};
    http.collectHeaders(kKeys, 1);

    const int code = http.POST(String(body.c_str()));
    bool ok = false;
    if (code == 200) {
        const String header = http.header("Set-Cookie");
        const int start = header.indexOf("session=");
        if (start >= 0) {
            int end = header.indexOf(';', start);
            if (end < 0) end = header.length();
            cookie_ = std::string(header.substring(start, end).c_str());
            ok = !cookie_.empty();
        }
        if (!ok) Serial.println("[net] login: 200 but no session cookie");
    } else {
        Serial.printf("[net] login failed: HTTP %d %s\n", code, http.getString().c_str());
    }
    http.end();
    Serial.printf("[net] login %s\n", ok ? "ok" : "failed");
    return ok;
}

void HeadNet::startConnect(uint32_t now) {
    const std::string org = origin();
    std::string headers = "Origin: " + org + "\r\nCookie: " + cookie_ + "\r\n";
    if (!cfg_.tunnelKey.empty()) {
        headers += "X-Tunnel-Key: " + cfg_.tunnelKey + "\r\n";
    }
    ws_.setExtraHeaders(headers.c_str());
    Serial.printf("[ws] connecting %s/control\n", org.c_str());
    if (cfg_.tls) {
        if (cfg_.tlsInsecure) {
            ws_.beginSSL(cfg_.host.c_str(), cfg_.port, "/control");
        } else {
            ws_.beginSslWithCA(cfg_.host.c_str(), cfg_.port, "/control", ROOT_CA_ISRG_X1);
        }
    } else {
        ws_.begin(cfg_.host.c_str(), cfg_.port, "/control");
    }
    phase_ = Phase::Connecting;
    phaseSince_ = now;
}

void HeadNet::eventThunk(WStype_t type, uint8_t* payload, size_t length) {
    if (g_active) g_active->handleEvent(type, payload, length);
}

void HeadNet::handleEvent(WStype_t type, uint8_t* payload, size_t length) {
    const uint32_t now = millis();
    switch (type) {
        case WStype_CONNECTED:
            phase_ = Phase::Up;
            phaseSince_ = now;
            lastRx_ = now;
            lastPing_ = now;
            backoff_ = 2000;
            if (!linkWasUp_) {
                linkWasUp_ = true;
                Serial.println("[ws] connected");
                if (onLink_) onLink_(true);
            }
            break;
        case WStype_DISCONNECTED:
            if (phase_ == Phase::Up || phase_ == Phase::Connecting) {
                Serial.printf("[ws] disconnected (code=%u)\n", static_cast<unsigned>(length));
                dropLink();
                scheduleReconnect(now);
            }
            break;
        case WStype_TEXT:
            lastRx_ = now;
            if (onText_ && payload && length) onText_(reinterpret_cast<const char*>(payload), length);
            break;
        case WStype_ERROR:
            Serial.printf("[ws] error %u\n", static_cast<unsigned>(length));
            break;
        default:
            break;
    }
}

void HeadNet::loop() {
    const uint32_t now = millis();
    const bool wifiNow = WiFi.status() == WL_CONNECTED;

    if (!wifiNow) {
        if (wifiWasUp_) {
            wifiWasUp_ = false;
            Serial.println("[net] WiFi lost");
            if (phase_ == Phase::Up || phase_ == Phase::Connecting) {
                ws_.disconnect();
            }
            dropLink();
            phase_ = Phase::WaitWifi;
        }
        if (now - lastWifiBegin_ >= 5000) {
            lastWifiBegin_ = now;
            WiFi.disconnect();
            WiFi.begin(cfg_.wifiSsid.c_str(), cfg_.wifiPass.c_str());
        }
        return;
    }

    lastRssi_ = WiFi.RSSI();
    if (!wifiWasUp_) {
        wifiWasUp_ = true;
        Serial.printf("[net] WiFi up, IP=%s RSSI=%d\n", WiFi.localIP().toString().c_str(), lastRssi_);
        phase_ = Phase::NeedLogin;
        nextAction_ = now;
    }

    switch (phase_) {
        case Phase::WaitWifi:
            phase_ = Phase::NeedLogin;
            nextAction_ = now;
            break;

        case Phase::NeedLogin:
            if (static_cast<int32_t>(now - nextAction_) >= 0) {
                if (login()) {
                    startConnect(now);
                } else {
                    scheduleReconnect(now);
                }
            }
            break;

        case Phase::Connecting:
            ws_.loop();
            if (phase_ == Phase::Connecting && now - phaseSince_ >= 10000) {
                Serial.println("[ws] connect timeout");
                ws_.disconnect();
                dropLink();
                scheduleReconnect(now);
            }
            break;

        case Phase::Up:
            ws_.loop();
            if (phase_ != Phase::Up) break;
            if (now - lastRx_ >= LINK_SILENCE_MS) {
                Serial.println("[ws] link silent, reconnecting");
                ws_.disconnect();
                dropLink();
                scheduleReconnect(now);
                break;
            }
            if (now - lastPing_ >= PING_INTERVAL_MS) {
                lastPing_ = now;
                sendText(head::cmdPing(++pingSeq_));
            }
            break;

        case Phase::Backoff:
            if (static_cast<int32_t>(now - nextAction_) >= 0) {
                phase_ = Phase::NeedLogin;
                nextAction_ = now;
            }
            break;
    }
}
