// M1 机头状态机：与硬件/网络解耦，只处理协议快照、按键、旋钮与显示视图。
// 行为对齐 IC-2730 使用逻辑：
//   - 主旋钮改 MAIN 侧（tx_side）内存信道（MR 模式），150ms 防抖后提交
//   - A/B 键切 MAIN 侧（双守候 = select_tx_vfo；单守 = select_single_watch）
//   - DW 键开关双守候，LOW 键循环功率
//   - PTT 只发 ptt_start/ptt_stop（M1 无音频，服务端 1s 无音频会自动释放）
#pragma once

#include <deque>
#include <string>

#include "head_types.h"

namespace head {

enum class Key {
    Ab,
    VfoMr,
    Low,
    Dw,
    Lock,
    Mute,
    Ptt,
};

struct BandView {
    bool visible = false;
    bool main = false;
    bool receiving = false;
    bool tx = false;
    bool preview = false;
    bool empty = true;
    bool split = false;
    int channelId = -1;
    std::string frequency;    // "145.775"
    std::string channelLabel; // "CH 01"
    std::string name;         // ASCII 可显示名，空则 ""
    std::string power;        // "L" / "M" / "H" / ""
};

struct UiView {
    BandView bands[2];  // 0 = A, 1 = B
    bool wifiUp = false;
    bool online = false;   // 控制 WS 已连接
    bool gateway = false;  // N1 ↔ 网关在线
    bool ready = false;
    bool txEnabled = false;
    bool dualWatch = false;
    bool locked = false;
    bool muted = false;
    bool ptt = false;
    bool busy = false;
    std::string mode = "MR";
    std::string message;
    std::string opState;
};

class HeadState {
public:
    HeadState();

    // 网络状态。onLink 只在 up/down 切换时清理瞬态，不修改信道快照。
    void setLink(bool up, uint32_t nowMs);
    void setWifi(bool up, int rssi);

    void onSnapshot(const Snapshot& snapshot, uint32_t nowMs);
    void onPtt(bool active, uint32_t nowMs);
    void onOk(const std::string& message, uint32_t nowMs);
    void onError(const std::string& message, uint32_t nowMs);

    void onKnob(int delta, uint32_t nowMs);
    void onKnobPress(uint32_t nowMs);
    void onKeyDown(Key key, uint32_t nowMs);
    void onKeyUp(Key key, uint32_t nowMs);
    void tick(uint32_t nowMs);

    bool popCommand(std::string& out);

    UiView view() const;
    uint32_t revision() const { return revision_; }
    bool pttActive() const { return pttActive_ || (snapshot_.valid && snapshot_.remotePtt); }
    const Snapshot& snapshot() const { return snapshot_; }

private:
    void enqueue(const std::string& command);
    void message(const std::string& text, uint32_t nowMs);
    void touch() { ++revision_; }
    void clearTransient();
    void cancelPreview();
    void beginBusy(const std::string& action, uint32_t nowMs, int target = -1);
    void finishBusy(bool ok, uint32_t nowMs);

    int serverMainChannelId() const;
    const Channel* channelById(int id) const;
    int mainBandIndex() const;
    std::string otherMainSide() const;
    void buildBand(BandView& out, int sideIndex, int channelId, bool main, uint32_t nowMs) const;

    Snapshot snapshot_;
    std::deque<std::string> outbox_;

    bool linkUp_ = false;
    bool wifiUp_ = false;
    int rssi_ = 0;

    bool locked_ = false;
    bool muted_ = false;

    bool pttRequested_ = false;
    bool pttActive_ = false;

    // 主旋钮本地预览与防抖
    int previewId_ = -1;
    uint32_t knobDeadline_ = 0;

    // 等待服务端回读的操作
    bool busy_ = false;
    bool busySawRunning_ = false;
    bool busyChannelOp_ = false;
    std::string busyAction_;
    int busyTarget_ = -1;
    uint32_t busySince_ = 0;

    std::string message_;
    uint32_t messageUntil_ = 0;

    uint32_t revision_ = 0;
};

// 频率格式化："145.775"；无效值 -> "---.---"
std::string formatFrequency(double mhz);

}  // namespace head
