// 输入采集：主调谐 EC11 + 6 个面板键 + 手咪 PTT。轮询式，带软件消抖。
#pragma once

#include <stdint.h>

struct InputFrame {
    int knobDelta = 0;
    bool knobPress = false;
    bool ab = false;
    bool vfo = false;
    bool low = false;
    bool dw = false;
    bool lock = false;
    bool mute = false;
    bool pttDown = false;
    bool pttUp = false;
};

class HeadInputs {
public:
    void begin();
    InputFrame poll(uint32_t nowMs);

private:
    int encoderPrev_ = 0;
    int encoderAccum_ = 0;
};
