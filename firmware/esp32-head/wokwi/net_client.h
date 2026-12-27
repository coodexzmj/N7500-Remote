// 网络层：WiFi 连接、HTTPS 登录换 session cookie、/control WebSocket 长连接与自动重连。
#pragma once

#include <Arduino.h>
#include <WebSocketsClient.h>

#include <functional>
#include <string>

struct NetConfig {
    std::string wifiSsid;
    std::string wifiPass;
    std::string host;
    uint16_t port = 443;
    bool tls = true;
    std::string user;
    std::string pass;
    std::string tunnelKey;
    bool tlsInsecure = false;
};

class HeadNet {
public:
    using TextHandler = std::function<void(const char*, size_t)>;
    using LinkHandler = std::function<void(bool)>;

    void begin(const NetConfig& cfg, TextHandler onText, LinkHandler onLink);
    void loop();

    // 仅在控制 WS 已连接时发送；断线时直接丢弃（上层会在重连后重取快照）。
    bool sendText(const std::string& json);

    bool wifiUp() const;
    int rssi() const { return lastRssi_; }
    bool linkUp() const { return phase_ == Phase::Up; }

private:
    enum class Phase { WaitWifi, NeedLogin, Connecting, Up, Backoff };

    static void eventThunk(WStype_t type, uint8_t* payload, size_t length);
    void handleEvent(WStype_t type, uint8_t* payload, size_t length);

    bool login();
    void startConnect(uint32_t now);
    void scheduleReconnect(uint32_t now);
    void dropLink();
    std::string origin() const;

    WebSocketsClient ws_;
    NetConfig cfg_;
    TextHandler onText_;
    LinkHandler onLink_;
    std::string cookie_;

    Phase phase_ = Phase::WaitWifi;
    bool wifiWasUp_ = false;
    bool linkWasUp_ = false;
    uint32_t nextAction_ = 0;
    uint32_t backoff_ = 2000;
    uint32_t phaseSince_ = 0;
    uint32_t lastWifiBegin_ = 0;
    uint32_t lastRx_ = 0;
    uint32_t lastPing_ = 0;
    int pingSeq_ = 0;
    int lastRssi_ = -127;
};
