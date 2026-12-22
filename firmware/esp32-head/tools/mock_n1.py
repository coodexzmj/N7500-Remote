#!/usr/bin/env python3
"""Minimal mock of the N7500 control plane (/login + /control) for desk testing.

Usage:
    python tools/mock_n1.py --port 8081

Then point include/head_config.h at this PC's LAN IP:8081 with HEAD_N1_TLS 0.
Login accepts any username/password and returns a fake session cookie.
The snapshot / command semantics mirror server/app.py closely enough to validate
the M1 firmware state machine without a radio.
"""
import argparse
import asyncio
import json
import secrets
import time

from aiohttp import web

CHANNELS = [
    {"id": 0, "name": "BR4AA", "rx": 145.775, "tx": 145.775, "tx_disable": False,
     "power": "high", "empty": False},
    {"id": 1, "name": "LOCAL", "rx": 433.500, "tx": 433.500, "tx_disable": False,
     "power": "low", "empty": False},
    {"id": 2, "name": "SAT", "rx": 145.900, "tx": 438.800, "tx_disable": False,
     "power": "medium", "empty": False},
    {"id": 3, "name": "", "rx": 0, "tx": 0, "tx_disable": False,
     "power": "high", "empty": True},
]

STATE = {
    "dual": True,
    "channel_a": 0,
    "channel_b": 1,
    "selected_vfo": 1,  # 1 = A, 2 = B
    "squelch": 9,
    "operation": None,
    "remote_ptt": False,
    "rx_side": "",
    "single_watch_side": "A",
}

CLIENTS = set()


def channel_by_id(channel_id):
    for ch in CHANNELS:
        if ch["id"] == channel_id:
            return ch
    return None


def active_channel():
    if STATE["dual"]:
        return STATE["channel_b"] if STATE["selected_vfo"] == 2 else STATE["channel_a"]
    return STATE["channel_a"]


def tx_side():
    if STATE["dual"]:
        return "B" if STATE["selected_vfo"] == 2 else "A"
    return STATE["single_watch_side"]


def snapshot():
    active = active_channel()
    op = STATE["operation"]
    return {
        "type": "status",
        "connected": True,
        "ready": True,
        "tx_enabled": True,
        "remote_ptt": STATE["remote_ptt"],
        "error": "",
        "radio": {
            "is_in_tx": False,
            "is_in_rx": False,
            "squelch_open": False,
            "selected_vfo": STATE["selected_vfo"],
            "dual_watch": STATE["dual"],
            "channel": active,
            "rssi_raw": 4,
        },
        "settings": {
            "channel_a": STATE["channel_a"],
            "channel_b": STATE["channel_b"],
            "selected_vfo": STATE["selected_vfo"],
            "dual_watch": STATE["dual"],
            "squelch_level": STATE["squelch"],
            "scan": False,
            "tail_elim": True,
        },
        "active_channel": active,
        "dual_watch": STATE["dual"],
        "single_watch_side": STATE["single_watch_side"],
        "tx_channel": active,
        "tx_side": tx_side(),
        "rx_channel": active,
        "rx_side": STATE["rx_side"],
        "operation": op,
        "channels": CHANNELS,
    }


async def broadcast(msg):
    for ws in list(CLIENTS):
        try:
            await ws.send_json(msg)
        except Exception:
            CLIENTS.discard(ws)


async def fake_operation(action, channel_id, mutate, message):
    op = {"id": secrets.token_hex(8), "action": action, "channel": channel_id,
          "state": "running", "message": "正在等待电台确认…"}
    STATE["operation"] = op
    await broadcast(snapshot())
    await asyncio.sleep(0.4)
    mutate()
    op = dict(op, state="done", message=message)
    STATE["operation"] = op
    await broadcast(snapshot())
    for ws in list(CLIENTS):
        try:
            await ws.send_json({"type": "ok", "message": message})
        except Exception:
            pass


async def handle_command(ws, data):
    action = data.get("type")
    if action == "ping":
        await ws.send_json({"type": "pong", "sent": data.get("sent")})
        return
    if action == "ptt_start":
        if STATE["remote_ptt"]:
            await ws.send_json({"type": "error", "message": "PTT 已被占用"})
            return
        STATE["remote_ptt"] = True
        await ws.send_json({"type": "ptt", "active": True})
        # Mirror server watchdog: no uplink audio in M1 -> release after ~1s.
        async def watchdog():
            await asyncio.sleep(1.2)
            if STATE["remote_ptt"]:
                STATE["remote_ptt"] = False
                await ws.send_json({"type": "ptt", "active": False})
                await ws.send_json({"type": "error", "message": "超过 1 秒没有收到麦克风音频，已自动停止发射"})
        asyncio.create_task(watchdog())
        return
    if action == "ptt_stop":
        if STATE["remote_ptt"]:
            STATE["remote_ptt"] = False
            await ws.send_json({"type": "ptt", "active": False})
        return
    if action == "ptt_keepalive":
        return
    if action == "select":
        ch = int(data["channel"])
        if not (0 <= ch < len(CHANNELS)) or CHANNELS[ch]["empty"]:
            await ws.send_json({"type": "error", "message": "信道编号无效"})
            return
        if STATE["dual"]:
            side = tx_side()
            if side == "A":
                await fake_operation(action, ch, lambda: STATE.update(channel_a=ch), f"已切换 A 路到 {ch + 1}")
            else:
                await fake_operation(action, ch, lambda: STATE.update(channel_b=ch), f"已切换 B 路到 {ch + 1}")
        else:
            await fake_operation(action, ch, lambda: STATE.update(channel_a=ch), f"已切换到第 {ch + 1} 信道")
        return
    if action == "set_watch_channel":
        side = str(data["side"]).upper()
        ch = int(data["channel"])
        key = "channel_a" if side == "A" else "channel_b"
        await fake_operation(action, ch, lambda: STATE.update({key: ch}), f"{side} 路已切到第 {ch + 1} 信道")
        return
    if action == "select_tx_vfo":
        vfo = str(data["vfo"]).upper()
        if not STATE["dual"]:
            await ws.send_json({"type": "error", "message": "单守模式请使用 select_single_watch"})
            return
        await fake_operation(action, active_channel(),
                             lambda: STATE.update(selected_vfo=1 if vfo == "A" else 2),
                             f"PTT 主发射已切到 VFO {vfo}")
        return
    if action == "select_single_watch":
        side = str(data["side"]).upper()
        if STATE["dual"]:
            await ws.send_json({"type": "error", "message": "请先关闭双守候"})
            return
        await fake_operation(action, STATE["channel_a"],
                             lambda: STATE.update(single_watch_side=side), f"单守线路已切到 {side}")
        return
    if action == "dual_watch":
        enabled = data.get("enabled") is True
        await fake_operation(action, active_channel(), lambda: STATE.update(dual=enabled),
                             "双守候已开启" if enabled else "双守候已关闭")
        return
    if action == "power":
        ch = channel_by_id(int(data["channel"]))
        level = data.get("level")
        if ch is None or level not in ("low", "medium", "high"):
            await ws.send_json({"type": "error", "message": "功率档位无效"})
            return
        await fake_operation(action, ch["id"], lambda: ch.update(power=level), f"功率已设为 {level}")
        return
    await ws.send_json({"type": "error", "message": f"未知命令: {action}"})


async def login(request):
    data = await request.json()
    print(f"[login] user={data.get('username')} from={request.remote}")
    response = web.json_response({"ok": True, "user": data.get("username"), "role": "user",
                                  "perms": {"ptt": True, "settings": True}})
    response.set_cookie("session", "mock-" + secrets.token_hex(8), httponly=True, samesite="Strict")
    return response


async def control(request):
    origin = request.headers.get("Origin", "")
    if not origin or origin.split("://", 1)[-1] != request.host:
        raise web.HTTPForbidden(text="Origin mismatch")
    cookie = request.cookies.get("session", "")
    ws = web.WebSocketResponse(heartbeat=10)
    await ws.prepare(request)
    if not cookie.startswith("mock-"):
        await ws.close(code=1008, message=b"Login required")
        return ws
    CLIENTS.add(ws)
    print(f"[ws] client connected from {request.remote}")
    await ws.send_json(snapshot())
    try:
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    await ws.send_json({"type": "error", "message": "bad json"})
                    continue
                print(f"[cmd] {json.dumps(data, ensure_ascii=False)}")
                if data.get("type") != "ping":
                    asyncio.create_task(handle_command(ws, data))
    finally:
        CLIENTS.discard(ws)
        print(f"[ws] client disconnected from {request.remote}")
    return ws


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8081)
    args = parser.parse_args()

    app = web.Application()
    app.router.add_post("/login", login)
    app.router.add_get("/control", control)
    print(f"mock N1 listening on http://{args.host}:{args.port} (Ctrl+C to stop)")
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
