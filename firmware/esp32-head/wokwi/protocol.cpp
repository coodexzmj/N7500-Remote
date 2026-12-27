#include "protocol.h"

#include <ArduinoJson.h>

#include <cstring>

namespace head {
namespace {

std::string asString(JsonVariantConst value) {
    if (value.is<const char*>()) {
        const char* s = value.as<const char*>();
        return s ? std::string(s) : std::string();
    }
    return std::string();
}

int asInt(JsonVariantConst value, int fallback = -1) {
    if (value.is<int>()) return value.as<int>();
    return fallback;
}

bool asBool(JsonVariantConst value, bool fallback = false) {
    if (value.is<bool>()) return value.as<bool>();
    return fallback;
}

void parseSnapshot(JsonObjectConst doc, Snapshot& s) {
    s = Snapshot();
    s.valid = true;
    s.connected = asBool(doc["connected"]);
    s.ready = asBool(doc["ready"]);
    s.txEnabled = asBool(doc["tx_enabled"]);
    s.remotePtt = asBool(doc["remote_ptt"]);
    s.error = asString(doc["error"]);

    s.activeChannel = asInt(doc["active_channel"]);
    s.dualWatch = asBool(doc["dual_watch"]);
    s.singleWatchSide = asString(doc["single_watch_side"]);
    s.txSide = asString(doc["tx_side"]);
    if (s.txSide.empty()) s.txSide = "A";
    s.rxSide = asString(doc["rx_side"]);
    s.rxChannel = asInt(doc["rx_channel"]);

    JsonObjectConst settings = doc["settings"].as<JsonObjectConst>();
    if (!settings.isNull()) {
        s.channelA = asInt(settings["channel_a"]);
        s.channelB = asInt(settings["channel_b"]);
        s.selectedVfo = asInt(settings["selected_vfo"], 0);
        s.squelchLevel = asInt(settings["squelch_level"], 0);
        // dual_watch 以 settings 或顶层任一为 true 为准（顶层已由服务端归一化）。
        if (settings["dual_watch"].is<bool>()) {
            s.dualWatch = s.dualWatch || asBool(settings["dual_watch"]);
        }
    }

    JsonObjectConst radio = doc["radio"].as<JsonObjectConst>();
    if (!radio.isNull()) {
        s.radioInRx = asBool(radio["is_in_rx"]);
        s.radioInTx = asBool(radio["is_in_tx"]);
        s.squelchOpen = asBool(radio["squelch_open"]);
        s.radioChannel = asInt(radio["channel"]);
    }

    JsonObjectConst op = doc["operation"].as<JsonObjectConst>();
    if (!op.isNull()) {
        s.operation.present = true;
        s.operation.id = asString(op["id"]);
        s.operation.action = asString(op["action"]);
        s.operation.channel = asInt(op["channel"]);
        s.operation.state = asString(op["state"]);
        s.operation.message = asString(op["message"]);
    }

    JsonArrayConst channels = doc["channels"].as<JsonArrayConst>();
    s.channels.reserve(channels.size());
    for (JsonObjectConst item : channels) {
        Channel ch;
        ch.id = asInt(item["id"]);
        ch.name = asString(item["name"]);
        ch.rx = item["rx"].as<double>();
        ch.tx = item["tx"].as<double>();
        ch.txDisable = asBool(item["tx_disable"]);
        ch.empty = asBool(item["empty"]);
        ch.power = asString(item["power"]);
        if (ch.id >= 0) s.channels.push_back(ch);
    }
}

std::string serialize(JsonDocument& doc) {
    std::string out;
    serializeJson(doc, out);
    return out;
}

}  // namespace

bool parseServerEvent(const char* json, ServerEvent& event) {
    if (!json || !*json) return false;
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, json);
    if (err) return false;
    const std::string type = asString(doc["type"]);
    if (type == "status") {
        event.type = EventType::Status;
        parseSnapshot(doc.as<JsonObjectConst>(), event.snapshot);
        return true;
    }
    if (type == "ptt") {
        event.type = EventType::Ptt;
        event.pttActive = asBool(doc["active"]);
        return true;
    }
    if (type == "ok") {
        event.type = EventType::Ok;
        event.message = asString(doc["message"]);
        return true;
    }
    if (type == "error") {
        event.type = EventType::Error;
        event.message = asString(doc["message"]);
        return true;
    }
    if (type == "pong") {
        event.type = EventType::Pong;
        return true;
    }
    event.type = EventType::Unknown;
    return false;
}

std::string cmdPttStart() {
    JsonDocument doc;
    doc["type"] = "ptt_start";
    return serialize(doc);
}

std::string cmdPttStop() {
    JsonDocument doc;
    doc["type"] = "ptt_stop";
    return serialize(doc);
}

std::string cmdKeepAlive() {
    JsonDocument doc;
    doc["type"] = "ptt_keepalive";
    return serialize(doc);
}

std::string cmdSelectChannel(int channel) {
    JsonDocument doc;
    doc["type"] = "select";
    doc["channel"] = channel;
    return serialize(doc);
}

std::string cmdSetWatchChannel(const std::string& side, int channel) {
    JsonDocument doc;
    doc["type"] = "set_watch_channel";
    doc["side"] = side;
    doc["channel"] = channel;
    return serialize(doc);
}

std::string cmdSelectTxVfo(const std::string& vfo) {
    JsonDocument doc;
    doc["type"] = "select_tx_vfo";
    doc["vfo"] = vfo;
    return serialize(doc);
}

std::string cmdSelectSingleWatch(const std::string& side) {
    JsonDocument doc;
    doc["type"] = "select_single_watch";
    doc["side"] = side;
    return serialize(doc);
}

std::string cmdDualWatch(bool enabled) {
    JsonDocument doc;
    doc["type"] = "dual_watch";
    doc["enabled"] = enabled;
    return serialize(doc);
}

std::string cmdPower(int channel, const std::string& level) {
    JsonDocument doc;
    doc["type"] = "power";
    doc["channel"] = channel;
    doc["level"] = level;
    return serialize(doc);
}

std::string cmdPing(int sent) {
    JsonDocument doc;
    doc["type"] = "ping";
    doc["sent"] = sent;
    return serialize(doc);
}

}  // namespace head
