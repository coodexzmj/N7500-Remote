// `/control` 文本协议：解析 status/ptt/ok/error，构造控制命令 JSON。
#pragma once

#include <string>

#include "head_types.h"

namespace head {

// 解析一条服务端文本消息。返回 false 表示不是 JSON 或无法识别。
bool parseServerEvent(const char* json, ServerEvent& event);

// 命令构造（返回可直接 sendTXT 的 JSON 字符串）
std::string cmdPttStart();
std::string cmdPttStop();
std::string cmdKeepAlive();
std::string cmdSelectChannel(int channel);
std::string cmdSetWatchChannel(const std::string& side, int channel);
std::string cmdSelectTxVfo(const std::string& vfo);
std::string cmdSelectSingleWatch(const std::string& side);
std::string cmdDualWatch(bool enabled);
std::string cmdPower(int channel, const std::string& level);
std::string cmdPing(int sent);

}  // namespace head
