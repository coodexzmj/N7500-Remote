// 机头与 N1 `/control` WebSocket 之间的数据模型。
#pragma once

#include <string>
#include <vector>

namespace head {

struct Channel {
    int id = -1;
    std::string name;
    double rx = 0.0;       // MHz
    double tx = 0.0;       // MHz
    bool txDisable = false;
    bool empty = true;
    std::string power;     // low / medium / high
};

struct Operation {
    bool present = false;
    std::string id;
    std::string action;
    int channel = -1;
    std::string state;     // running / done / error
    std::string message;
};

struct Snapshot {
    bool valid = false;

    bool connected = false;   // N1 ↔ 网关 APK 是否在线
    bool ready = false;       // N1 ↔ 电台是否就绪
    bool txEnabled = false;
    bool remotePtt = false;
    std::string error;

    int activeChannel = -1;   // 固件当前工作信道（发射/单守信道）
    bool dualWatch = false;
    std::string singleWatchSide;
    std::string txSide = "A"; // MAIN 侧
    std::string rxSide;       // A / B / A/B / 空
    int rxChannel = -1;

    int channelA = -1;
    int channelB = -1;
    int selectedVfo = 0;
    int squelchLevel = 0;

    // radio 状态（当前电台实时状态）
    bool radioInRx = false;
    bool radioInTx = false;
    bool squelchOpen = false;
    int radioChannel = -1;

    Operation operation;
    std::vector<Channel> channels;

    const Channel* findChannel(int id) const {
        for (const auto& ch : channels) {
            if (ch.id == id) return &ch;
        }
        return nullptr;
    }
};

enum class EventType { Unknown, Status, Ptt, Ok, Error, Pong };

struct ServerEvent {
    EventType type = EventType::Unknown;
    Snapshot snapshot;
    bool pttActive = false;
    std::string message;
};

}  // namespace head
