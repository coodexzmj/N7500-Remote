#include "inputs.h"

#include <Arduino.h>

#include "board_config.h"

namespace {

const uint32_t DEBOUNCE_MS = 25;

// 若旋钮方向相反，改成 -1。
const int kEncoderSign = 1;

struct Button {
    int pin;
    bool lastRaw;
    bool stable;
    uint32_t lastChange;
};

bool readPressed(int pin) { return digitalRead(pin) == LOW; }

// 返回 true 表示本次轮询稳定按下；released 为稳定松开。
bool debounce(Button& button, uint32_t nowMs, bool& released) {
    released = false;
    const bool raw = readPressed(button.pin);
    if (raw != button.lastRaw) {
        button.lastRaw = raw;
        button.lastChange = nowMs;
    }
    if (raw != button.stable && nowMs - button.lastChange >= DEBOUNCE_MS) {
        button.stable = raw;
        if (raw) return true;
        released = true;
    }
    return false;
}

}  // namespace

void HeadInputs::begin() {
    pinMode(PIN_ENC_A, INPUT_PULLUP);
    pinMode(PIN_ENC_B, INPUT_PULLUP);
    for (int pin : {PIN_ENC_SW, PIN_KEY_AB, PIN_KEY_VFO, PIN_KEY_LOW, PIN_KEY_DW,
                    PIN_KEY_LOCK, PIN_KEY_MUTE, PIN_PTT}) {
        pinMode(pin, INPUT_PULLUP);
    }
    encoderPrev_ = (digitalRead(PIN_ENC_A) << 1) | digitalRead(PIN_ENC_B);
    encoderAccum_ = 0;
}

InputFrame HeadInputs::poll(uint32_t nowMs) {
    static Button encSw{PIN_ENC_SW, false, false, 0};
    static Button keyAb{PIN_KEY_AB, false, false, 0};
    static Button keyVfo{PIN_KEY_VFO, false, false, 0};
    static Button keyLow{PIN_KEY_LOW, false, false, 0};
    static Button keyDw{PIN_KEY_DW, false, false, 0};
    static Button keyLock{PIN_KEY_LOCK, false, false, 0};
    static Button keyMute{PIN_KEY_MUTE, false, false, 0};
    static Button keyPtt{PIN_PTT, false, false, 0};

    InputFrame frame;

    // 正交编码器：16 状态查表，每 4 个合法跳变算一格
    static const int8_t kTable[16] = {
        0, -1, 1, 0,
        1, 0, 0, -1,
        -1, 0, 0, 1,
        0, 1, -1, 0,
    };
    const int current = (digitalRead(PIN_ENC_A) << 1) | digitalRead(PIN_ENC_B);
    const int index = (encoderPrev_ << 2) | current;
    encoderAccum_ += kTable[index & 15] * kEncoderSign;
    encoderPrev_ = current;
    if (encoderAccum_ >= 4) {
        frame.knobDelta += 1;
        encoderAccum_ -= 4;
    } else if (encoderAccum_ <= -4) {
        frame.knobDelta -= 1;
        encoderAccum_ += 4;
    }

    bool released = false;
    if (debounce(encSw, nowMs, released)) frame.knobPress = true;
    if (debounce(keyAb, nowMs, released)) frame.ab = true;
    if (debounce(keyVfo, nowMs, released)) frame.vfo = true;
    if (debounce(keyLow, nowMs, released)) frame.low = true;
    if (debounce(keyDw, nowMs, released)) frame.dw = true;
    if (debounce(keyLock, nowMs, released)) frame.lock = true;
    if (debounce(keyMute, nowMs, released)) frame.mute = true;
    if (debounce(keyPtt, nowMs, released)) frame.pttDown = true;
    if (released) frame.pttUp = true;

    return frame;
}
