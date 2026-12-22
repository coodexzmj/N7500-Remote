// 复制为 include/head_config.h 并填写真实值（该文件已被 .gitignore 忽略）。
// 也可直接改名字后替换下方占位符。
#pragma once

// ---- WiFi ----
#define HEAD_WIFI_SSID "your-wifi-ssid"
#define HEAD_WIFI_PASS "your-wifi-password"

// ---- N1 服务端 ----
// 公网 Funnel（手机免 Tailscale 同一入口）：
#define HEAD_N1_HOST "n7500-n1.tail7f8d52.ts.net"
#define HEAD_N1_PORT 443
#define HEAD_N1_TLS 1
//
// Tailnet / 局域网直连（ESP32 必须能访问该地址，例如已连入 tailnet 或同 LAN）：
//   #define HEAD_N1_HOST "100.95.34.43"
//   #define HEAD_N1_PORT 8081
//   #define HEAD_N1_TLS 0

// 需要 ptt + settings 权限（M1 要切信道/守候/功率）。
// 不要使用只有 ptt 权限的 headunit 账号；请让 owner 新建一个机头账号。
#define HEAD_N1_USER "n7500head"
#define HEAD_N1_PASS "replace-with-password"

// 仅当 N1 .env 写回了 TUNNEL_KEY 才需要填写，否则留空。
#define HEAD_TUNNEL_KEY ""

// TLS 证书校验。默认用内嵌的 ISRG Root X1 校验 Funnel 证书。
// 仅调试自签证书时才改成 1（skip 校验，不安全）。
#define HEAD_TLS_INSECURE 0
