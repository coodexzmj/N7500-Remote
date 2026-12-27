#include "display.h"

// Wokwi 仿真专用：Wokwi 只有 ILI9341 虚拟屏（无 ST7789 部件），API 与真实 ST7789 版一致。
// 真实硬件请继续使用 firmware/esp32-head/src/display.cpp（Adafruit_ST7789）。
#include <Adafruit_GFX.h>
#include <Adafruit_ILI9341.h>

#include <cstdio>
#include <cstring>
#include <string>

#include "board_config.h"

namespace {

Adafruit_ILI9341 tft(PIN_TFT_CS, PIN_TFT_DC, PIN_TFT_RST);

const uint16_t C_BLACK = 0x0000;
const uint16_t C_TOP = 0x18E3;
const uint16_t C_MAIN_BG = 0x021F;   // 深蓝
const uint16_t C_SUB_BG = 0x10A2;    // 深灰
const uint16_t C_SUB_BORDER = 0x4208;
const uint16_t C_WHITE = 0xFFFF;
const uint16_t C_DIM = 0x8C71;
const uint16_t C_GRAY = 0x8410;
const uint16_t C_GREEN = 0x07E0;
const uint16_t C_RED = 0xF800;
const uint16_t C_AMBER = 0xFD20;
const uint16_t C_CYAN = 0x07FF;

const int TOP_H = 22;
const int ROW_H = 96;
const int ROW_A_Y = TOP_H + 2;         // 24
const int ROW_B_Y = ROW_A_Y + ROW_H + 2;  // 122
const int BOTTOM_Y = ROW_B_Y + ROW_H;  // 218

bool hasNonAscii(const std::string& text) {
    for (unsigned char c : text) {
        if (c >= 0x80 || c < 0x20) return true;
    }
    return false;
}

std::string displayMessage(const std::string& raw) {
    if (raw.empty()) return std::string();
    if (hasNonAscii(raw)) return "[SERVER MSG - SEE SERIAL]";
    std::string out = raw;
    if (out.size() > 52) out.resize(52);
    return out;
}

void textAt(int x, int y, const char* text, uint16_t color, uint8_t size) {
    tft.setTextWrap(false);
    tft.setTextSize(size);
    tft.setTextColor(color);
    tft.setCursor(x, y);
    tft.print(text);
}

void boxedText(int& x, int y, const char* text, uint16_t bg, uint16_t fg) {
    const int w = static_cast<int>(strlen(text)) * 6 + 6;
    tft.fillRect(x, y, w, 13, bg);
    textAt(x + 3, y + 3, text, fg, 1);
    x += w + 3;
}

void drawTopBar(const head::UiView& view, int rssi) {
    tft.fillRect(0, 0, 320, TOP_H, C_TOP);
    const bool healthy = view.online && view.gateway && view.ready;
    const char* left = view.online ? (healthy ? "N1 ONLINE" : "N1 GW--") : "N1 OFFLINE";
    const uint16_t leftColor = !view.online ? C_RED : (healthy ? C_GREEN : C_AMBER);
    textAt(4, 3, left, leftColor, 2);

    char right[48];
    char wifi[20];
    if (!view.wifiUp) {
        snprintf(wifi, sizeof(wifi), "NO WIFI");
    } else if (rssi <= -90) {
        snprintf(wifi, sizeof(wifi), "WIFI WEAK");
    } else {
        snprintf(wifi, sizeof(wifi), "WIFI %d", rssi);
    }
    snprintf(right, sizeof(right), "%s %s%s%s%s %s", view.mode.c_str(),
             view.dualWatch ? "DW " : "", view.ptt ? "TX " : "",
             view.locked ? "LOCK " : "", view.muted ? "MUTE" : "", wifi);
    const int len = static_cast<int>(strlen(right));
    const int rx = 316 - len * 6;
    if (rx > 122) {
        textAt(rx, 7, right, view.ptt ? C_RED : C_WHITE, 1);
    } else {
        // 右侧放不下时只显示 WiFi，避免压到左侧状态
        const int wlen = static_cast<int>(strlen(wifi));
        textAt(316 - wlen * 6, 7, wifi, C_WHITE, 1);
    }
}

void drawBand(int sideIndex, const head::BandView& band, int top) {
    const uint16_t bg = band.main ? C_MAIN_BG : C_SUB_BG;
    const uint16_t border = band.main ? C_CYAN : C_SUB_BORDER;
    tft.fillRect(0, top, 320, ROW_H, bg);
    tft.drawRect(0, top, 320, ROW_H, border);
    tft.drawRect(1, top + 1, 318, ROW_H - 2, border);

    // 左侧 A/B 标
    const char sideChar[2] = {sideIndex == 0 ? 'A' : 'B', '\0'};
    textAt(8, top + 6, sideChar, band.main ? C_WHITE : C_DIM, 3);
    textAt(6, top + 36, band.main ? "MAIN" : "SUB", band.main ? C_CYAN : C_DIM, 1);

    // 频率：7 位大字
    const uint16_t freqColor = band.preview ? C_AMBER : (band.empty ? C_GRAY : C_WHITE);
    textAt(44, top + 6, band.frequency.c_str(), freqColor, 4);

    // 第二行：信道号 / 名称 / 功率
    textAt(44, top + 46, band.channelLabel.c_str(), band.preview ? C_AMBER : C_DIM, 2);
    if (!band.name.empty()) {
        textAt(114, top + 46, band.name.c_str(), band.empty ? C_GRAY : C_WHITE, 2);
    }
    if (!band.power.empty()) {
        textAt(258, top + 44, "PWR", C_DIM, 1);
        textAt(288, top + 46, band.power.c_str(), C_WHITE, 2);
    }

    // 第三行：状态标签
    int tagX = 44;
    const int tagY = top + 72;
    if (band.tx) boxedText(tagX, tagY, "TX", C_RED, C_WHITE);
    if (band.receiving) boxedText(tagX, tagY, "RX", C_GREEN, C_BLACK);
    if (band.split) boxedText(tagX, tagY, "SPLIT", C_AMBER, C_BLACK);
    if (band.preview) boxedText(tagX, tagY, "SET", C_AMBER, C_BLACK);
    if (band.empty) boxedText(tagX, tagY, "EMPTY", C_GRAY, C_BLACK);
}

void drawBottom(const head::UiView& view) {
    tft.fillRect(0, BOTTOM_Y, 320, 240 - BOTTOM_Y, C_BLACK);
    const std::string msg = displayMessage(view.message);
    if (!msg.empty()) {
        const bool warn = msg.find("ERR") != std::string::npos || msg[0] == '!';
        textAt(4, BOTTOM_Y + 7, msg.c_str(), warn ? C_RED : C_AMBER, 1);
    } else {
        textAt(4, BOTTOM_Y + 7, "KNOB:CH  A/B:SIDE  DW:DUAL  LOW:PWR  LOCK", C_DIM, 1);
    }
}

}  // namespace

void HeadDisplay::begin() {
    pinMode(PIN_TFT_BL, OUTPUT);
    digitalWrite(PIN_TFT_BL, HIGH);
    tft.begin();
    tft.setRotation(1);
    tft.fillScreen(C_BLACK);
    tft.setTextWrap(false);
    ready_ = true;
}

void HeadDisplay::render(const head::UiView& view, int rssi) {
    if (!ready_) return;
    tft.fillScreen(C_BLACK);
    drawTopBar(view, rssi);
    drawBand(0, view.bands[0], ROW_A_Y);
    drawBand(1, view.bands[1], ROW_B_Y);
    drawBottom(view);
}
