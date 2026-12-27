// ST7789 320x240 横向面板：A/B 双行 + 顶栏 + 底部提示（ASCII 字库）。
#pragma once

#include <stdint.h>

#include "head_state.h"

class HeadDisplay {
public:
    void begin();
    void render(const head::UiView& view, int rssi);

private:
    bool ready_ = false;
};
