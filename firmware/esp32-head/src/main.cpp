// ESP32 机头 M1：WiFi → 登录 N1 → /control WebSocket → A/B 双行显示 + 旋钮调信道 + 按键 + PTT 状态。
#include <Arduino.h>

#include <string>

#include "board_config.h"
#include "display.h"
#include "head_config.h"
#include "head_state.h"
#include "inputs.h"
#include "net_client.h"
#include "protocol.h"

namespace {

head::HeadState state;
HeadNet net;
HeadInputs inputs;
HeadDisplay display;

uint32_t lastRenderAt = 0;
uint32_t lastRevision = 0xFFFFFFFFu;

void logServer(const char* tag, const std::string& text) {
    if (!text.empty()) Serial.printf("[%s] %s\n", tag, text.c_str());
}

void onText(const char* data, size_t length) {
    std::string raw(data, length);
    head::ServerEvent event;
    if (!head::parseServerEvent(raw.c_str(), event)) {
        Serial.printf("[ws] unhandled: %.*s\n", static_cast<int>(length > 160 ? 160 : length), data);
        return;
    }
    const uint32_t now = millis();
    switch (event.type) {
        case head::EventType::Status:
            if (!event.snapshot.error.empty()) logServer("status-error", event.snapshot.error);
            if (event.snapshot.operation.present) {
                const auto& op = event.snapshot.operation;
                Serial.printf("[status] op=%s state=%s msg=%s\n", op.action.c_str(), op.state.c_str(),
                              op.message.c_str());
            }
            state.onSnapshot(event.snapshot, now);
            break;
        case head::EventType::Ptt:
            Serial.printf("[ptt] %s\n", event.pttActive ? "active" : "released");
            state.onPtt(event.pttActive, now);
            break;
        case head::EventType::Ok:
            logServer("ok", event.message);
            state.onOk(event.message, now);
            break;
        case head::EventType::Error:
            logServer("error", event.message);
            state.onError(event.message, now);
            break;
        case head::EventType::Pong:
            break;
        default:
            break;
    }
}

void onLink(bool up) {
    Serial.printf("[link] %s\n", up ? "up" : "down");
    state.setLink(up, millis());
}

}  // namespace

void setup() {
    Serial.begin(115200);
    delay(150);
    Serial.println();
    Serial.println("N7500 ESP32 Head M1 (control plane)");

    inputs.begin();
    display.begin();

    state.setLink(false, 0);

    NetConfig cfg;
    cfg.wifiSsid = HEAD_WIFI_SSID;
    cfg.wifiPass = HEAD_WIFI_PASS;
    cfg.host = HEAD_N1_HOST;
    cfg.port = HEAD_N1_PORT;
    cfg.tls = HEAD_N1_TLS != 0;
    cfg.user = HEAD_N1_USER;
    cfg.pass = HEAD_N1_PASS;
    cfg.tunnelKey = HEAD_TUNNEL_KEY;
    cfg.tlsInsecure = HEAD_TLS_INSECURE != 0;

    Serial.printf("[cfg] target %s://%s:%u user=%s\n", cfg.tls ? "https" : "http",
                  cfg.host.c_str(), static_cast<unsigned>(cfg.port), cfg.user.c_str());
    net.begin(cfg, onText, onLink);
}

void loop() {
    net.loop();
    const uint32_t now = millis();

    const InputFrame in = inputs.poll(now);
    if (in.knobDelta) state.onKnob(in.knobDelta, now);
    if (in.knobPress) state.onKnobPress(now);
    if (in.ab) state.onKeyDown(head::Key::Ab, now);
    if (in.vfo) state.onKeyDown(head::Key::VfoMr, now);
    if (in.low) state.onKeyDown(head::Key::Low, now);
    if (in.dw) state.onKeyDown(head::Key::Dw, now);
    if (in.lock) state.onKeyDown(head::Key::Lock, now);
    if (in.mute) state.onKeyDown(head::Key::Mute, now);
    if (in.pttDown) state.onKeyDown(head::Key::Ptt, now);
    if (in.pttUp) state.onKeyUp(head::Key::Ptt, now);

    state.tick(now);
    state.setWifi(net.wifiUp(), net.rssi());

    std::string command;
    while (state.popCommand(command)) {
        if (net.sendText(command)) {
            Serial.printf("[ws] >> %s\n", command.c_str());
        } else {
            Serial.printf("[ws] drop (offline): %s\n", command.c_str());
        }
    }

    const uint32_t revision = state.revision();
    if ((revision != lastRevision || now - lastRenderAt >= 1000) && now - lastRenderAt >= 40) {
        display.render(state.view(), net.rssi());
        lastRevision = revision;
        lastRenderAt = now;
    }

    delay(1);
}
