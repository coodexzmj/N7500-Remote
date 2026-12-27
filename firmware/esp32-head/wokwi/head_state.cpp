#include "head_state.h"

#include <cmath>
#include <cstdio>
#include <cstring>

#include "board_config.h"
#include "protocol.h"

namespace head {
namespace {

std::string powerLetter(const std::string& power) {
    if (power == "low") return "L";
    if (power == "medium") return "M";
    if (power == "high") return "H";
    return "";
}

std::string nextPower(const std::string& power) {
    if (power == "low") return "medium";
    if (power == "medium") return "high";
    return "low";
}

std::string powerLabel(const std::string& power) {
    if (power == "low") return "LOW";
    if (power == "medium") return "MID";
    if (power == "high") return "HIGH";
    return power;
}

// Adafruit GFX 默认字库只含 ASCII；中文名显示为 "?" 反而更乱，这里直接留空。
std::string asciiName(const std::string& raw) {
    std::string out;
    for (unsigned char c : raw) {
        if (c < 0x20 || c > 0x7e) return std::string();
        if (c == ' ' && out.empty()) continue;
        out.push_back(static_cast<char>(c));
        if (out.size() >= 8) break;
    }
    while (!out.empty() && out.back() == ' ') out.pop_back();
    return out;
}

}  // namespace

std::string formatFrequency(double mhz) {
    if (!(mhz > 0.0)) return "---.---";
    long khz = lround(mhz * 1000.0);
    char buf[16];
    snprintf(buf, sizeof(buf), "%ld.%03ld", khz / 1000, khz % 1000);
    return std::string(buf);
}

HeadState::HeadState() = default;

void HeadState::enqueue(const std::string& command) {
    if (!command.empty()) outbox_.push_back(command);
}

bool HeadState::popCommand(std::string& out) {
    if (outbox_.empty()) return false;
    out = outbox_.front();
    outbox_.pop_front();
    return true;
}

void HeadState::message(const std::string& text, uint32_t nowMs) {
    message_ = text;
    messageUntil_ = nowMs + MESSAGE_HOLD_MS;
    touch();
}

void HeadState::clearTransient() {
    busy_ = false;
    busySawRunning_ = false;
    busyChannelOp_ = false;
    busyAction_.clear();
    busyTarget_ = -1;
    previewId_ = -1;
    knobDeadline_ = 0;
    pttRequested_ = false;
    pttActive_ = false;
    outbox_.clear();
    touch();
}

void HeadState::cancelPreview() {
    if (previewId_ >= 0) {
        previewId_ = -1;
        knobDeadline_ = 0;
        touch();
    }
}

void HeadState::beginBusy(const std::string& action, uint32_t nowMs, int target) {
    busy_ = true;
    busySawRunning_ = false;
    busyAction_ = action;
    busyTarget_ = target;
    busyChannelOp_ = (target >= 0 || action == "select" || action == "set_watch_channel");
    busySince_ = nowMs;
    touch();
}

void HeadState::finishBusy(bool /*ok*/, uint32_t /*nowMs*/) {
    busy_ = false;
    busySawRunning_ = false;
    busyChannelOp_ = false;
    busyAction_.clear();
    busyTarget_ = -1;
    touch();
}

void HeadState::setLink(bool up, uint32_t nowMs) {
    (void)nowMs;
    if (linkUp_ == up) return;
    linkUp_ = up;
    if (!up) {
        clearTransient();
    } else {
        touch();
    }
}

void HeadState::setWifi(bool up, int rssi) {
    if (wifiUp_ == up && rssi_ == rssi) return;
    wifiUp_ = up;
    rssi_ = rssi;
    touch();
}

int HeadState::serverMainChannelId() const {
    if (!snapshot_.valid) return -1;
    return snapshot_.activeChannel;
}

const Channel* HeadState::channelById(int id) const {
    if (id < 0) return nullptr;
    return snapshot_.findChannel(id);
}

int HeadState::mainBandIndex() const {
    return snapshot_.txSide == "B" ? 1 : 0;
}

std::string HeadState::otherMainSide() const {
    return mainBandIndex() == 0 ? "B" : "A";
}

void HeadState::onSnapshot(const Snapshot& snapshot, uint32_t nowMs) {
    snapshot_ = snapshot;
    touch();

    if (!snapshot.error.empty()) {
        message(snapshot.error, nowMs);
    }

    const bool opRunning = snapshot.operation.present && snapshot.operation.state == "running";
    const bool opDone = snapshot.operation.present &&
                        (snapshot.operation.state == "done" || snapshot.operation.state == "error");

    if (busy_) {
        const bool matchingAction = opRunning &&
            (busyChannelOp_ ? (snapshot.operation.action == "select" ||
                               snapshot.operation.action == "set_watch_channel")
                            : snapshot.operation.action == busyAction_);
        if (matchingAction) busySawRunning_ = true;

        if (busyChannelOp_) {
            const int mainNow = serverMainChannelId();
            if (mainNow == busyTarget_) {
                // 若等待回读期间用户又转了旋钮，保留新的预览并让 tick 继续提交。
                if (previewId_ == busyTarget_) {
                    previewId_ = -1;
                    knobDeadline_ = 0;
                }
                finishBusy(true, nowMs);
            } else if (busySawRunning_ && opDone) {
                if (snapshot.operation.state == "error" && !snapshot.operation.message.empty()) {
                    message(snapshot.operation.message, nowMs);
                } else {
                    message("CH SWITCH FAILED - REVERTED", nowMs);
                }
                previewId_ = -1;
                knobDeadline_ = 0;
                finishBusy(false, nowMs);
            }
        } else if (busySawRunning_ && opDone) {
            if (snapshot.operation.state == "error" && !snapshot.operation.message.empty()) {
                message(snapshot.operation.message, nowMs);
            }
            finishBusy(snapshot.operation.state == "done", nowMs);
        }

        if (busy_ && opRunning && !snapshot.operation.message.empty()) {
            message_ = snapshot.operation.message;
            messageUntil_ = nowMs + MESSAGE_HOLD_MS;
        }
    }

    // 以服务端状态为准修正本地 PTT 瞬态：没有远程 PTT 时清除残留。
    if (!snapshot.remotePtt && !snapshot.radioInTx && !pttRequested_) {
        if (pttActive_) {
            pttActive_ = false;
            touch();
        }
    }
}

void HeadState::onPtt(bool active, uint32_t nowMs) {
    pttActive_ = active;
    if (active) {
        message("TX ACTIVE", nowMs);
    } else {
        pttRequested_ = false;
        message("TX ENDED", nowMs);
    }
    touch();
}

void HeadState::onOk(const std::string& text, uint32_t nowMs) {
    if (busy_) {
        const bool channelOp = busyChannelOp_;
        finishBusy(true, nowMs);
        if (channelOp) previewId_ = -1;
    }
    if (!text.empty()) message(text, nowMs);
}

void HeadState::onError(const std::string& text, uint32_t nowMs) {
    const bool wasBusy = busy_;
    finishBusy(false, nowMs);
    previewId_ = -1;
    knobDeadline_ = 0;
    pttRequested_ = false;
    pttActive_ = false;
    if (!text.empty()) {
        message(text, nowMs);
    } else if (wasBusy) {
        message("OP FAILED", nowMs);
    }
    touch();
}

void HeadState::onKnob(int delta, uint32_t nowMs) {
    if (delta == 0) return;
    if (locked_) {
        message("PANEL LOCKED - PRESS LOCK", nowMs);
        return;
    }
    if (!linkUp_ || !snapshot_.valid || !snapshot_.ready) {
        message("RADIO NOT READY", nowMs);
        return;
    }
    if (pttActive_ || pttRequested_) {
        message("BUSY TX - CANNOT TUNE", nowMs);
        return;
    }
    const int n = static_cast<int>(snapshot_.channels.size());
    if (n == 0) {
        message("NO CHANNELS", nowMs);
        return;
    }

    const int base = previewId_ >= 0 ? previewId_ : serverMainChannelId();
    int idx = -1;
    for (int i = 0; i < n; ++i) {
        if (snapshot_.channels[i].id == base) {
            idx = i;
            break;
        }
    }

    const int step = delta > 0 ? 1 : -1;
    int selected = -1;
    if (idx < 0) {
        // 当前工作信道不在列表里：从列表一端找第一个非空信道。
        for (int k = 0; k < n; ++k) {
            const int j = step > 0 ? k : (n - 1 - k);
            if (!snapshot_.channels[j].empty) {
                selected = snapshot_.channels[j].id;
                break;
            }
        }
    } else {
        for (int k = 1; k <= n; ++k) {
            const int j = ((idx + step * k) % n + n) % n;
            if (!snapshot_.channels[j].empty) {
                selected = snapshot_.channels[j].id;
                break;
            }
        }
    }
    if (selected < 0) return;  // 全部为空信道
    if (selected == base && previewId_ < 0) return;

    previewId_ = selected;
    knobDeadline_ = nowMs + KNOB_DEBOUNCE_MS;
    touch();
}

void HeadState::onKnobPress(uint32_t nowMs) {
    if (locked_) {
        message("PANEL LOCKED - PRESS LOCK", nowMs);
        return;
    }
    message("KNOB PRESS UNBOUND (M1)", nowMs);
}

void HeadState::onKeyDown(Key key, uint32_t nowMs) {
    switch (key) {
        case Key::Lock:
            locked_ = !locked_;
            message(locked_ ? "PANEL LOCKED (PTT OK)" : "PANEL UNLOCKED", nowMs);
            return;
        case Key::Mute:
            muted_ = !muted_;
            message(muted_ ? "LOCAL MUTE (M1 NO AUDIO)" : "LOCAL UNMUTE", nowMs);
            return;
        case Key::Ptt: {
            if (!linkUp_) {
                message("N1 OFFLINE", nowMs);
                return;
            }
            if (!snapshot_.valid || !snapshot_.ready) {
                message("RADIO NOT READY", nowMs);
                return;
            }
            if (!snapshot_.txEnabled) {
                message("TX DISABLED ON SERVER", nowMs);
                return;
            }
            if (pttRequested_ || pttActive_) return;
            pttRequested_ = true;
            enqueue(cmdPttStart());
            message("PTT REQUEST...", nowMs);
            return;
        }
        default:
            break;
    }

    if (locked_) {
        message("PANEL LOCKED - PRESS LOCK", nowMs);
        return;
    }
    if (!linkUp_ || !snapshot_.valid || !snapshot_.ready) {
        message("RADIO NOT READY", nowMs);
        return;
    }
    if (pttActive_ || pttRequested_) {
        message("BUSY TX - LOCKED OUT", nowMs);
        return;
    }
    if (busy_) {
        message("RADIO BUSY - WAIT", nowMs);
        return;
    }

    switch (key) {
        case Key::Ab: {
            cancelPreview();
            const std::string other = otherMainSide();
            if (snapshot_.dualWatch) {
                enqueue(cmdSelectTxVfo(other));
                beginBusy("select_tx_vfo", nowMs);
                message("SET TX VFO " + other + "...", nowMs);
            } else {
                const std::string target = snapshot_.txSide == "B" ? "A" : "B";
                enqueue(cmdSelectSingleWatch(target));
                beginBusy("select_single_watch", nowMs);
                message("SINGLE WATCH " + target + "...", nowMs);
            }
            break;
        }
        case Key::Dw: {
            cancelPreview();
            const bool target = !snapshot_.dualWatch;
            enqueue(cmdDualWatch(target));
            beginBusy("dual_watch", nowMs);
            message(target ? "DUAL WATCH ON..." : "DUAL WATCH OFF...", nowMs);
            break;
        }
        case Key::Low: {
            const int mainCh = serverMainChannelId();
            const Channel* ch = channelById(mainCh);
            if (!ch) {
                message("CHANNEL UNKNOWN", nowMs);
                return;
            }
            const std::string next = nextPower(ch->power);
            enqueue(cmdPower(mainCh, next));
            beginBusy("power", nowMs);
            message("PWR " + powerLabel(next) + "...", nowMs);
            break;
        }
        case Key::VfoMr:
            message("VFO DISABLED IN M1 (MR ONLY)", nowMs);
            break;
        default:
            break;
    }
}

void HeadState::onKeyUp(Key key, uint32_t nowMs) {
    if (key != Key::Ptt) return;
    if (!pttRequested_ && !pttActive_) return;
    enqueue(cmdPttStop());
    pttRequested_ = false;
    message("PTT RELEASE", nowMs);
}

void HeadState::tick(uint32_t nowMs) {
    if (!message_.empty() && static_cast<int32_t>(nowMs - messageUntil_) >= 0) {
        message_.clear();
        touch();
    }

    if (busy_ && nowMs - busySince_ >= OP_TIMEOUT_MS) {
        previewId_ = -1;
        knobDeadline_ = 0;
        finishBusy(false, nowMs);
        message("OP TIMEOUT - CHECK RADIO", nowMs);
    }

    if (previewId_ >= 0 && !busy_ && static_cast<int32_t>(nowMs - knobDeadline_) >= 0) {
        const int target = previewId_;
        if (target == serverMainChannelId()) {
            previewId_ = -1;
            knobDeadline_ = 0;
            touch();
            return;
        }
        if (!linkUp_ || !snapshot_.valid || !snapshot_.ready || pttActive_ || pttRequested_) {
            previewId_ = -1;
            knobDeadline_ = 0;
            touch();
            return;
        }
        if (snapshot_.dualWatch) {
            const std::string side = mainBandIndex() == 1 ? "B" : "A";
            enqueue(cmdSetWatchChannel(side, target));
            beginBusy("set_watch_channel", nowMs, target);
        } else {
            enqueue(cmdSelectChannel(target));
            beginBusy("select", nowMs, target);
        }
        message("SWITCH CHANNEL...", nowMs);
    }
}

void HeadState::buildBand(BandView& out, int sideIndex, int channelId, bool main,
                          uint32_t /*nowMs*/) const {
    out = BandView();
    out.main = main;
    out.visible = true;
    out.channelId = channelId;

    int shownId = channelId;
    if (main && previewId_ >= 0) {
        shownId = previewId_;
        out.preview = true;
    }

    const Channel* ch = channelById(shownId);
    char label[16];
    if (shownId >= 0) {
        snprintf(label, sizeof(label), "CH %02d%s", shownId + 1, out.preview ? "*" : "");
        out.channelLabel = label;
    } else {
        out.channelLabel = "CH --";
    }

    if (ch && !ch->empty && ch->rx > 0.0) {
        out.empty = false;
        out.frequency = formatFrequency(ch->rx);
        out.name = asciiName(ch->name);
        out.power = powerLetter(ch->power);
        out.split = std::fabs(ch->rx - ch->tx) > 0.0005;
    } else {
        out.empty = true;
        out.frequency = "---.---";
        out.name = ch && !ch->name.empty() ? asciiName(ch->name) : "";
    }

    if (snapshot_.dualWatch) {
        if (sideIndex == 0) {
            out.receiving = snapshot_.rxSide.find('A') != std::string::npos;
        } else {
            out.receiving = snapshot_.rxSide.find('B') != std::string::npos;
        }
    } else if (main) {
        out.receiving = snapshot_.radioInRx;
    }

    if (main) {
        out.tx = pttActive_ || pttRequested_ || snapshot_.remotePtt || snapshot_.radioInTx;
    }
}

UiView HeadState::view() const {
    UiView v;
    v.wifiUp = wifiUp_;
    v.online = linkUp_;
    v.locked = locked_;
    v.muted = muted_;
    v.busy = busy_;
    v.message = message_;
    v.mode = "MR";
    v.ptt = pttActive_ || pttRequested_ || (snapshot_.valid && (snapshot_.remotePtt || snapshot_.radioInTx));

    if (snapshot_.valid) {
        v.gateway = snapshot_.connected;
        v.ready = snapshot_.ready;
        v.txEnabled = snapshot_.txEnabled;
        v.dualWatch = snapshot_.dualWatch;
        v.opState = snapshot_.operation.present ? snapshot_.operation.state : "";

        const int mainIdx = mainBandIndex();
        int ids[2] = {-1, -1};
        if (snapshot_.dualWatch) {
            ids[0] = snapshot_.channelA;
            ids[1] = snapshot_.channelB;
        } else {
            ids[mainIdx] = snapshot_.activeChannel;
            ids[1 - mainIdx] = snapshot_.channelB;
        }
        buildBand(v.bands[0], 0, ids[0], mainIdx == 0, 0);
        buildBand(v.bands[1], 1, ids[1], mainIdx == 1, 0);
    } else {
        v.bands[0].visible = true;
        v.bands[1].visible = true;
        v.bands[0].frequency = "---.---";
        v.bands[1].frequency = "---.---";
    }
    return v;
}

}  // namespace head
