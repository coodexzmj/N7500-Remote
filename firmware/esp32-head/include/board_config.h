// 引脚与时序定义 —— ESP32 DevKit / WROVER 默认接线，按实际改这里即可。
#pragma once

#include <stdint.h>

// ---- ST7789 320x240 SPI 横屏 ----
#define PIN_TFT_SCLK 18
#define PIN_TFT_MOSI 23
#define PIN_TFT_CS 5
#define PIN_TFT_DC 16
#define PIN_TFT_RST 17
#define PIN_TFT_BL 4

// ---- 主调谐旋钮 EC11 ----
#define PIN_ENC_A 32
#define PIN_ENC_B 33
#define PIN_ENC_SW 25

// ---- 按键（按下接地，内部上拉）----
#define PIN_KEY_AB 26    // A/B 切换主发射频段
#define PIN_KEY_VFO 27   // VFO/MR（M1 仅提示，VFO 在 M3）
#define PIN_KEY_LOW 14   // 功率循环 低→中→高
#define PIN_KEY_DW 12    // 双守候开关
#define PIN_KEY_LOCK 13  // 键盘/旋钮锁定（PTT 仍可用）
#define PIN_KEY_MUTE 22  // 本地静音/亮屏

// ---- 手咪 PTT（按下接地）----
// GPIO19 用作输入上拉；若你的板子已占 MISO 请换空闲 GPIO。
#define PIN_PTT 19

// ---- 时序 ----
static const uint32_t KNOB_DEBOUNCE_MS = 150;   // 转动停止多久后提交信道
static const uint32_t OP_TIMEOUT_MS = 8000;     // 等待电台回读的超时
static const uint32_t MESSAGE_HOLD_MS = 4000;   // 底部提示保留时间
static const uint32_t UI_RENDER_MS = 80;        // 界面最小刷新间隔
static const uint32_t PING_INTERVAL_MS = 15000; // 应用层保活
static const uint32_t LINK_SILENCE_MS = 40000;  // 长时间无下行判定断链
