import os

# The N1 box has weak CPU cores: OpenBLAS/OpenMP multi-thread workers spin
# during tail-signal decoding and starve live RX audio. Must be set before
# numpy is imported anywhere below.
for _threads_var in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS',
                     'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ.setdefault(_threads_var, '1')

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import shlex
import time
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web, WSMsgType
from protocol import GaiaParser, AudioParser, gaia, audio_data, status_dict, decode_channel, channel_power, empty_channel, patch_channel_power, patch_channel_settings, patch_dual_watch, patch_selected_vfo, patch_channel_slot, patch_squelch_level, patch_tail_elim, bss_settings_dict, patch_bss_settings, encode_sub_audio, sub_audio_json, settings_dict, patch_active_channel, patch_watch_channel, UNSET, END, p
from audio import SbcDecoder, SbcEncoder, Recorder, RATE, uplink_pcm, export_wav, export_opus
from analysis_process import AnalysisProcess
from transcribe import Transcriber
from streaming import AudioSubscriber, VoiceEncoder, PACKET_BYTES
from signal_monitor import SignalMonitor
from tnc import (TncReassembler, decode_fragment, encode_ax25_ui,
                 frame_to_aprs_event, split_tnc_frame, EVENT_DATA_RXD,
                 GAIA_HT_SEND_DATA, GAIA_REGISTER_NOTIFICATION)
from igate import IgateClient
from tailscale_manager import TailscaleManager
from morse import morse_for_recording
import htcloud
from auth import (UserStore, Sessions, permissions_of, valid_name, valid_password,
                  PERMISSION_LABELS, MIN_PASSWORD, MAX_PASSWORD, SESSION_TTL,
                  MAX_SESSIONS_PER_USER, SessionLimitReached,
                  session_ttl_options, format_session_ttl)
from audit import AuditLog, short_ua

LOG = logging.getLogger('n7500')
ROOT = Path(__file__).parent
SERVER_VERSION = '0.5.16-n21'
# 松开 PTT 后电台切回接收的瞬间，扬声器会出一段满幅静噪/切换爆音（实测约 0.11–0.14 s，
# 被录成独立的 rx 短片）。丢弃这个窗口内的接收音频，监听与录音都不再出现「尾音」。
RX_TAIL_GUARD = 0.35



def update_env_value(path, key, value):
    """Atomically persist a setting with shell-safe quoting and owner-only permissions."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f'{path} 不存在')
    lines = path.read_text(encoding='utf-8').splitlines()
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(key + '='):
            lines[index] = f'{key}={shlex.quote(str(value))}'
            replaced = True
            break
    if not replaced:
        lines.append(f'{key}={shlex.quote(str(value))}')
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    temporary.chmod(0o600)
    os.replace(temporary, path)


def valid_token(token):
    return (isinstance(token, str) and 6 <= len(token) <= 32
            and token.isprintable() and not any(c.isspace() for c in token))


def valid_gateway_token(token):
    # 手机网关 App 自己生成的密钥形如 `<16 位设备标识>:<48 位随机串>`，最长 79 位，
    # 控制台密钥才限 32 位；这里单独放宽，否则 App 换过密钥后网关会一直 401。
    return (isinstance(token, str) and 6 <= len(token) <= 128
            and token.isprintable() and not any(c.isspace() for c in token))


class Radio:
    def __init__(self, data_dir, tx_enabled=False, analyzer=None, on_event=None, igate=None):
        self.igate = igate
        self.gateway = None
        self.clients = set()
        self.head_clients = set()
        self.head_last = {}
        self.client_labels = {}
        self.listeners = set()
        self.ready = False
        self.tx_enabled = tx_enabled
        self.status = {}
        self.info = {}
        self.channels = {}
        self.settings = {}
        self.bss = {}
        self.bss_raw = b''
        self.single_watch_side = 'A'
        self.last_operation = {}
        self.pending = {}
        self.rpc_lock = asyncio.Lock()
        self.operation_lock = asyncio.Lock()
        self.ptt_lock = asyncio.Lock()
        self.owner = None
        self.started = self.last_pcm = self.last_lease = 0
        self.tx_samples = 0
        self.tx_end_at = 0.0     # 最近一次松开 PTT 的时刻（monotonic），用于屏蔽接收爆音
        self.last_rx = 0
        self.armed = asyncio.Event()
        self._rx_lock = asyncio.Lock()
        self.recording = True
        self.error = ''
        self.recorder = Recorder(Path(data_dir) / 'recordings')
        self.transcriber = Transcriber(Path(data_dir))
        self.backups = Path(data_dir) / 'backups'
        self.backups.mkdir(parents=True, exist_ok=True)
        self.regions_file = Path(data_dir) / 'channel_regions.json'
        self.regions = self._load_regions()
        self.operator_file = Path(data_dir) / 'operator_state.json'
        self.operator = self._load_operator()
        self.aprs_watch = False
        self.aprs_channel = None
        self.aprs_saved = None
        self.signal_monitor = SignalMonitor(analyzer=analyzer, on_event=on_event)
        self.tnc_reassembler = TncReassembler()
        self.tnc_frames = 0
        self.tnc_last = None
        self._signal_revision = 0
        self.reset_parsers()

    def _load_regions(self):
        try:
            data = json.loads(self.regions_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(key): str(value).strip()[:20] for key, value in data.items()
                if isinstance(value, str) and value.strip()}

    def set_region(self, channel_id, region):
        """Store the area label for a channel. Regions never touch the radio."""
        text = (region or '').strip()[:20]
        key = str(int(channel_id))
        if text:
            self.regions[key] = text
        else:
            self.regions.pop(key, None)
        with contextlib.suppress(OSError):
            self.regions_file.write_text(
                json.dumps(self.regions, ensure_ascii=False, indent=1), encoding='utf-8')
        return self.regions.get(key, '')

    # -- 操作状态记忆 ---------------------------------------------------------
    # 这些参数是写在电台工作状态里的，网关 App 断线重连（或电台断电重连）
    # 之后固件会回到自己的基础状态，页面再进来就“复位”了。这里把操作员最近
    # 一次设定落盘，等网关重新初始化完成后再放回去。
    def _load_operator(self):
        try:
            data = json.loads(self.operator_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_operator(self):
        try:
            self.operator_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.operator_file.with_name(self.operator_file.name + '.tmp')
            temporary.write_text(json.dumps(self.operator or {}, ensure_ascii=False, indent=1) + '\n',
                                 encoding='utf-8')
            with contextlib.suppress(OSError):
                os.chmod(str(temporary), 0o600)
            os.replace(temporary, self.operator_file)
        except OSError as exc:
            LOG.warning('无法保存操作状态：%s', exc)

    def remember_operator(self):
        """把当前可恢复的状态写进 operator_state.json（电台未就绪时不动）。"""
        if not self.ready:
            return
        state = {
            'version': 1,
            'restore': bool(self.operator.get('restore', True)),
            'squelch': self.settings.get('squelch_level'),
            'dual_watch': bool(self.settings.get('dual_watch')),
            'channel_a': self.settings.get('channel_a'),
            'channel_b': self.settings.get('channel_b'),
            'selected_vfo': self.settings.get('selected_vfo'),
            'single_watch_side': self.single_watch_side,
            'aprs_watch': bool(self.aprs_watch),
            'recording': bool(self.recording),
            'saved': int(time.time()),
        }
        if state == self.operator:
            return
        self.operator = state
        self._save_operator()

    def set_operator_restore(self, enabled):
        self.operator = dict(self.operator or {}, version=1, restore=bool(enabled))
        self._save_operator()

    def operator_summary(self):
        saved = self.operator or {}
        if not saved:
            return ''
        parts = []
        if saved.get('dual_watch'):
            parts.append('双守候')
        elif str(saved.get('single_watch_side')) == 'B':
            parts.append('单守 B')
        else:
            parts.append('单守 A')
        sides = []
        for side, key in (('A', 'channel_a'), ('B', 'channel_b')):
            value = saved.get(key)
            if type(value) is int:
                sides.append(f'{side}{value + 1}')
        if sides:
            parts.append('/'.join(sides))
        if type(saved.get('squelch')) is int:
            parts.append(f'禁噪{saved["squelch"]}')
        if saved.get('selected_vfo') in (1, 2):
            parts.append('PTT VFO ' + ('A' if saved['selected_vfo'] == 1 else 'B'))
        if saved.get('aprs_watch'):
            parts.append('APRS 守候')
        if saved.get('recording') is False:
            parts.append('不录音')
        return ' · '.join(parts)

    async def restore_operator(self):
        """网关重新连上后，把上次的操作状态放回电台。返回已恢复的项目名。"""
        saved = self.operator or {}
        if not saved or saved.get('restore', True) is False or not self.ready:
            return []
        count = self.info.get('channel_count') or 0

        def usable(value):
            return type(value) is int and 0 <= value < count

        applied = []

        async def step(label, coroutine):
            try:
                await coroutine
            except Exception:
                LOG.warning('恢复「%s」失败', label, exc_info=True)
            else:
                applied.append(label)

        squelch = saved.get('squelch')
        if type(squelch) is int and squelch != self.settings.get('squelch_level'):
            await step('禁噪', self.set_squelch(squelch))

        want_dual = saved.get('dual_watch')
        if isinstance(want_dual, bool) and bool(self.settings.get('dual_watch')) is not want_dual:
            await step('双守候', self.set_dual_watch(want_dual))

        channel_a, channel_b = saved.get('channel_a'), saved.get('channel_b')
        if usable(channel_a) and channel_a != self.settings.get('channel_a'):
            await step('A 路信道', self.set_watch_channel('A', channel_a))
        if usable(channel_b) and channel_b != self.settings.get('channel_b'):
            await step('B 路信道', self.set_watch_channel('B', channel_b))

        if self.settings.get('dual_watch'):
            vfo = 'B' if saved.get('selected_vfo') == 2 else 'A'
            if (1 if vfo == 'A' else 2) != self.settings.get('selected_vfo'):
                await step('PTT VFO', self.select_tx_vfo(vfo))
        else:
            side = 'B' if str(saved.get('single_watch_side')).upper() == 'B' else 'A'
            if side != self.single_watch_side:
                await step('单守线路', self.select_single_watch(side))

        if saved.get('aprs_watch') is True and not self.aprs_watch:
            await step('APRS 守候', self.set_aprs_watch(True))

        if isinstance(saved.get('recording'), bool):
            self.recording = saved['recording']
        return applied

    def reset_parsers(self):
        self.last_rx = 0
        self.gaia = GaiaParser()
        self.tnc_reassembler.reset()
        self.audio = AudioParser()
        self.decoder = SbcDecoder()
        self.encoder = None
        self.playback_buffer=b''
        self.voice_encoder=None

    def snapshot(self):
        active = self.active_channel()
        rx_channel = self.status.get('channel')
        dual = bool(self.settings.get('dual_watch'))
        # PTT side: dual watch transmits on the selected VFO, single watch on the
        # line the operator picked (the firmware only holds one working slot).
        if dual:
            tx_side = 'B' if self.settings.get('selected_vfo') == 2 else 'A'
        else:
            tx_side = 'B' if self.single_watch_side == 'B' else 'A'
        rx_side = None
        if dual and type(rx_channel) is int:
            channel_a = self.settings.get('channel_a')
            channel_b = self.settings.get('channel_b')
            if rx_channel == channel_a and rx_channel == channel_b:
                rx_side = 'A/B'
            elif rx_channel == channel_a:
                rx_side = 'A'
            elif rx_channel == channel_b:
                rx_side = 'B'
        return dict(type='status', connected=self.gateway is not None, ready=self.ready,
                    tx_enabled=self.tx_enabled, remote_ptt=self.owner is not None,
                    recording=self.recording, error=self.error, radio=self.status,
                    info=self.info, settings=self.settings, active_channel=active,
                    dual_watch=dual, single_watch_side=self.single_watch_side,
                    tx_channel=active, tx_side=tx_side,
                    rx_channel=rx_channel, rx_side=rx_side,
                    operation=self.last_operation,
                    channel_count=self.info.get('channel_count', len(self.channels)),
                    regions=self.regions,
                    aprs_watch=self.aprs_watch, aprs_channel=self.aprs_channel,
                    channels=list(self.channels.values()),
                    operator=self.operator or {},
                    operator_summary=self.operator_summary(),
                    monitor=self._monitor_snapshot(),
                    igate=self.igate.status() if self.igate else None)

    def _monitor_snapshot(self):
        monitor = self.signal_monitor.snapshot()
        monitor['tnc_frames'] = self.tnc_frames
        return monitor

    async def set_tx_enabled(self, enabled):
        enabled = bool(enabled)
        if not enabled:
            await self.stop_ptt()
        self.tx_enabled = enabled
        await self.broadcast(self.snapshot())

    def active_channel(self):
        # doubleChannel is the firmware selected VFO: 0=single/A, 1=A, 2=B.
        # currChId reports the side currently receiving, not the transmit side.
        key = 'channel_b' if self.settings.get('selected_vfo') == 2 else 'channel_a'
        channel = self.settings.get(key)
        return channel if type(channel) is int else self.status.get('channel')

    async def _write_settings(self, payload, original, action, verify):
        backup = dict(settings_hex=original.hex(), action=action, time=time.time())
        (self.backups / f'{time.time_ns()}-settings-{action}.json').write_text(
            json.dumps(backup), encoding='utf-8')
        await self.rpc(11, payload)
        deadline = time.monotonic() + 4
        while True:
            await self.read_settings()
            self.status = status_dict(await self.rpc(20))
            if verify(self.settings):
                return
            if time.monotonic() >= deadline:
                raise RuntimeError('电台未确认设置写入，请重试')
            await asyncio.sleep(.15)

    async def set_dual_watch(self, enabled):
        enabled = bool(enabled)
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            original = await self.read_settings()
            original_a = self.settings.get('channel_a')
            original_b = self.settings.get('channel_b')
            original_selected = self.settings.get('selected_vfo')
            # In single-watch B mode the firmware still uses A as its only
            # active slot, so the web app swaps the two logical lines. Restore
            # the logical A/B order before enabling dual watch, and keep the
            # current line selected in the firmware.
            normalize_single_b = (enabled and not self.settings.get('dual_watch')
                                  and self.single_watch_side == 'B')
            payload = patch_dual_watch(original, enabled)
            expected_a, expected_b = original_a, original_b
            if normalize_single_b:
                payload = patch_channel_slot(patch_channel_slot(original, 'A', original_b), 'B', original_a)
                payload = patch_selected_vfo(patch_dual_watch(payload, True), 'B')
                expected_a, expected_b = original_b, original_a
            expected_selected = 0 if not enabled else (
                2 if normalize_single_b else
                original_selected if original_selected in (1, 2) else 1)
            await self._write_settings(
                payload, original, 'dual-watch',
                lambda settings: (
                    settings.get('dual_watch') == enabled
                    and settings.get('channel_a') == expected_a
                    and settings.get('channel_b') == expected_b
                    and settings.get('selected_vfo') == expected_selected
                    and not settings.get('scan')))
            self.single_watch_side = 'A'
            for channel_id in (original_a, original_b):
                if type(channel_id) is int:
                    await self.read_channel(channel_id)
            await self.broadcast(self.snapshot())

    async def select_single_watch(self, side):
        """Switch the active single-watch line while preserving both line channels.

        The firmware has no single-watch-B state: doubleChannel 0 always means
        A is active. To expose a real A/B switch without scanning, swap the A/B
        slots so the chosen logical line becomes the firmware's active A slot.
        """
        normalized = str(side).strip().upper()
        if normalized not in ('A', 'B'):
            raise ValueError('单守线路必须是 A 或 B')
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            original = await self.read_settings()
            if self.settings.get('dual_watch'):
                raise RuntimeError('请先关闭双守候，再切换单守 A/B 线路')
            original_a = self.settings.get('channel_a')
            original_b = self.settings.get('channel_b')
            if type(original_a) is not int or type(original_b) is not int:
                raise RuntimeError('电台未回报完整的 A/B 槽位，暂不能切换单守线路')
            changed = self.single_watch_side != normalized
            if not changed:
                await self.broadcast(self.snapshot())
                return dict(side=normalized, channel=self.active_channel(), changed=False,
                            tx_latched=False, radio_channel=self.status.get('channel'))
            payload = original
            expected_a, expected_b = original_a, original_b
            if changed:
                expected_a, expected_b = original_b, original_a
                payload = patch_channel_slot(patch_channel_slot(original, 'A', original_b), 'B', original_a)
            await self._write_settings(
                payload, original, 'select-single-watch',
                lambda settings: (
                    settings.get('dual_watch') is False
                    and settings.get('channel_a') == expected_a
                    and settings.get('channel_b') == expected_b
                    and settings.get('selected_vfo') == 0
                    and not settings.get('scan')))
            # Receive follows the swapped A slot, but single-watch firmware keeps
            # a separate working-channel latch for PTT. Re-latch it when it lags
            # behind, otherwise TX would stay on the previous line.
            self.status = status_dict(await self.rpc(20))
            tx_latched = False
            if self.status.get('channel') != expected_a:
                LOG.info('Single watch TX latch stale: radio=%s expected=%s; re-latching',
                         self.status.get('channel'), expected_a)
                tx_latched = await self._relatch_single_watch(expected_a, expected_b)
                self.status = status_dict(await self.rpc(20))
            self.single_watch_side = normalized
            for channel_id in (expected_a, expected_b):
                if type(channel_id) is int:
                    await self.read_channel(channel_id)
            await self.broadcast(self.snapshot())
            return dict(side=normalized, channel=self.active_channel(), changed=True,
                        tx_latched=tx_latched, radio_channel=self.status.get('channel'))

    async def _relatch_single_watch(self, expected_a, expected_b):
        """Move the firmware working channel back onto slot A after a slot swap.

        Some firmware builds keep PTT on the line they were last tuned to and do
        not follow an A/B slot swap while single watch (doubleChannel 0) is on.
        Entering dual watch with A selected and leaving it immediately makes the
        firmware re-latch A as the working channel; neither slot changes, and a
        failure is rolled back to single watch so receive keeps working.
        """
        try:
            current = await self.read_settings()
            await self._write_settings(
                patch_selected_vfo(patch_dual_watch(current, True), 'A'),
                current, 'single-watch-tx-latch',
                lambda settings: (
                    settings.get('dual_watch') is True
                    and settings.get('selected_vfo') == 1
                    and settings.get('channel_a') == expected_a
                    and settings.get('channel_b') == expected_b
                    and not settings.get('scan')))
            latest = await self.read_settings()
            await self._write_settings(
                patch_dual_watch(latest, False),
                latest, 'single-watch-tx-latch',
                lambda settings: (
                    settings.get('dual_watch') is False
                    and settings.get('channel_a') == expected_a
                    and settings.get('channel_b') == expected_b
                    and not settings.get('scan')))
            return True
        except Exception:
            LOG.exception('Single watch TX re-latch failed')
            with contextlib.suppress(Exception):
                latest = await self.read_settings()
                if latest and settings_dict(latest).get('dual_watch'):
                    await self._write_settings(
                        patch_dual_watch(latest, False), latest, 'single-watch-tx-latch',
                        lambda settings: settings.get('dual_watch') is False)
            return False

    async def select_tx_vfo(self, vfo):
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            normalized = str(vfo).strip().upper()
            if normalized not in ('A', 'B'):
                raise ValueError('VFO 必须是 A 或 B')
            original = await self.read_settings()
            original_a = self.settings.get('channel_a')
            original_b = self.settings.get('channel_b')
            expected = 1 if normalized == 'A' else 2
            payload = patch_selected_vfo(original, normalized)
            await self._write_settings(
                payload, original, 'select-tx-vfo',
                lambda settings: (
                    settings.get('selected_vfo') == expected
                    and settings.get('channel_a') == original_a
                    and settings.get('channel_b') == original_b
                    and not settings.get('scan')))
            await self.read_channel(self.active_channel())
            await self.broadcast(self.snapshot())

    async def set_watch_channel(self, side, channel_id):
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            normalized = str(side).strip().upper()
            if normalized not in ('A', 'B'):
                raise ValueError('信道槽位必须是 A 或 B')
            if type(channel_id) is not int or not 0 <= channel_id < self.info['channel_count']:
                raise ValueError('信道编号无效')
            original = await self.read_settings()
            original_a = self.settings.get('channel_a')
            original_b = self.settings.get('channel_b')
            selected = self.settings.get('selected_vfo')
            payload = patch_channel_slot(original, normalized, channel_id)
            await self._write_settings(
                payload, original, 'watch-channel',
                lambda settings: (
                    settings.get('channel_a') == (channel_id if normalized == 'A' else original_a)
                    and settings.get('channel_b') == (channel_id if normalized == 'B' else original_b)
                    and settings.get('selected_vfo') == selected
                    and not settings.get('scan')))
            await self.read_channel(channel_id)
            await self.broadcast(self.snapshot())

    @staticmethod
    def slim_snapshot(msg):
        """给 ESP32 机头的精简状态快照：只保留固件实际解析的字段。

        全量快照约 12 KB（32 个信道槽占 6.2 KB，其中 24 个是空槽；信号监控 3.4 KB），
        机头经 Tailscale Funnel 每秒收 2.2 条 ≈ 26 KB/s，把窄带下行塞满，快照滞后
        十几到二十几秒——旋钮/按键看不到反应，切信道 25 s 超时重发。
        这里裁到约 1.5 KB（只留非空信道、去掉 monitor/igate 等），机头回执 1 秒内到达。
        """
        if not isinstance(msg, dict) or msg.get('type') != 'status':
            return msg
        out = {}
        for key in ('type', 'connected', 'ready', 'tx_enabled', 'remote_ptt', 'error',
                    'active_channel', 'dual_watch', 'single_watch_side', 'tx_side',
                    'tx_channel', 'rx_channel', 'rx_side', 'operation', 'channel_count',
                    'aprs_watch', 'aprs_channel', 'settings', 'info'):
            if key in msg:
                out[key] = msg[key]
        radio = msg.get('radio') or {}
        out['radio'] = {k: radio.get(k) for k in
                        ('is_in_tx', 'is_in_rx', 'squelch_open', 'channel', 'rssi_raw')}
        channels = []
        for channel in msg.get('channels') or []:
            if channel.get('empty'):
                continue  # 空信道机头只需靠缺失判断为“空”，不必逐个下发
            channels.append({k: channel.get(k) for k in
                             ('id', 'name', 'rx', 'tx', 'tx_disable', 'power', 'empty',
                             'rx_sub_audio', 'tx_sub_audio', 'frequency_locked')})
        out['channels'] = channels
        return out

    async def broadcast(self, msg):
        clients = list(self.clients)
        if not clients:
            return
        slim_text = None
        now = time.monotonic()
        coros = []

        async def send_one(client, payload):
            try:
                if isinstance(payload, str):
                    await asyncio.wait_for(client.send_str(payload), 1.0)
                else:
                    await asyncio.wait_for(client.send_json(payload), 1.0)
            except (Exception, asyncio.TimeoutError) as exc:
                label = self.client_labels.get(client, '客户端')
                LOG.warning('WS 推送失败，断开 %s：%s %s', label, type(exc).__name__, exc)
                self.clients.discard(client)
                self.head_clients.discard(client)
                self.head_last.pop(client, None)
                with contextlib.suppress(Exception):
                    await client.close()

        for client in clients:
            payload = msg
            if client in self.head_clients:
                if slim_text is None:
                    # 紧凑序列化，和 control() 初始快照写法一致，便于按文本去重
                    slim_text = json.dumps(self.slim_snapshot(msg), ensure_ascii=False,
                                           separators=(',', ':'))
                last = self.head_last.get(client)
                # 机头：内容变了立即发；内容没变最多 1.5 秒补发一次（保活）
                if last is not None and last[0] == slim_text and now - last[1] < 1.5:
                    continue
                self.head_last[client] = (slim_text, now)
                payload = slim_text
            coros.append(send_one(client, payload))
        if coros:
            await asyncio.gather(*coros, return_exceptions=True)

    async def send(self, channel, data):
        gateway = self.gateway
        if gateway is None or gateway.closed:
            raise RuntimeError('手机网关未连接')
        await asyncio.wait_for(gateway.send_bytes(bytes([channel]) + data), .5)

    async def rpc(self, command, body=b''):
        async with self.rpc_lock:
            if not self.gateway:
                raise RuntimeError('手机网关未连接')
            future = asyncio.get_running_loop().create_future()
            self.pending[command] = future
            try:
                await self.send(1, gaia(command, body))
                reply = await asyncio.wait_for(future, 4)
                if not reply or reply[0] != 0:
                    raise RuntimeError(f'电台拒绝命令 {command}：{reply.hex()}')
                return reply[1:]
            except asyncio.TimeoutError:
                # Discard connection so a late ACK cannot satisfy the next RPC.
                if self.gateway:
                    await self.gateway.close(code=1011, message=b'Radio command timeout')
                raise RuntimeError(f'电台命令 {command} 超时，请检查 HT 是否占用蓝牙')
            finally:
                self.pending.pop(command, None)

    def control_received(self, data):
        for command, reply, body in self.gaia.feed(data):
            if reply:
                future = self.pending.get(command)
                if future and not future.done():
                    future.set_result(body)
            elif command == 9 and body:
                if body[0] == 1:
                    try:
                        self.status = status_dict(body[1:])
                    except ValueError:
                        LOG.warning('Unsupported radio status length: %s', len(body)-1)
                elif body[0] == EVENT_DATA_RXD:
                    self._on_tnc_data(body)

    def _on_tnc_data(self, body):
        """EVENT_NOTIFICATION/DATA_RXD: AX.25 frames decoded by the radio's TNC."""
        frame = self.tnc_reassembler.feed(decode_fragment(body))
        if frame is None:
            return
        event = frame_to_aprs_event(frame['data'], frame.get('channel_id'))
        if event is None:
            LOG.debug('Ignored non-APRS TNC frame: %s', frame['data'][:24].hex())
            return
        self.tnc_frames += 1
        self.tnc_last = event
        self.signal_monitor.add_event(event)
        LOG.info('电台内置 TNC 收到 APRS：%s', event['summary'])

    async def send_tnc_frame(self, frame, channel_id=None):
        """Transmit an AX.25 frame via HT_SEND_DATA (HtStation-compatible)."""
        if self.owner is not None or self.status.get('is_in_tx'):
            raise RuntimeError('电台正在发射，请稍后再发 APRS 报文')
        if channel_id is None:
            channel_id = (self.settings.get('channel_b') if self.aprs_watch
                          else self.active_channel())
        async with self.operation_lock:
            for payload in split_tnc_frame(frame, channel_id):
                deadline = time.monotonic() + 2.0
                while self.status.get('is_in_tx') or self.status.get('is_in_rx'):
                    if time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(.05)
                await self.rpc(GAIA_HT_SEND_DATA, payload)

    async def read_channel(self, channel_id):
        raw = await self.rpc(13, bytes([channel_id]))
        channel = decode_channel(raw)
        if channel.channel_id != channel_id:
            raise RuntimeError('电台返回的信道编号不一致')
        self.channels[channel_id] = dict(id=channel_id, name=channel.name_str,
                                         rx=channel.rx_freq, tx=channel.tx_freq,
                                         tx_disable=channel.tx_disable, power=channel_power(channel),
                                         power_locked=channel.fixed_tx_power,
                                         frequency_locked=channel.fixed_freq,
                                         rx_sub_audio=sub_audio_json(channel.rx_sub_audio),
                                         tx_sub_audio=sub_audio_json(channel.tx_sub_audio),
                                         empty=(channel.rx_freq == 0 and channel.tx_freq == 0
                                                and not channel.name_str))
        return channel, raw

    async def read_settings(self):
        raw=await self.rpc(10)
        self.settings=settings_dict(raw)
        return raw

    async def read_bss_settings(self):
        raw=await self.rpc(33, b'\x02')
        # N1 固件 33 号读回复的 50/52 字节块会少回首字节（首字节被 rpc 当回复状态剥掉），
        # 真机实测 49 字节：前面补 0 还原成完整块，写回时仍按完整块长度发送。
        if len(raw) in (49, 51):
            raw=b'\x00'+raw
        self.bss_raw=raw
        if len(raw) not in (50, 52):
            raise RuntimeError('未知的信令设置块长度：%s' % len(raw))
        self.bss=bss_settings_dict(raw)
        return raw

    async def write_bss_settings(self, changes):
        if not isinstance(changes, dict) or not changes:
            raise ValueError('缺少信令设置改动')
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            original=await self.read_bss_settings()
            payload=patch_bss_settings(original, changes)
            backup=dict(bss_hex=original.hex(), changes=changes, time=time.time())
            (self.backups / f'{time.time_ns()}-bss-signaling.json').write_text(
                json.dumps(backup, ensure_ascii=False), encoding='utf-8')
            await self.rpc(34, payload)
            deadline=time.monotonic() + 4
            while True:
                actual=await self.read_bss_settings()
                if actual == payload:
                    return
                if time.monotonic() >= deadline:
                    raise RuntimeError('电台未确认信令设置写入，请重试')
                await asyncio.sleep(.15)

    async def initialize(self):
        self.error = ''
        try:
            info = p.DevInfo.from_bytes(await self.rpc(4, b'\x03'))
            self.info = dict(product_id=info.product_id, firmware=info.soft_ver,
                             channel_count=info.channel_count, support_vfo=info.support_vfo,
                             support_medium_power=info.support_medium_power)
            await self.send(1, gaia(GAIA_REGISTER_NOTIFICATION, b'\x01'))
            await self.send(1, gaia(GAIA_REGISTER_NOTIFICATION, b'\x02'))
            self.status = status_dict(await self.rpc(20))
            await self.read_settings()
            # This program deliberately uses channel mode, preserving the other channel settings.
            await self.read_channel(self.active_channel())
            self.ready = True
            try:
                restored = await self.restore_operator()
                if restored:
                    LOG.info('网关重连后已恢复上次设置：%s', '、'.join(restored))
                elif not self.operator:
                    # 首次运行：把电台现在的状态记成基线，之后重连才有东西可恢复
                    self.remember_operator()
            except Exception:
                LOG.warning('恢复上次设置失败', exc_info=True)
            await self.broadcast(self.snapshot())
            for channel_id in range(info.channel_count):
                if channel_id not in self.channels:
                    await self.read_channel(channel_id)
                await asyncio.sleep(.03)
            while self.gateway is not None:
                previous_region = self.status.get('region')
                self.status = status_dict(await self.rpc(20))
                await self.read_settings()
                if previous_region != self.status.get('region'):
                    self.channels.clear()
                    for channel_id in range(info.channel_count):
                        await self.read_channel(channel_id)
                await self.read_channel(self.active_channel())
                await self.broadcast(self.snapshot())
                await asyncio.sleep(.5)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.ready = False
            self.error = str(exc)
            LOG.exception('Radio initialization / polling failed')
            await self.broadcast(self.snapshot())

    @staticmethod
    def frequency(value):
        value = float(value)
        if not math.isfinite(value) or not (136 <= value <= 174 or 400 <= value <= 480):
            raise ValueError('频率须在 136–174 或 400–480 MHz 内，并符合你的设备频段')
        return round(value, 6)

    async def tune(self, channel_id, rx, tx, power=UNSET, rx_sub_audio=UNSET,
                   tx_sub_audio=UNSET, name=UNSET, region=UNSET, switch=True):
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            rx, tx = self.frequency(rx), self.frequency(tx)
            if type(channel_id) is not int or not 0 <= channel_id < self.info['channel_count']:
                raise ValueError('信道编号无效')
            if power is not UNSET:
                if power not in ('low', 'medium', 'high'):
                    raise ValueError('功率档位无效')
                if power == 'medium' and not self.info.get('support_medium_power'):
                    raise ValueError('这台电台未回报中功率支持')
            if name is not UNSET and name is not None and not isinstance(name, str):
                raise ValueError('信道名称必须是文本')
            rx_sub_audio = encode_sub_audio(rx_sub_audio)
            tx_sub_audio = encode_sub_audio(tx_sub_audio)
            channel, original = await self.read_channel(channel_id)
            if channel.fixed_freq:
                raise ValueError('该信道频率已锁定')
            if channel.fixed_tx_power and power is not UNSET:
                raise RuntimeError('该信道发射功率已锁定，请保留原功率后只写频率与亚音')
            self.status = status_dict(await self.rpc(20))
            if self.status['is_in_tx']:
                raise RuntimeError('电台正在发射，请松开 PTT 后再写入信道')
            backup = dict(channel_id=channel_id, payload_hex=original.hex(), time=time.time(), action='tune')
            (self.backups / f'{time.time_ns()}-ch{channel_id}.json').write_text(json.dumps(backup), encoding='utf-8')
            payload = patch_channel_settings(
                original, rx, tx, power=power,
                rx_sub_audio=rx_sub_audio, tx_sub_audio=tx_sub_audio, name=name)
            await self.rpc(14, payload)
            actual, _ = await self.read_channel(channel_id)
            if abs(actual.rx_freq-rx) > .000001 or abs(actual.tx_freq-tx) > .000001:
                raise RuntimeError('写入后读回频率不一致，请检查电台')
            if power is not UNSET and channel_power(actual) != power:
                raise RuntimeError('写入后读回功率不一致，请检查电台')
            if rx_sub_audio is not UNSET and sub_audio_json(actual.rx_sub_audio) != sub_audio_json(rx_sub_audio):
                raise RuntimeError('写入后读回收亚音不一致，请检查电台')
            if tx_sub_audio is not UNSET and sub_audio_json(actual.tx_sub_audio) != sub_audio_json(tx_sub_audio):
                raise RuntimeError('写入后读回发亚音不一致，请检查电台')
            if name is not UNSET and actual.name_str != ('' if name is None else name):
                raise RuntimeError('写入后读回信道名不一致，请检查电台')
            if region is not UNSET:
                self.set_region(channel_id, region)
            if switch:
                # Switch the line the operator will actually transmit on, not always A.
                await self._select_tx_slot(channel_id)
            await self.broadcast(self.snapshot())

    async def move_channel(self, source, target):
        """Exchange two channel blocks (and their region labels) with read-back verification."""
        async with self.operation_lock:
            count = int(self.info.get('channel_count', 0))
            for cid in (source, target):
                if type(cid) is not int or not 0 <= cid < count:
                    raise ValueError('信道编号无效')
            if source == target:
                raise ValueError('源信道和目标信道不能相同')
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            _, raw_src = await self.read_channel(source)
            _, raw_dst = await self.read_channel(target)
            if len(raw_src) != len(raw_dst):
                raise RuntimeError('两个信道的数据块长度不一致，不能交换')
            src_ch, dst_ch = decode_channel(raw_src), decode_channel(raw_dst)
            if src_ch.fixed_freq or dst_ch.fixed_freq:
                raise ValueError('锁定频率的信道不能移动或交换')
            if src_ch.fixed_tx_power or dst_ch.fixed_tx_power:
                raise ValueError('锁定发射功率的信道不能移动或交换')
            self.status = status_dict(await self.rpc(20))
            if self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('电台正在发射，请松开 PTT 后再移动信道')

            def retag(raw, channel_id):
                result = bytearray(raw)
                result[0] = channel_id
                return bytes(result)

            ts = time.time()
            for cid, raw in ((source, raw_dst), (target, raw_src)):
                backup = dict(channel_id=cid, payload_hex=raw.hex(), time=ts,
                              action='move_channel', source=source, target=target)
                (self.backups / f'{time.time_ns()}-move-ch{cid}.json').write_text(
                    json.dumps(backup), encoding='utf-8')
            try:
                await self.rpc(14, retag(raw_dst, source))
                await self.rpc(14, retag(raw_src, target))
                actual_src, _ = await self.read_channel(source)
                actual_dst, _ = await self.read_channel(target)
                for cid, actual, expected in ((source, actual_src, dst_ch), (target, actual_dst, src_ch)):
                    if (actual.name_str != expected.name_str
                            or abs(actual.rx_freq - expected.rx_freq) > .000001
                            or abs(actual.tx_freq - expected.tx_freq) > .000001):
                        raise RuntimeError(f'移动后第 {cid+1} 信道读回不一致，请检查电台')
            except Exception:
                try:
                    await self.rpc(14, retag(raw_src, source))
                    await self.read_channel(source)
                except Exception:
                    LOG.exception('移动信道失败后恢复源信道失败；原始数据已备份')
                raise
            src_region, dst_region = self.regions.get(str(source), ''), self.regions.get(str(target), '')
            self.set_region(source, dst_region)
            self.set_region(target, src_region)
            await self.broadcast(self.snapshot())
            return dict(source=source, target=target)

    async def clear_channel(self, channel_id):
        async with self.operation_lock:
            if not self.ready:
                raise RuntimeError('请等待电台就绪后再删除设备信道')
            if self.owner is not None:
                raise RuntimeError('发射中或 PTT 占用时不能删除设备信道，请松开 PTT 后再试')
            if type(channel_id) is not int or not 0 <= channel_id < int(self.info.get('channel_count', 0)):
                raise ValueError('信道编号无效')
            await self.read_settings()
            self.status = status_dict(await self.rpc(20))
            if self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('发射中不能删除设备信道，请松开 PTT 后再试')

            original = await self.read_settings()
            current = settings_dict(original)
            original_a = current.get('channel_a')
            original_b = current.get('channel_b')
            selected = current.get('selected_vfo')
            dual = bool(current.get('dual_watch'))
            references = [side for side, value in (('A', original_a), ('B', original_b))
                          if value == channel_id]

            # Read the target block before moving any slot. This preserves an
            # exact recovery point even when the later empty write fails.
            _, target_block = await self.read_channel(channel_id)
            alternatives = []
            for candidate in range(int(self.info.get('channel_count', 0))):
                if candidate == channel_id or candidate in (original_a, original_b):
                    continue
                channel, _ = await self.read_channel(candidate)
                if channel.rx_freq > 0 or channel.tx_freq > 0 or channel.name_str:
                    alternatives.append(candidate)
            needed = 2 if dual and original_a == channel_id and original_b == channel_id else (1 if references else 0)
            if len(alternatives) < needed:
                raise RuntimeError('没有足够的安全替代信道，不能删除当前 A/B 正在使用的信道；原配置未改变')

            expected_a, expected_b = original_a, original_b
            payload = original
            if references:
                if 'A' in references:
                    expected_a = alternatives[0]
                    payload = patch_channel_slot(payload, 'A', expected_a)
                if 'B' in references:
                    expected_b = alternatives[1] if needed == 2 else alternatives[0]
                    payload = patch_channel_slot(payload, 'B', expected_b)
                await self._write_settings(
                    payload, original, 'clear-channel-migrate',
                    lambda settings: (
                        settings.get('channel_a') == expected_a
                        and settings.get('channel_b') == expected_b
                        and settings.get('selected_vfo') == selected
                        and bool(settings.get('dual_watch')) == dual
                        and not settings.get('scan')))

            # Check local PTT again after the slot migration and immediately
            # before the only destructive radio write.
            self.status = status_dict(await self.rpc(20))
            if self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('发射中不能删除设备信道；守候设置已安全迁移，目标信道尚未删除')

            backup_path = self.backups / f'{time.time_ns()}-clear-ch{channel_id}.json'
            backup = dict(channel_id=channel_id, payload_hex=target_block.hex(),
                          time=time.time(), action='clear_channel',
                          migrated_from=dict(channel_a=original_a, channel_b=original_b),
                          migrated_to=dict(channel_a=expected_a, channel_b=expected_b))
            backup_path.write_text(json.dumps(backup), encoding='utf-8')
            await self.rpc(14, empty_channel(channel_id, len(target_block)))
            actual, _ = await self.read_channel(channel_id)
            if actual.rx_freq != 0 or actual.tx_freq != 0 or actual.name_str != '':
                raise RuntimeError('删除后读回仍非空，请检查电台；守候设置已迁移，原始信道块已备份')
            await self.broadcast(self.snapshot())
            return dict(channel=channel_id, backup=backup_path.name,
                        migrated_to=dict(channel_a=expected_a, channel_b=expected_b))

    async def _select_a_channel(self, channel_id):
        """Set channel A and select A, preserving the B slot."""
        original = await self.read_settings()
        original_b = self.settings.get('channel_b')
        selected = self.settings.get('selected_vfo')
        expected_selected = 1 if selected in (1, 2) else 0
        base = patch_selected_vfo(original, 'A') if selected in (1, 2) else original
        payload = patch_channel_slot(base, 'A', channel_id)
        await self._write_settings(
            payload, original, 'select-channel',
            lambda settings: (
                settings.get('channel_a') == channel_id
                and settings.get('channel_b') == original_b
                and settings.get('selected_vfo') == expected_selected
                and not settings.get('scan')))
        await self.read_channel(channel_id)

    async def _ensure_aprs_channel(self):
        """Find a channel already on 144.640, or program an empty one for APRS."""
        for channel in self.channels.values():
            if not channel['empty'] and abs(channel['rx'] - 144.64) < .001:
                return channel['id']
        empty = next((channel['id'] for channel in self.channels.values() if channel['empty']), None)
        if empty is None:
            raise RuntimeError('没有空信道可写入 144.640 APRS 守候，请先删除一个不用的信道')
        channel, original = await self.read_channel(empty)
        if channel.fixed_freq:
            raise RuntimeError('选中的空信道频率已锁定，不能写入 144.640')
        self.status = status_dict(await self.rpc(20))
        if self.status['is_in_tx']:
            raise RuntimeError('电台正在发射，请松开 PTT 后再写入 APRS 守候信道')
        backup = dict(channel_id=empty, payload_hex=original.hex(), time=time.time(), action='aprs-watch')
        (self.backups / f'{time.time_ns()}-ch{empty}.json').write_text(json.dumps(backup), encoding='utf-8')
        payload = patch_channel_settings(original, 144.64, 144.64, name='APRS')
        await self.rpc(14, payload)
        actual, _ = await self.read_channel(empty)
        if abs(actual.rx_freq - 144.64) > .000001:
            raise RuntimeError('写入后读回频率不一致，请检查电台')
        return empty

    async def set_aprs_watch(self, enabled):
        """Put 144.640 on the B slot for the APRS monitor, restoring it later.

        The watch is sticky: PTT and channel edits never touch the B slot while
        it is on, and turning it off restores the channel that was watched before.
        """
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            enabled = bool(enabled)
            original = await self.read_settings()
            current = settings_dict(original)
            if enabled:
                target = await self._ensure_aprs_channel()
                self.aprs_saved = {'channel_b': current['channel_b'], 'dual_watch': bool(current['dual_watch'])}
                payload = patch_dual_watch(original, True)
                payload = patch_channel_slot(payload, 'B', target)
                # patch_dual_watch selects A (1) when dual watch was off
                # (selected_vfo == 0); verify against the value it wrote.
                expected_selected = current['selected_vfo'] if current['selected_vfo'] in (1, 2) else 1
                await self._write_settings(
                    payload, original, 'aprs-watch',
                    lambda settings: (
                        settings.get('channel_b') == target
                        and settings.get('dual_watch')
                        and settings.get('selected_vfo') == expected_selected
                        and not settings.get('scan')))
                self.aprs_watch = True
                self.aprs_channel = target
            else:
                saved = self.aprs_saved or {}
                restore = saved.get('channel_b')
                if restore is None or not 0 <= restore < self.info.get('channel_count', 0):
                    restore = current['channel_b']
                payload = patch_channel_slot(original, 'B', restore)
                await self._write_settings(
                    payload, original, 'aprs-watch',
                    lambda settings: (
                        settings.get('channel_b') == restore
                        and settings.get('channel_a') == current['channel_a']
                        and settings.get('selected_vfo') == current['selected_vfo']
                        and not settings.get('scan')))
                self.aprs_watch = False
                self.aprs_channel = None
                self.aprs_saved = None
            await self.broadcast(self.snapshot())

    async def set_squelch(self, level):
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            level = int(level)
            if not 0 <= level <= 15:
                raise ValueError('禁噪等级必须在 0-15 之间')
            original = await self.read_settings()
            current = settings_dict(original)
            payload = patch_squelch_level(original, level)
            await self._write_settings(
                payload, original, 'squelch',
                lambda settings: (
                    settings.get('squelch_level') == level
                    and settings.get('channel_a') == current['channel_a']
                    and settings.get('channel_b') == current['channel_b']
                    and settings.get('selected_vfo') == current['selected_vfo']
                    and not settings.get('scan')))
            await self.broadcast(self.snapshot())

    async def set_tail_elim(self, enabled):
        enabled = bool(enabled)
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            original = await self.read_settings()
            current = settings_dict(original)
            payload = patch_tail_elim(original, enabled)
            await self._write_settings(
                payload, original, 'tail-elim',
                lambda settings: (
                    settings.get('tail_elim') == enabled
                    and settings.get('channel_a') == current['channel_a']
                    and settings.get('channel_b') == current['channel_b']
                    and settings.get('selected_vfo') == current['selected_vfo']
                    and not settings.get('scan')))
            await self.broadcast(self.snapshot())

    async def _select_tx_slot(self, channel_id):
        """Put channel_id on the slot this radio transmits from, keeping the other slot."""
        original = await self.read_settings()
        current = settings_dict(original)
        selected = current.get('selected_vfo')
        side = 'B' if current.get('dual_watch') and selected == 2 else 'A'
        other = 'a' if side == 'B' else 'b'
        original_other = current.get('channel_' + other)
        payload = patch_channel_slot(original, side, channel_id)
        await self._write_settings(
            payload, original, 'select-channel',
            lambda settings: (
                settings.get('channel_' + side.lower()) == channel_id
                and settings.get('channel_' + other) == original_other
                and settings.get('selected_vfo') == selected
                and not settings.get('scan')))
        await self.read_channel(channel_id)

    async def select_channel(self, channel_id):
        async with self.operation_lock:
            if not self.ready or self.owner is not None or self.status.get('is_in_tx'):
                raise RuntimeError('请等待电台就绪并结束发射')
            if type(channel_id) is not int or not 0 <= channel_id < self.info['channel_count']:
                raise ValueError('信道编号无效')
            await self._select_a_channel(channel_id)
            await self.broadcast(self.snapshot())

    async def select_tx_channel(self, channel_id):
        # Legacy action: map the requested channel to an existing A/B slot.
        await self.read_settings()
        target_side = 'A' if channel_id == self.settings.get('channel_a') else (
            'B' if channel_id == self.settings.get('channel_b') else None)
        if target_side is None:
            await self.set_watch_channel('A', channel_id)
            return await self.select_tx_vfo('A')
        return await self.select_tx_vfo(target_side)

    async def select_rx_channel(self, channel_id):
        # Legacy compatibility: the receive watch side was always B.
        await self.set_watch_channel('B', channel_id)

    async def set_power(self, channel_id, level):
        async with self.operation_lock:
            if not self.ready or self.owner is not None:
                raise RuntimeError('请等待电台就绪并结束发射')
            if level not in ('low','medium','high'):
                raise ValueError('功率档位无效')
            if level=='medium' and not self.info.get('support_medium_power'):
                raise ValueError('这台电台未回报中功率支持')
            await self.read_settings()
            if type(channel_id) is not int or channel_id!=self.active_channel():
                raise RuntimeError('主信道已变化，请刷新后重试')
            channel, original=await self.read_channel(channel_id)
            if channel.fixed_tx_power:
                raise RuntimeError('主信道的发射功率已锁定')
            self.status=status_dict(await self.rpc(20))
            if self.status['is_in_tx']:
                raise RuntimeError('电台正在发射，请松开 PTT 后再调整功率')
            payload=patch_channel_power(original,level)
            backup=dict(channel_id=channel_id,payload_hex=original.hex(),time=time.time(),action='power')
            (self.backups/f'{time.time_ns()}-power-ch{channel_id}.json').write_text(json.dumps(backup),encoding='utf-8')
            await self.rpc(14,payload)
            actual,_=await self.read_channel(channel_id)
            if channel_power(actual)!=level:
                raise RuntimeError('功率写入后读回不一致，请检查电台')
            await self.broadcast(self.snapshot())

    async def start_ptt(self, owner):
        async with self.operation_lock, self.ptt_lock:
            if self.owner is not None:
                raise RuntimeError('PTT 已被占用')
            if not self.ready or not self.tx_enabled:
                raise RuntimeError('电台未就绪或服务器尚未启用发射')
            self.status = status_dict(await self.rpc(20))
            await self.read_settings()
            if self.status.get('is_in_tx'):
                raise RuntimeError('电台已在本地发射，请先释放本地 PTT')
            # PTT follows the firmware-selected VFO. Receiving on B must not
            # rewrite A/B slots or silently move transmit to the B channel.
            channel, _ = await self.read_channel(self.active_channel())
            if channel.tx_disable:
                raise RuntimeError('当前信道禁用发射')
            self.encoder = SbcEncoder()
            self.armed.clear()
            await self.gateway.send_json(dict(type='arm'))
            try:
                await asyncio.wait_for(self.armed.wait(), 2)
            except BaseException:
                if self.gateway:
                    await self.gateway.send_json(dict(type='disarm'))
                self.encoder = None
                raise
            self.owner = owner
            self.started = self.last_pcm = self.last_lease = time.monotonic()
            self.lease_fail = 0
            self.tx_samples = 0
            await owner.send_json(dict(type='ptt', active=True))

    async def stop_ptt(self, owner=None):
        async with self.ptt_lock:
            if owner is not None and owner is not self.owner:
                return
            previous = self.owner
            self.owner = None
            self.encoder = None
            self.tx_end_at = time.monotonic()
            if self.gateway:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.gateway.send_json(dict(type='disarm')), .5)
            self.recorder.close('tx')
            if previous is not None and not getattr(previous, 'closed', False):
                with contextlib.suppress(Exception):
                    await previous.send_json(dict(type='ptt', active=False))

    def recording_source(self, direction):
        """Capture the watch side and channel name when a recording starts."""
        if direction == 'tx':
            side = 'TX'
            channel_id = self.active_channel()
        else:
            channel_id = self.status.get('channel')
            if self.settings.get('dual_watch'):
                channel_a = self.settings.get('channel_a')
                channel_b = self.settings.get('channel_b')
                if channel_id == channel_a and channel_id == channel_b:
                    side = 'A/B'
                elif channel_id == channel_a:
                    side = 'A'
                elif channel_id == channel_b:
                    side = 'B'
                else:
                    side = 'unknown'
            else:
                side = self.single_watch_side
        if type(channel_id) is not int:
            channel_id = None
        channel = self.channels.get(channel_id) if channel_id is not None else None
        return dict(side=side, channel_id=channel_id,
                    channel_name=channel.get('name', '') if channel else '')

    def record(self, direction, pcm):
        if self.recording:
            try:
                self.recorder.write(direction, pcm, self.recording_source(direction))
            except Exception as exc:  # encoding or disk failure must not kill RX
                self.error = '录音写入失败：' + str(exc)
                self.recording = False
                self.recorder.close()
                LOG.exception('Recording failed')

    async def rx_audio(self, data):
        """Handle one gateway audio message without blocking the event loop."""
        async with self._rx_lock:
            packets, tail, ended = await asyncio.to_thread(self._rx_audio_work, data)
            await self._deliver_playback(packets, tail, ended)

    def _encode_playback(self, pcm):
        if self.voice_encoder is None:
            self.voice_encoder = VoiceEncoder()
        return self.voice_encoder.encode(pcm), pcm

    def _rx_audio_work(self, data):
        """Decode RX audio off the event loop.

        SBC decode, recording encode and voice encode are CPU-bound; running
        them on the event loop starved HTTP and live playback on the N1.
        """
        packets = []
        tail = b''
        ended = False
        for msg in self.audio.feed(data):
            if msg[0] in (0, 3):
                now = time.monotonic()
                guarding = bool(self.tx_end_at) and now - self.tx_end_at < RX_TAIL_GUARD
                if not guarding:
                    self.last_rx = now
                try:
                    for pcm in self.decoder.decode(msg[1:]):
                        if guarding:
                            continue      # 松手后的静噪爆音：既不播放也不进录音
                        self.signal_monitor.feed(pcm, self.recording_source('rx'))
                        self.record('rx', pcm)
                        self.playback_buffer += pcm
                        while len(self.playback_buffer) >= PACKET_BYTES:
                            packet = self.playback_buffer[:PACKET_BYTES]
                            self.playback_buffer = self.playback_buffer[PACKET_BYTES:]
                            packets.append(self._encode_playback(packet))
                except Exception:
                    self.error = 'SBC 接收解码失败，请导出手机连接信息后联调'
                    LOG.exception('SBC decode failed')
                    self.decoder = SbcDecoder()
            elif msg[0] == 1:
                flushed, tail = self._finish_rx_work()
                packets.extend(flushed)
                ended = True
        return packets, tail, ended

    def _finish_rx_work(self):
        packets = []
        tail = b''
        guarding = bool(self.tx_end_at) and time.monotonic() - self.tx_end_at < RX_TAIL_GUARD
        try:
            for pcm in self.decoder.finish():
                if guarding:
                    continue
                self.signal_monitor.feed(pcm, self.recording_source('rx'))
                self.record('rx', pcm)
                self.playback_buffer += pcm
                while len(self.playback_buffer) >= PACKET_BYTES:
                    packet = self.playback_buffer[:PACKET_BYTES]
                    self.playback_buffer = self.playback_buffer[PACKET_BYTES:]
                    packets.append(self._encode_playback(packet))
            if self.playback_buffer:
                packets.append(self._encode_playback(self.playback_buffer))
                self.playback_buffer = b''
            if self.voice_encoder:
                tail = self.voice_encoder.finish()
        except Exception:
            LOG.warning('RX decoder flush failed', exc_info=True)
        finally:
            # Analysis is queued, never awaited here: the receive path must
            # keep playing and recording even when the monitor is busy.
            self.signal_monitor.finish(self.recording_source('rx'))
            self.last_rx = 0
            self.recorder.close('rx')
            self.decoder = SbcDecoder()
            self.voice_encoder = None
            self.playback_buffer = b''
        return packets, tail

    async def _deliver_playback(self, packets, tail, ended):
        for voice, pcm in packets:
            for subscriber in list(self.listeners):
                subscriber.push(voice if subscriber.format == 'voice' else pcm)
            # Give fast WebSocket writers a chance to drain between 20 ms
            # packets so a decoder burst does not overflow their bounded queue.
            await asyncio.sleep(0)
        if tail:
            for subscriber in list(self.listeners):
                if subscriber.format == 'voice':
                    subscriber.push(tail)
        if ended:
            for subscriber in list(self.listeners):
                subscriber.push(None)

    async def queue_playback(self,pcm):
        self.playback_buffer+=pcm
        packets=0
        while len(self.playback_buffer)>=PACKET_BYTES:
            packet,self.playback_buffer=self.playback_buffer[:PACKET_BYTES],self.playback_buffer[PACKET_BYTES:]
            self.publish_playback(packet)
            packets+=1
            # Give fast WebSocket writers a chance to drain between 20 ms
            # packets. This keeps a decoder burst from overflowing their
            # bounded queue before the event loop can run.
            await asyncio.sleep(0)
        return packets

    def publish_playback(self,pcm):
        if self.voice_encoder is None:
            self.voice_encoder=VoiceEncoder()
        voice=self.voice_encoder.encode(pcm)
        for subscriber in list(self.listeners):
            subscriber.push(voice if subscriber.format=='voice' else pcm)

    async def finish_rx(self):
        async with self._rx_lock:
            packets, tail = await asyncio.to_thread(self._finish_rx_work)
            await self._deliver_playback(packets, tail, True)

    async def tx_audio(self, owner, frame):
        if owner is not self.owner or self.encoder is None:
            return
        if not frame or len(frame) > RATE // 5 * 2 or len(frame) % 2:
            raise ValueError('麦克风音频帧无效')
        pcm = uplink_pcm(frame)
        self.tx_samples += len(pcm)//2
        now = time.monotonic()
        if self.tx_samples / RATE > now - self.started + .3:
            raise ValueError('麦克风发送过快')
        self.last_pcm = now
        encoded = self.encoder.encode(pcm)
        # Keep each radio packet within six 40-byte SBC frames, as on the HT transport.
        for start in range(0, len(encoded), 240):
            await self.send(2, audio_data(encoded[start:start+240]))
        self.record('tx', pcm)

    def touch_ptt(self, owner):
        """Keep PTT alive when the client skips audio frames under uplink backpressure."""
        if owner is self.owner:
            self.last_pcm = time.monotonic()

    async def watchdog(self):
        while True:
            await asyncio.sleep(.2)
            now = time.monotonic()
            monitor_revision = self.signal_monitor.revision()
            if monitor_revision != self._signal_revision:
                self._signal_revision = monitor_revision
                await self.broadcast(self.snapshot())
            if self.last_rx and now-self.last_rx > 2:
                await self.finish_rx()
            if self.owner is not None:
                if now-self.started > 200:
                    await self.release_ptt('按住超过 200 秒上限（数据模式允许更长）')
                elif now-self.last_pcm > 2:
                    await self.release_ptt('超过 2 秒没有收到麦克风音频')

    async def lease_loop(self):
        """Keep the gateway transmit lease alive on a fixed cadence.

        The gateway drops PTT by itself when its 1.2 s lease expires, so this
        task must never queue behind client broadcasts, audio decode or RPCs.
        """
        while True:
            await asyncio.sleep(.25)
            if self.owner is None:
                continue
            gateway = self.gateway
            if gateway is None or gateway.closed:
                continue
            try:
                await asyncio.wait_for(gateway.send_json(dict(type='lease')), .5)
                self.last_lease = time.monotonic()
                self.lease_fail = 0
            except Exception:
                self.lease_fail = getattr(self, 'lease_fail', 0) + 1
                if self.lease_fail >= 3:
                    LOG.warning('Gateway lease send failed %d times; releasing PTT', self.lease_fail)
                    self.lease_fail = 0
                    await self.release_ptt('发射租约发送失败（网关连接中断）')
                else:
                    LOG.warning('Gateway lease send failed (%d), retry', self.lease_fail)

    async def release_ptt(self, reason):
        """Release PTT with a reason so the operator can tell who ended it."""
        if self.owner is not None:
            LOG.warning('PTT released: %s', reason)
            with contextlib.suppress(Exception):
                await self.owner.send_json(dict(type='ptt_end', reason=reason))
        self.lease_fail = 0
        await self.stop_ptt()


TAILNET_NET = ipaddress.ip_network('100.64.0.0/10')


def create_app(data_dir=None, gateway_token=None, control_token=None, tx_enabled=None,
               secure_cookie=None, env_file=None, tailscale_manager=None, lan_url=None,
               tunnel_key=None):
    gateway_token = gateway_token or os.environ.get('GATEWAY_TOKEN', '')
    control_token = control_token or os.environ.get('CONTROL_TOKEN', '')
    if not valid_gateway_token(gateway_token) or not valid_token(control_token) or any(t.startswith('REPLACE_') for t in (gateway_token, control_token)):
        raise ValueError('网关密钥必须为 6～128 个可打印字符、控制台密钥 6～32 个，且都不能包含空白或换行')
    if tx_enabled is None:
        tx_enabled = os.environ.get('TX_ENABLED', 'true').lower() == 'true'
    if secure_cookie is None:
        secure_cookie = os.environ.get('SECURE_COOKIE', 'true').lower() == 'true'
    if tunnel_key is None:
        tunnel_key = os.environ.get('TUNNEL_KEY', '').strip()
    env_path = Path(env_file or os.environ.get('ENV_FILE', '/opt/n7500/.env'))
    lan_url = lan_url if lan_url is not None else os.environ.get('LAN_URL', '').strip()
    server_started = time.monotonic()
    tailscale = tailscale_manager or TailscaleManager(
        os.environ.get('TAILSCALE_BIN', '/opt/tailscale/tailscale'),
        os.environ.get('TAILSCALE_SOCKET', '/opt/tailscale/tailscaled.sock'),
        os.environ.get('TAILSCALE_HOSTNAME', 'n7500-n1'),
        os.environ.get('TAILSCALE_SERVE_TARGET',
                      'http://127.0.0.1:' + os.environ.get('PORT', '8080')),
    )
    app = web.Application(client_max_size=8192)
    data_path = Path(data_dir or os.environ.get('DATA_DIR', './data'))
    analysis_process = AnalysisProcess()
    igate = IgateClient(data_path)
    radio = Radio(str(data_path), tx_enabled, analysis_process.analyze_pcm,
                  on_event=igate.submit, igate=igate)
    app['igate'] = igate
    app['radio'] = radio
    sessions = Sessions()
    users = UserStore(data_path)
    audit = AuditLog(data_path)
    # 首次启动（或账号库被删）时，用原控制密钥建立一个 owner 账号，
    # 这样老部署升级后不会把自己锁在门外：用户名 admin，密码＝原控制密钥。
    owner_name = (os.environ.get('OWNER_USER', 'admin') or 'admin').strip() or 'admin'
    owner_password = os.environ.get('OWNER_PASSWORD', '') or control_token
    users.ensure_owner(owner_name, owner_password)
    LOG.info('账号库就绪：%s 个账号，owner=%s', len(users.listing()), users.owner()['name'] if users.owner() else '无')
    attempts = []
    attempt_ips = {}
    settings_lock = asyncio.Lock()

    def origin(request):
        supplied = request.headers.get('Origin', '')
        if not supplied or urlsplit(supplied).netloc != request.host:
            raise web.HTTPForbidden(text='Origin mismatch')

    def client_ip(request):
        forwarded = request.headers.get('X-Forwarded-For', '')
        if forwarded:
            return forwarded.split(',')[0].strip()
        return request.remote or ''

    def public_tunnel_request(request):
        """Tailscale Funnel/Serve 代理的 HTTPS 入口；直连 tailnet/LAN 不带这些头。

        Funnel 的 X-Forwarded-For 是 100.64/10 映射地址而非真实公网 IP，
        因此用 X-Forwarded-Proto + X-Forwarded-Host 判定代理入口。
        """
        if (request.headers.get('X-Forwarded-Proto', '').lower() == 'https'
                and request.headers.get('X-Forwarded-Host')):
            return True
        forwarded = request.headers.get('X-Forwarded-For', '')
        if not forwarded:
            return False
        try:
            ip = ipaddress.ip_address(forwarded.split(',')[0].strip())
        except ValueError:
            return True
        return ip.version == TAILNET_NET.version and ip not in TAILNET_NET

    def tunnel_guard(request):
        """公网入口的共享密钥：即使密码泄露，没有边缘密钥也无法发起登录。"""
        if not tunnel_key or not public_tunnel_request(request):
            return
        supplied = request.headers.get('X-Tunnel-Key', '')
        if not hmac.compare_digest(supplied, tunnel_key):
            LOG.warning('公网隧道边缘密钥拒绝：src=%s', client_ip(request))
            raise web.HTTPUnauthorized(text='隧道访问密钥不正确')

    def session_of(request):
        return sessions.get(request.cookies.get('session', ''))

    def authenticated(request):
        record = session_of(request)
        if record is None:
            raise web.HTTPUnauthorized()
        return record

    def require(request, permission=None):
        """登录 + 指定权限。permission=None 表示 owner 专用的系统级操作。"""
        record = authenticated(request)
        if permission is None and record.get('role') != 'owner':
            raise web.HTTPForbidden(text='只有 owner 账号可以执行该操作')
        if permission is not None and not permissions_of(record)[permission]:
            label = PERMISSION_LABELS.get(permission, permission)
            raise web.HTTPForbidden(text=f'当前账号没有「{label}」权限')
        return record

    def require_admin(request):
        """管理员（owner / admin）专用：账号与权限管理。"""
        record = authenticated(request)
        if record.get('role') not in ('owner', 'admin'):
            raise web.HTTPForbidden(text='只有管理员账号可以执行该操作')
        return record

    def identify(record):
        return {'username': record['user'], 'role': record['role'],
                'perms': permissions_of(record)}

    async def read_json(request):
        try:
            data = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text='请求内容不是有效 JSON')
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text='请求内容不是有效 JSON')
        return data

    async def login(request):
        origin(request)
        tunnel_guard(request)
        now = time.monotonic()
        attempts[:] = [t for t in attempts if now-t < 60]
        peer = client_ip(request)
        attempt_ips[peer] = [t for t in attempt_ips.get(peer, ()) if now-t < 60]
        if len(attempts) >= 20 or len(attempt_ips[peer]) >= 8:
            LOG.warning('登录限流：src=%s', peer)
            raise web.HTTPTooManyRequests(text='请稍后重试')
        attempts.append(now)
        attempt_ips[peer].append(now)
        if len(attempt_ips) > 512:
            attempt_ips.clear()
        data = await read_json(request)
        ua = request.headers.get('User-Agent', '')
        # 旧版 / APK 只有控制密钥：等价于 owner 登录，保持向后兼容。
        if 'token' in data and 'username' not in data and 'password' not in data:
            supplied = str(data.get('token', ''))
            if not hmac.compare_digest(hashlib.sha256(supplied.encode()).digest(), hashlib.sha256(control_token.encode()).digest()):
                LOG.warning('控制密钥登录失败：src=%s', peer)
                audit.log(users.owner()['name'] if users.owner() else 'owner', 'login_fail', '控制密钥不正确', ip=peer)
                raise web.HTTPUnauthorized(text='控制密钥不正确')
            owner = users.owner()
            if owner is None:
                raise web.HTTPUnauthorized(text='账号库中没有 owner 账号，请检查 N1 配置')
            user = owner
            method = '控制密钥登录'
        else:
            name = str(data.get('username', '')).strip()
            password = str(data.get('password', ''))
            if not name or not password:
                raise web.HTTPBadRequest(text='请输入用户名和密码')
            user = users.authenticate(name, password)
            if user is None:
                LOG.warning('用户名密码登录失败：user=%s src=%s', name[:24], peer)
                known = users.find(name)
                if known is not None:
                    audit.log(known['name'], 'login_fail', '用户名或密码不正确，或账号已停用', ip=peer)
                raise web.HTTPUnauthorized(text='用户名或密码不正确，或该账号已被停用')
            method = '用户名密码登录'
        # 同一浏览器重新登录：先关掉旧会话，不占用同时登录名额。
        old_token = request.cookies.get('session', '')
        previous = sessions.get(old_token)
        if previous is not None and previous.get('user') == user['name']:
            sessions.close(old_token)
            audit.close_session(previous.get('sid'), 'relogin')
        # 名额已满（如无人退出登录的老 APK / 自动脚本反复登录）时，
        # 挤掉该账号最早登录的会话，保证新设备永远能登录进来。
        evicted = sessions.evict_oldest(user['name'])
        if evicted is not None:
            audit.close_session(evicted.get('sid'), 'kicked')
            LOG.info('登录挤下线：%s 最早会话已关闭（新登录来自 %s）', user['name'], peer)
        sid = audit.open_session(user['name'], peer, ua)
        ttl = int(user.get('session_timeout') or SESSION_TTL)
        try:
            token = sessions.open(user, ttl=ttl, meta={'sid': sid, 'ip': peer})
        except SessionLimitReached:
            audit.close_session(sid, 'limited')
            raise web.HTTPTooManyRequests(
                text=f'服务器吃不消了：该账号最多同时登录 {MAX_SESSIONS_PER_USER} 台设备，请先退出其他设备')
        audit.log(user['name'], 'login', method + ' · ' + short_ua(ua), sid=sid, ip=peer)
        LOG.info('登录成功：%s（%s，超时 %s）src=%s', user['name'], user.get('role'),
                 format_session_ttl(ttl), peer)
        response = web.json_response({'ok': True, 'session_timeout': ttl,
                                      **identify({'user': user['name'], 'role': user.get('role', 'user'),
                                                  'perms': {k: bool(user.get(k)) for k in PERMISSION_LABELS}})})
        secure = secure_cookie or request.headers.get('X-Forwarded-Proto', '').lower() == 'https'
        response.set_cookie('session', token, secure=secure, httponly=True, samesite='Strict', max_age=ttl)
        response.headers['Cache-Control'] = 'no-store'
        return response

    async def logout(request):
        account = ht_accounts.pop(ht_sid(request), None)
        if account is not None:
            account.close()
        closed = sessions.close(request.cookies.get('session', ''))
        if closed is not None:
            audit.close_session(closed.get('sid'), 'logout')
        response = web.json_response({'ok': True})
        response.del_cookie('session')
        response.headers['Cache-Control'] = 'no-store'
        return response

    async def whoami(request):
        return web.json_response(identify(authenticated(request)), headers={'Cache-Control': 'no-store'})

    # ---- HT 云端房间（官方 gRPC + UDP RTP 协议适配） ----------------------
    ht_accounts = {}          # 会话 cookie -> HtAccount
    ht_listeners = {}         # WebSocket -> 会话 cookie（只推给同一 HT 账号的页面）

    def ht_remember_path():
        return data_path / 'htroom.json'

    def ht_remember():
        try:
            data = json.loads(ht_remember_path().read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def ht_remember_save(patch):
        data = ht_remember()
        data.update({key: value for key, value in patch.items() if value is not None})
        try:
            path = ht_remember_path()
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8', newline='\n')
            with contextlib.suppress(OSError):
                os.chmod(path, 0o600)
        except OSError as exc:
            LOG.warning('房间记忆写入失败：%s', exc)

    def ht_muted_ids():
        rows = ht_remember().get('muted') or []
        ids = set()
        for row in rows if isinstance(rows, list) else []:
            with contextlib.suppress(TypeError, ValueError):
                ids.add(int(row))
        return ids

    def ht_set_muted(channel_id, muted):
        ids = ht_muted_ids()
        if muted:
            ids.add(int(channel_id))
        else:
            ids.discard(int(channel_id))
        ht_remember_save({'muted': sorted(ids)})

    def ht_sid(request):
        return request.cookies.get('session', '')

    def ht_account(request):
        account = ht_accounts.get(ht_sid(request))
        if account is None:
            raise web.HTTPUnauthorized(text='请先登录 HT 账号')
        return account

    async def ht_room_audio(pcm):
        # 房间语音走和电台一样的播放链路：32 kHz PCM -> μ-law 16 kHz -> 浏览器
        await radio.queue_playback(pcm)

    async def ht_broadcast(account, payload):
        """只推给这个 HT 账号自己的浏览器页面。"""
        for ws, sid in list(ht_listeners.items()):
            if ht_accounts.get(sid) is not account:
                continue
            with contextlib.suppress(ConnectionError, RuntimeError):
                await ws.send_json(payload)

    async def ht_room_event(account, event):
        """房间事件：语音段起止直接转发，语音段结算出来的气泡复用文本入库逻辑。"""
        payload = dict(event, type=event.get('type', 'room_voice'))
        # 按事件自带的房间号取房间：多房间时不能再用「最后加入的房间」
        channel_id = int(payload.get('channel_id') or 0)
        room = account.rooms.get(channel_id) if channel_id else None
        if room is not None:
            payload['channel_id'] = room.channel_id
        if payload.get('type') == 'room_chat' and payload.get('message'):
            await ht_chat_incoming(account, payload['message'])
            return
        await ht_broadcast(account, payload)

    def ht_room_summary(room, account):
        return {
            'id': room.channel_id,
            'name': room.channel_name or '房间',
            'joined': True,
            'active': int(getattr(account, 'active', 0) or 0) == room.channel_id,
            'muted': bool(room.muted),
            'unread': int(room.unread),
            'owner': bool(room.is_owner),
            'members': room.members,
            'bit_rates': room.bit_rates,
            # 语音流量计数：现场判断「没人讲话」还是「链路没通」
            'rx_packets': int(getattr(room, 'rx_packets', 0) or 0),
            'tx_packets': int(getattr(room, 'tx_packets', 0) or 0),
            'decoded_frames': int(getattr(room, 'decoded_frames', 0) or 0),
            'last_text': room.last_text,
            'last_from': room.last_from,
            'last_at': room.last_at,
        }

    def ht_seed_room(account, room):
        """进房时把 IM 流先收到的历史补进房间，避免「消息来过但聊天窗口是空的」。"""
        rows = getattr(account, 'text_history', {}).get(room.channel_id) or []
        seeded = []
        for row in rows[-60:]:
            if int(row.get('target') or row.get('channel_id') or 0) not in (0, room.channel_id):
                continue
            seeded.append(dict(row, channel_id=room.channel_id))
        if seeded:
            room.messages = seeded
            last = seeded[-1]
            room.last_at = float(last.get('at') or 0)
            room.last_text = str(last.get('text') or '')
            room.last_from = str(last.get('name') or '')
        return len(seeded)

    async def ht_chat_incoming(account, row):
        if account not in ht_accounts.values():
            return
        target = int(row.get('target') or 0)
        room = account.rooms.get(target)
        row = dict(row, channel_id=target)
        # 无论是否已加入该房间都留一份，进房时补历史
        account.remember_text(target, row)
        if room is None:
            LOG.debug('HT 文本 房间 %s 未加入，已缓存 %s 条', target,
                      len(account.text_history.get(target) or []))
            return
        row['channel_id'] = room.channel_id
        room.touch(row)
        if (not row.get('self') and not room.muted
                and int(account.active or 0) != room.channel_id):
            room.unread += 1
        await ht_broadcast(account, {'type': 'room_chat', 'message': row})


    def ht_chat_start(account):
        """登录后订阅官方 IM 文本流；多房间共用一条流，按 target 分发。"""
        account.close_chat()
        loop = asyncio.get_running_loop()

        def on_message(row):
            asyncio.run_coroutine_threadsafe(ht_chat_incoming(account, row), loop)

        try:
            account.open_chat(on_message, 0)
        except Exception as exc:
            LOG.warning('HT 文本订阅失败：%s', exc)

    def ht_activate(account, channel_id):
        """切到某个房间（0 = 回到房间列表）：只有它解码语音、收消息不计未读。"""
        channel_id = int(channel_id or 0)
        if channel_id and channel_id not in account.rooms:
            channel_id = 0
        for room in account.rooms.values():
            room.set_active(room.channel_id == channel_id)
        account.active = channel_id
        room = account.rooms.get(channel_id)
        if room is not None:
            room.unread = 0
        return room

    def ht_room_state(account):
        rooms = []
        active = None
        if account is not None:
            for room in account.rooms.values():
                rooms.append(ht_room_summary(room, account))
            rooms.sort(key=lambda row: (not row['active'], -row['last_at']))
            active = account.rooms.get(int(account.active or 0))
        chat = getattr(account, 'chat', None) if account is not None else None
        return {
            'available': htcloud.available(),
            'login': {
                'logged_in': account is not None,
                'username': account.username if account else '',
                'name': account.display_name if account else '',
                'uid': account.uid if account else 0,
            },
            'rooms': rooms,
            'active': int(account.active or 0) if account is not None else 0,
            'room': ht_room_summary(active, account) if active is not None else {
                'joined': False, 'id': 0, 'name': '', 'owner': False, 'members': [],
                'bit_rates': 0, 'muted': False, 'unread': 0, 'active': False,
                'rx_packets': 0, 'tx_packets': 0, 'decoded_frames': 0,
                'last_text': '', 'last_from': '', 'last_at': 0,
            },
            'chat': {
                'ready': bool(chat) and not getattr(chat, 'error', ''),
                'error': getattr(chat, 'error', '') if chat else '',
                'messages': active.messages[-60:] if active is not None else [],
            },
            'remember': ht_remember(),
        }

    async def ht_state(request):
        authenticated(request)
        return web.json_response(ht_room_state(ht_accounts.get(ht_sid(request))),
                                 headers={'Cache-Control': 'no-store'})

    async def ht_login(request):
        origin(request)
        authenticated(request)
        if not htcloud.available():
            raise web.HTTPServiceUnavailable(text='房间功能缺少依赖：%s' % (htcloud.IMPORT_ERROR or '未知'))
        data = await read_json(request)
        username = str(data.get('username', '')).strip()
        password = str(data.get('password', ''))
        if not username or not password:
            raise web.HTTPBadRequest(text='请输入 HT 用户名和密码')
        key = ht_sid(request)
        previous = ht_accounts.pop(key, None)
        if previous is not None:
            # 重新登录：把旧会话里的房间都正常退掉，避免服务器上留幽灵成员
            previous.close_chat()
            for old_room in list(previous.rooms.values()):
                old_room.set_active(False)
                with contextlib.suppress(Exception):
                    await old_room.close()
            previous.rooms.clear()
            previous.active = 0
            previous.close()
        account = htcloud.HtAccount(username)
        try:
            account.uid, account.display_name = await asyncio.wait_for(account.login(password), timeout=45)
        except htcloud.HtCloudError as exc:
            account.close()
            raise web.HTTPUnauthorized(text=str(exc))
        except asyncio.TimeoutError:
            account.close()
            raise web.HTTPGatewayTimeout(text='连接 HT 服务器超时，请重试')
        except Exception as exc:
            account.close()
            LOG.warning('HT 登录失败：%s', exc)
            raise web.HTTPBadGateway(text='连接 HT 服务器失败：%s' % exc)
        ht_accounts[key] = account
        ht_remember_save({'username': username} if data.get('remember') is True else {'username': ''})
        # 登录即开文本流：之后加入的每个房间都能同时收消息（含未读）
        ht_chat_start(account)
        try:
            channels = await asyncio.wait_for(account.channels(), timeout=30)
        except Exception as exc:
            LOG.warning('HT 房间列表读取失败：%s', exc)
            channels = []
        LOG.info('HT 账号登录成功：%s（uid=%s，%s 个房间）', username, account.uid, len(channels))
        state = ht_room_state(account)
        state['channels'] = channels
        return web.json_response(state, headers={'Cache-Control': 'no-store'})

    async def ht_voice_clip(request):
        """聊天气泡点击回放：返回这一段语音的 WAV（只在账号内存里，登出即失效）。"""
        authenticated(request)
        account = ht_accounts.get(ht_sid(request))
        reader = getattr(account, 'voice_clip', None)
        clip = reader(request.match_info.get('vid', '')) if reader is not None else None
        if clip is None:
            raise web.HTTPNotFound(text='这段语音已过期或不存在')
        return web.Response(body=clip.get('wav') or b'', content_type='audio/wav',
                            headers={'Cache-Control': 'private, max-age=600',
                                     'Accept-Ranges': 'none'})

    async def ht_logout(request):
        origin(request)
        authenticated(request)
        account = ht_accounts.pop(ht_sid(request), None)
        if account is not None:
            account.close_chat()
            rooms = list(account.rooms.values())
            account.rooms.clear()
            account.active = 0
            for room in rooms:
                room.set_active(False)
                with contextlib.suppress(Exception):
                    await room.close()
            account.close()
        return web.json_response({'ok': True, **ht_room_state(None)}, headers={'Cache-Control': 'no-store'})

    async def ht_channels(request):
        authenticated(request)
        account = ht_account(request)
        query = (request.query.get('query') or '').strip()
        try:
            rows = await asyncio.wait_for(account.channels(query or None), timeout=30)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='读取房间列表超时')
        except Exception as exc:
            LOG.warning('HT 房间列表失败：%s', exc)
            raise web.HTTPBadGateway(text='读取房间列表失败：%s' % exc)
        return web.json_response({'channels': rows}, headers={'Cache-Control': 'no-store'})

    async def ht_join(request):
        origin(request)
        authenticated(request)
        account = ht_account(request)
        data = await read_json(request)
        try:
            channel_id = int(data.get('channel_id') or 0)
            passcode = int(data.get('passcode') or 0)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='房间 ID / 口令必须是数字')
        if channel_id <= 0:
            raise web.HTTPBadRequest(text='请选择房间或填写房间 ID')
        if not 0 <= passcode <= 99999999:
            raise web.HTTPBadRequest(text='房间口令超出范围')
        existing = account.rooms.get(channel_id)
        if existing is not None:
            # 已经在房间里：只切过去，不重复 JoinChannel
            ht_activate(account, channel_id)
            LOG.info('切回 HT 房间：%s（%s）', existing.channel_name, channel_id)
            return web.json_response(ht_room_state(account), headers={'Cache-Control': 'no-store'})
        name = str(data.get('channel_name') or '').strip()
        if not name:
            remembered = ht_remember()
            if int(remembered.get('channel_id') or 0) == channel_id:
                name = str(remembered.get('channel_name') or '')
        if not name:
            name = str(getattr(account, 'channel_names', {}).get(channel_id) or '')
        holder = {}
        room = htcloud.HtRoom(account, channel_id, name, passcode, on_audio=ht_room_audio,
                              on_level=lambda event: ht_room_event(account, event))
        holder['room'] = room
        try:
            joined = await asyncio.wait_for(room.join(), timeout=45)
        except htcloud.HtCloudError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='进入房间超时，请重试')
        except Exception as exc:
            LOG.warning('加入 HT 房间失败：%s', exc)
            raise web.HTTPBadGateway(text='加入房间失败：%s' % exc)
        room.channel_name = joined.get('name') or name or ''
        room.muted = channel_id in ht_muted_ids()
        account.rooms[channel_id] = room
        ht_activate(account, channel_id)
        seeded = ht_seed_room(account, room)
        ht_remember_save({'channel_id': channel_id, 'channel_name': room.channel_name})
        LOG.info('已进入 HT 房间：%s（%s），成员 %s 人，当前共 %s 个房间%s',
                 room.channel_name, channel_id, len(room.members), len(account.rooms),
                 ('，补历史 %s 条' % seeded) if seeded else '')
        return web.json_response(ht_room_state(account), headers={'Cache-Control': 'no-store'})

    async def ht_leave(request):
        origin(request)
        authenticated(request)
        account = ht_accounts.get(ht_sid(request))
        if account is None:
            return web.json_response(ht_room_state(None), headers={'Cache-Control': 'no-store'})
        data = {}
        with contextlib.suppress(Exception):
            loaded = await read_json(request)
            if isinstance(loaded, dict):
                data = loaded
        channel_id = int(data.get('channel_id') or 0)
        channel_id = channel_id or int(account.active or 0)
        room = account.rooms.pop(channel_id, None)
        if room is not None:
            if int(account.active or 0) == channel_id:
                account.active = 0
            room.set_active(False)
            with contextlib.suppress(Exception):
                await room.close()
            LOG.info('已退出 HT 房间：%s（%s），还剩 %s 个房间',
                     room.channel_name, channel_id, len(account.rooms))
        return web.json_response(ht_room_state(account), headers={'Cache-Control': 'no-store'})

    async def ht_active(request):
        """切换当前查看的房间：0 = 回到房间列表（仍留在所有房间里收消息）。"""
        origin(request)
        authenticated(request)
        account = ht_account(request)
        data = await read_json(request)
        try:
            channel_id = int(data.get('channel_id') or 0)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='房间 ID 必须是数字')
        if channel_id and channel_id not in account.rooms:
            raise web.HTTPBadRequest(text='还没有加入这个房间')
        ht_activate(account, channel_id)
        return web.json_response(ht_room_state(account), headers={'Cache-Control': 'no-store'})

    async def ht_mute(request):
        origin(request)
        authenticated(request)
        account = ht_account(request)
        data = await read_json(request)
        try:
            channel_id = int(data.get('channel_id') or account.active or 0)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='房间 ID 必须是数字')
        room = account.rooms.get(channel_id)
        if room is None:
            raise web.HTTPBadRequest(text='还没有加入这个房间')
        muted = bool(data['muted']) if 'muted' in data else not room.muted
        room.muted = muted
        if muted:
            room.unread = 0
        ht_set_muted(channel_id, muted)
        LOG.info('HT 房间%s静音：%s（%s）', '开启' if muted else '取消', room.channel_name, channel_id)
        return web.json_response(ht_room_state(account), headers={'Cache-Control': 'no-store'})

    async def ht_members(request):
        authenticated(request)
        account = ht_account(request)
        try:
            channel_id = int(request.query.get('channel_id') or account.active or 0)
        except ValueError:
            raise web.HTTPBadRequest(text='房间 ID 必须是数字')
        room = account.rooms.get(channel_id)
        if room is None:
            raise web.HTTPBadRequest(text='当前没有进入房间')
        try:
            members = await asyncio.wait_for(room.refresh_members(), timeout=30)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='刷新成员超时')
        except Exception as exc:
            raise web.HTTPBadGateway(text='刷新成员失败：%s' % exc)
        return web.json_response({'channel_id': channel_id, 'members': members},
                                 headers={'Cache-Control': 'no-store'})

    async def ht_chat_send(request):
        origin(request)
        authenticated(request)
        account = ht_account(request)
        data = await read_json(request)
        try:
            channel_id = int(data.get('channel_id') or account.active or 0)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='房间 ID 必须是数字')
        room = account.rooms.get(channel_id)
        if room is None:
            raise web.HTTPBadRequest(text='当前没有进入房间')
        text = str(data.get('text') or '').strip()
        if not text:
            raise web.HTTPBadRequest(text='请输入消息内容')
        if len(text) > 500:
            raise web.HTTPBadRequest(text='消息最多 500 字')
        try:
            await asyncio.wait_for(asyncio.to_thread(account.send_chat, text, room.channel_id), timeout=30)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='发送超时，请重试')
        except Exception as exc:
            LOG.warning('HT 房间文本发送失败：%s', exc)
            raise web.HTTPBadGateway(text='发送失败：%s' % exc)
        row = {'uid': account.uid, 'name': account.display_name, 'text': text,
               'target': room.channel_id, 'channel_id': room.channel_id,
               'at': time.time(), 'self': True}
        room.touch(row)
        await ht_broadcast(account, {'type': 'room_chat', 'message': row})
        return web.json_response({'ok': True, 'message': row}, headers={'Cache-Control': 'no-store'})

    async def ht_room_ws(request):
        """房间语音上行：浏览器按住 PTT 时发送 20 ms μ-law 帧。"""
        origin(request)
        record = authenticated(request)
        rights = permissions_of(record)
        account = ht_account(request)
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=4096)
        await ws.prepare(request)
        ht_listeners[ws] = ht_sid(request)
        await ws.send_json({'type': 'room_ready',
                            'room': ht_room_state(account)['room'],
                            'ptt': bool(rights['ptt'])})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    if not rights['ptt']:
                        await ws.send_json({'type': 'error', 'message': '当前账号没有发射权限'})
                        continue
                    room = account.rooms.get(int(account.active or 0))
                    if room is not None and msg.data:
                        room.push_uplink(uplink_pcm(msg.data))
                elif msg.type == WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    action = data.get('type')
                    if action == 'ping':
                        await ws.send_json({'type': 'pong', 'sent': data.get('sent')})
                    elif action == 'ptt_stop':
                        room = account.rooms.get(int(account.active or 0))
                        if room is not None:
                            room._stop_transmission()
                    elif action == 'chat':
                        text = str(data.get('text') or '').strip()
                        room = account.rooms.get(int(data.get('channel_id') or account.active or 0))
                        if text and room is not None:
                            try:
                                await asyncio.wait_for(asyncio.to_thread(
                                    account.send_chat, text, room.channel_id), timeout=30)
                                row = {'uid': account.uid, 'name': account.display_name, 'text': text,
                                       'target': room.channel_id, 'channel_id': room.channel_id,
                                       'at': time.time(), 'self': True}
                                room.touch(row)
                                await ht_broadcast(account, {'type': 'room_chat', 'message': row})
                            except Exception as exc:
                                await ws.send_json({'type': 'error', 'message': '文本发送失败：%s' % exc})
                    elif action == 'refresh':
                        room = account.rooms.get(int(data.get('channel_id') or account.active or 0))
                        if room is not None:
                            await room.refresh_members()
                            await ws.send_json({'type': 'room_state',
                                                'room': ht_room_summary(room, account),
                                                'channel_id': room.channel_id})
        finally:
            ht_listeners.pop(ws, None)
            with contextlib.suppress(Exception):
                await ws.close()
        return ws

    def note_admin(record, detail):
        """记一条管理员操作到其当前会话；没有会话编号时跳过。"""
        if record and record.get('sid'):
            audit.log(record['user'], 'admin', detail, sid=record['sid'], ip=record.get('ip') or '')

    async def list_users(request):
        require_admin(request)
        return web.json_response({'users': users.listing(), 'me': identify(authenticated(request)),
                                  'session_options': session_ttl_options()},
                                 headers={'Cache-Control': 'no-store'})

    async def user_audit(request):
        """管理员查看某账号的登录 IP / 时长 / 操作记录。"""
        require_admin(request)
        target = users.find(request.match_info['name'])
        if target is None:
            raise web.HTTPNotFound(text='用户不存在')
        for record in sessions.expire():
            audit.close_session(record.get('sid'), 'expired')
        active = {record.get('sid') for record in sessions.records.values()
                  if record.get('user') == target['name'] and record.get('sid')}
        return web.json_response(audit.user_record(target['name'], active),
                                 headers={'Cache-Control': 'no-store'})

    async def create_user(request):
        origin(request)
        admin = require_admin(request)
        data = await read_json(request)
        try:
            created = users.create(data.get('username', ''), data.get('password', ''),
                                   ptt=data.get('ptt') is True, settings=data.get('settings') is True,
                                   session_timeout=data.get('session_timeout'))
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        LOG.info('新增账号：%s（PTT=%s 设置=%s 登录超时=%s）', created['name'], created['perms']['ptt'],
                 created['perms']['settings'], format_session_ttl(created['session_timeout']))
        note_admin(admin, f'新增账号 {created["name"]}（发射={"开" if created["perms"]["ptt"] else "关"}，'
                          f'电台设置={"开" if created["perms"]["settings"] else "关"}，'
                          f'登录超时={format_session_ttl(created["session_timeout"])}）')
        return web.json_response({'ok': True, 'user': created}, headers={'Cache-Control': 'no-store'})

    async def update_user(request):
        origin(request)
        record = require_admin(request)
        name = request.match_info['name']
        data = await read_json(request)
        password = data.get('password')
        if password in ('', None):
            password = None
        session_timeout = data.get('session_timeout')
        try:
            updated = users.update(name,
                                   ptt=data.get('ptt') if isinstance(data.get('ptt'), bool) else None,
                                   settings=data.get('settings') if isinstance(data.get('settings'), bool) else None,
                                   disabled=data.get('disabled') if isinstance(data.get('disabled'), bool) else None,
                                   password=password,
                                   session_timeout=session_timeout)
        except KeyError:
            raise web.HTTPNotFound(text='用户不存在')
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        if session_timeout is not None:
            sessions.apply_ttl(name, updated['session_timeout'])
        # 改密码或停用后，该用户已登录的页面立即失效（操作者自己的会话除外）。
        if password is not None or updated['disabled']:
            reason = 'disabled' if updated['disabled'] else 'password'
            if name != record['user']:
                for closed in sessions.close_user(name):
                    audit.close_session(closed.get('sid'), reason)
            else:
                for closed in sessions.close_others(request.cookies.get('session', '')):
                    audit.close_session(closed.get('sid'), 'password')
        notes = []
        if isinstance(data.get('ptt'), bool):
            notes.append('发射=' + ('开' if updated['perms']['ptt'] else '关'))
        if isinstance(data.get('settings'), bool):
            notes.append('电台设置=' + ('开' if updated['perms']['settings'] else '关'))
        if isinstance(data.get('disabled'), bool):
            notes.append('停用' if updated['disabled'] else '启用')
        if password is not None:
            notes.append('重置密码')
        if session_timeout is not None:
            notes.append('登录超时=' + format_session_ttl(updated['session_timeout']))
        note_admin(record, f'修改账号 {updated["name"]}：' + ('、'.join(notes) or '无变化'))
        LOG.info('账号更新：%s（PTT=%s 设置=%s 停用=%s 改密=%s）', name,
                 updated['perms']['ptt'], updated['perms']['settings'], updated['disabled'], password is not None)
        return web.json_response({'ok': True, 'user': updated}, headers={'Cache-Control': 'no-store'})

    async def delete_user(request):
        origin(request)
        admin = require_admin(request)
        try:
            removed = users.delete(request.match_info['name'])
        except KeyError:
            raise web.HTTPNotFound(text='用户不存在')
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        for closed in sessions.close_user(removed['name']):
            audit.close_session(closed.get('sid'), 'deleted')
        note_admin(admin, f'删除账号 {removed["name"]}')
        LOG.info('删除账号：%s', removed['name'])
        return web.json_response({'ok': True, 'user': removed}, headers={'Cache-Control': 'no-store'})

    async def change_password(request):
        origin(request)
        record = authenticated(request)
        data = await read_json(request)
        current = str(data.get('current', ''))
        fresh = str(data.get('password', ''))
        if not users.check(record['user'], current):
            raise web.HTTPUnauthorized(text='当前密码不正确')
        if not valid_password(fresh):
            raise web.HTTPBadRequest(text=f'新密码需为 {MIN_PASSWORD}～{MAX_PASSWORD} 位可见字符')
        try:
            users.update(record['user'], password=fresh)
        except (KeyError, ValueError) as exc:
            raise web.HTTPBadRequest(text=str(exc))
        for closed in sessions.close_others(request.cookies.get('session', '')):
            audit.close_session(closed.get('sid'), 'password')
        audit.log(record['user'], 'password', '修改自己的密码，其他设备已退出',
                  sid=record.get('sid'), ip=record.get('ip') or client_ip(request))
        LOG.info('账号改密：%s', record['user'])
        return web.json_response({'ok': True, 'message': '密码已更新，其他设备已退出登录'},
                                 headers={'Cache-Control': 'no-store'})


    async def system_status(request):
        identity = identify(authenticated(request))
        tailscale_state = await tailscale.status()
        return web.json_response({
            'server': {
                'online': True,
                'version': SERVER_VERSION,
                'uptime_seconds': int(time.monotonic() - server_started),
                'lan_url': lan_url or str(request.url.origin()),
                'current_url': str(request.url.origin()),
            },
            'gateway': {
                'connected': radio.gateway is not None,
                'ready': radio.ready,
            },
            'radio': {
                'recording': radio.recording,
                'tx_enabled': radio.tx_enabled,
                'ptt_active': radio.owner is not None,
            },
            'tailscale': tailscale_state,
            'user': identity,
        }, headers={'Cache-Control': 'no-store'})

    async def update_tx(request):
        origin(request)
        require(request)
        try:
            data = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text='设置内容不是有效 JSON')
        enabled = data.get('enabled')
        if type(enabled) is not bool:
            raise web.HTTPBadRequest(text='发射开关必须是布尔值')
        if enabled and data.get('confirm') is not True:
            raise web.HTTPBadRequest(text='开启真实发射需要明确确认')
        async with settings_lock:
            try:
                update_env_value(env_path, 'TX_ENABLED', 'true' if enabled else 'false')
            except OSError as exc:
                LOG.warning('Could not persist TX setting: %s', exc)
                raise web.HTTPInternalServerError(text='无法保存发射设置')
            await radio.set_tx_enabled(enabled)
        LOG.info('TX capability changed: enabled=%s', enabled)
        return web.json_response({
            'ok': True,
            'tx_enabled': radio.tx_enabled,
            'message': '真实发射已开启，请由你本人手动测试' if enabled else '真实发射已关闭',
        }, headers={'Cache-Control': 'no-store'})

    async def update_control_token(request):
        nonlocal control_token
        origin(request)
        record = require(request)
        try:
            data = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text='设置内容不是有效 JSON')
        token = data.get('token')
        if not isinstance(token, str) or not valid_token(token):
            raise web.HTTPBadRequest(text='控制台密钥必须为 6～32 个可打印字符，且不能包含空白或换行')
        if data.get('confirm') is not True:
            raise web.HTTPBadRequest(text='修改控制台密钥需要明确确认')
        current_session = request.cookies.get('session', '')
        async with settings_lock:
            changed = token != control_token
            if changed:
                try:
                    update_env_value(env_path, 'CONTROL_TOKEN', token)
                except OSError as exc:
                    LOG.warning('Could not persist control token: %s', exc)
                    raise web.HTTPInternalServerError(text='无法保存控制台密钥')
                control_token = token
                # The browser performing this update stays signed in; all older sessions end.
                for closed in sessions.close_others(current_session):
                    audit.close_session(closed.get('sid'), 'token')
                attempts.clear()
                attempt_ips.clear()
        if changed:
            LOG.info('Control token updated from the authenticated console')
        return web.json_response({
            'ok': True,
            'changed': changed,
            'length': len(token),
            'message': ('控制台密钥已更新；其他已登录设备已退出，当前页面保持登录。'
                        if changed else '控制台密钥未改变。'),
        }, headers={'Cache-Control': 'no-store'})

    async def tailscale_login(request):
        origin(request)
        require(request)
        try:
            state = await tailscale.start_login()
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='Tailscale 登录操作超时')
        except Exception as exc:
            raise web.HTTPBadGateway(text=str(exc))
        LOG.info('Tailscale login initiated: state=%s', state.get('backend_state'))
        return web.json_response({'ok': True, 'tailscale': state},
                                 headers={'Cache-Control': 'no-store'})

    async def tailscale_serve(request):
        origin(request)
        require(request)
        try:
            state = await tailscale.ensure_serve(force=True)
        except Exception as exc:
            raise web.HTTPBadGateway(text=str(exc))
        LOG.info('Tailscale Serve enabled: %s', state.get('serve_url', ''))
        return web.json_response({'ok': True, 'tailscale': state},
                                 headers={'Cache-Control': 'no-store'})

    async def tailscale_funnel(request):
        origin(request)
        require(request)
        try:
            data = await read_json(request)
            enabled = data.get('enabled')
            if not isinstance(enabled, bool):
                raise web.HTTPBadRequest(text='请明确指定 enabled 为 true 或 false')
            state = await tailscale.set_funnel(enabled)
        except web.HTTPException:
            raise
        except Exception as exc:
            raise web.HTTPBadGateway(text=str(exc))
        LOG.info('Tailscale Funnel 开关操作：enabled=%s by=%s', enabled,
                 (session_of(request) or {}).get('name', '?'))
        return web.json_response({'ok': True, 'tailscale': state},
                                 headers={'Cache-Control': 'no-store'})

    async def gateway(request):
        supplied = request.headers.get('Authorization', '')
        if not hmac.compare_digest(hashlib.sha256(supplied.encode()).digest(), hashlib.sha256(('Bearer '+gateway_token).encode()).digest()):
            # 只记长度，不落密钥本身：手机 App 换过密钥时会一直撞 401
            LOG.warning('网关鉴权失败：请求携带 %s 个字符，服务端配置 %s 个',
                        len(supplied), len('Bearer ' + gateway_token))
            raise web.HTTPUnauthorized()
        if radio.gateway is not None:
            raise web.HTTPConflict(text='Gateway already connected')
        ws = web.WebSocketResponse(heartbeat=5, max_msg_size=65536)
        # Reserve before prepare yields, excluding concurrent gateway sessions.
        radio.gateway = ws
        initializer = None
        radio.reset_parsers()
        radio.status, radio.info, radio.channels = {}, {}, {}
        try:
            await ws.prepare(request)
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    if data.get('type') == 'ready' and initializer is None:
                        if data.get('protocol') != 1:
                            raise ValueError('Unsupported gateway protocol')
                        await ws.send_json(dict(type='disarm'))
                        initializer = asyncio.create_task(radio.initialize())
                    elif data.get('type') == 'armed':
                        radio.armed.set()
                    elif data.get('type') == 'watchdog':
                        await radio.stop_ptt()
                elif msg.type == WSMsgType.BINARY and msg.data:
                    if msg.data[0] == 1:
                        radio.control_received(msg.data[1:])
                    elif msg.data[0] == 2:
                        await radio.rx_audio(msg.data[1:])
        except Exception:
            LOG.exception('Gateway session failed')
        finally:
            if initializer:
                initializer.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await initializer
            await radio.stop_ptt()
            radio.gateway = None
            radio.ready = False
            radio.status = {}
            if radio.last_rx:
                await radio.finish_rx()
            radio.recorder.close()
            for future in radio.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError('手机网关断开'))
            radio.pending.clear()
            await ws.close()
            await radio.broadcast(radio.snapshot())
        return ws

    async def control(request):
        origin(request)
        authenticated(request)
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=16384)
        await ws.prepare(request)
        radio.clients.add(ws)
        # ESP32 机头识别：显式 ?client=head / X-Client，或 Origin 带 ":443"
        # （links2004 库固定发 host:443 的 Origin；浏览器走 Funnel 时 Origin 不带端口）。
        # 机头只收精简快照（~1.5 KB），网页/App 客户端仍收全量快照（12 KB），行为不变。
        head_client = (request.query.get('client') == 'head'
                       or request.headers.get('X-Client') == 'n7500-head'
                       or urlsplit(request.headers.get('Origin', '')).netloc.endswith(':443'))
        if head_client:
            radio.head_clients.add(ws)
        label = ('机头' if head_client else '网页') + '@' + (client_ip(request) or '?')
        radio.client_labels[ws] = label
        LOG.info('WS 接入：%s，当前连接 %d（机头 %d）', label, len(radio.clients), len(radio.head_clients))
        initial = radio.snapshot()
        if head_client:
            text = json.dumps(radio.slim_snapshot(initial), ensure_ascii=False, separators=(',', ':'))
            await ws.send_str(text)
            radio.head_last[ws] = (text, time.monotonic())
        else:
            await ws.send_json(initial)
        async def expire():
            await asyncio.sleep(sessions.remaining(request.cookies.get('session', '')))
            await ws.close(code=1008, message=b'Login expired')
        expiry_task = asyncio.create_task(expire())
        conn = session_of(request) or {}
        conn_sid = conn.get('sid')
        conn_user = conn.get('user')
        ptt_started = None
        try:
            async for msg in ws:
                operation = None
                action = None
                try:
                    record = session_of(request)
                    if record is None:
                        break
                    sid = record.get('sid') or conn_sid
                    user = record['user']
                    rights = permissions_of(record)
                    if msg.type == WSMsgType.BINARY:
                        await radio.tx_audio(ws, msg.data)
                    elif msg.type == WSMsgType.TEXT:
                        data = json.loads(msg.data)
                        action = data.get('type')
                        if action == 'ptt_start':
                            if not rights['ptt']:
                                raise ValueError('当前账号没有发射权限，只能收听')
                            await radio.start_ptt(ws)
                            channel = radio.active_channel()
                            ptt_started = time.time()
                            audit.log(user, 'ptt_start',
                                      '开始发射' + (f'（第 {channel+1} 信道）' if isinstance(channel, int) else ''),
                                      sid=sid)
                        elif action == 'ptt_stop':
                            await radio.stop_ptt(ws)
                            if ptt_started is not None:
                                audit.log(user, 'ptt_stop', f'结束发射，时长 {max(1, int(time.time() - ptt_started))} 秒', sid=sid)
                                ptt_started = None
                        elif action == 'ptt_keepalive':
                            radio.touch_ptt(ws)
                        elif action == 'pong':
                            radio.touch_ptt(ws)
                        elif action == 'ping':
                            await ws.send_json(dict(type='pong',sent=data.get('sent')))
                        elif action in ('tune','select','select_tx_channel','select_rx_channel','set_watch_channel',
                                        'power','clear_channel','dual_watch','select_tx_vfo','select_single_watch',
                                        'region','squelch','tail_elim','aprs_watch','move_channel'):
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能修改信道、功率或守候方式')
                            if action == 'move_channel':
                                for key in ('source', 'target'):
                                    if type(data.get(key)) is not int or not 0 <= data[key] < int(radio.info.get('channel_count', 0)):
                                        raise ValueError('信道编号无效')
                                if data['source'] == data['target']:
                                    raise ValueError('源信道和目标信道不能相同')
                            channel_id=(data['source'] if action == 'move_channel' else
                                        (data['channel'] if action not in ('dual_watch','select_tx_vfo','select_single_watch','squelch','tail_elim','aprs_watch')
                                         else radio.active_channel()))
                            operation=dict(id=secrets.token_hex(8), action=action,
                                           channel=channel_id, state='running', message='正在等待电台确认…')
                            radio.last_operation=operation
                            await radio.broadcast(radio.snapshot())
                            LOG.info('Radio operation %s channel=%s started',action,channel_id)
                            if action=='clear_channel':
                                if data.get('confirm') is not True:
                                    raise ValueError('删除设备信道需要明确确认')
                                await radio.clear_channel(channel_id)
                                result=f'第 {channel_id+1} 信道已从电台删除并读回确认为空；原始数据已备份'
                            elif action=='move_channel':
                                await radio.move_channel(data['source'], data['target'])
                                result=(f'已将第 {data["source"]+1} 信道移动到第 {data["target"]+1} 信道'
                                        '（原内容互换，回读验证通过，原始数据已备份）')
                            elif action=='power':
                                await radio.set_power(channel_id,data['level'])
                                label={'low':'低','medium':'中','high':'高'}[data['level']]
                                result=f'主信道第 {channel_id+1} 信道已设为{label}功率（回读验证通过）'
                            elif action=='dual_watch':
                                enabled=data.get('enabled')
                                if not isinstance(enabled,bool):
                                    raise ValueError('双守候开关参数无效')
                                await radio.set_dual_watch(enabled)
                                result=(f'双守候已开启，固件同时守候 A/B；当前 PTT VFO 为 {chr(64+radio.settings.get("selected_vfo",1))}'
                                        if enabled else '双守候已关闭，电台恢复单信道模式')
                            elif action=='select_single_watch':
                                side=data.get('side')
                                if not isinstance(side,str) or side.strip().upper() not in ('A','B'):
                                    raise ValueError('单守线路必须是 A 或 B')
                                side=side.strip().upper()
                                switched=await radio.select_single_watch(side)
                                channel_id=radio.active_channel()
                                operation['channel']=channel_id
                                if switched.get('tx_latched'):
                                    suffix='，PTT 主发射已联动并重同步固件工作信道'
                                elif switched.get('radio_channel')==channel_id:
                                    suffix='，PTT 主发射已联动'
                                else:
                                    suffix='；固件工作信道未确认，发射可能仍在上一线路，请再切一次或重试'
                                result=f'单守线路已切换到 {side} · 第 {channel_id+1} 信道{suffix}'
                            elif action=='select_tx_vfo':
                                vfo=data.get('vfo')
                                if not isinstance(vfo,str) or vfo.strip().upper() not in ('A','B'):
                                    raise ValueError('PTT VFO 必须是 A 或 B')
                                vfo=vfo.strip().upper()
                                await radio.select_tx_vfo(vfo)
                                channel_id=radio.active_channel()
                                operation['channel']=channel_id
                                result=f'PTT 主发射已切换到 VFO {vfo} · 第 {channel_id+1} 信道'
                            elif action=='set_watch_channel':
                                side=data.get('side')
                                if not isinstance(side,str) or side.strip().upper() not in ('A','B'):
                                    raise ValueError('守候信道槽位必须是 A 或 B')
                                side=side.strip().upper()
                                await radio.set_watch_channel(side,channel_id)
                                if side=='B' and radio.aprs_watch:
                                    radio.aprs_watch=False
                                    radio.aprs_channel=None
                                    radio.aprs_saved=None
                                result=f'{side} 路守候信道已切换到第 {channel_id+1} 信道，PTT VFO 不变'
                            elif action=='aprs_watch':
                                await radio.set_aprs_watch(data.get('enabled') is True)
                                result='APRS 守候已开启：B 路守候 144.640' if data.get('enabled') else 'APRS 守候已关闭，B 路恢复原信道'
                            elif action=='squelch':
                                level=data.get('level')
                                if not isinstance(level,int) or isinstance(level,bool):
                                    raise ValueError('禁噪等级必须是 0-15 的整数')
                                await radio.set_squelch(level)
                                result=f'禁噪等级已设为 {level}（回读验证通过）'
                            elif action=='tail_elim':
                                enabled=data.get('enabled')
                                if not isinstance(enabled,bool):
                                    raise ValueError('尾音消除开关参数无效')
                                await radio.set_tail_elim(enabled)
                                result='尾音消除已开启（松开 PTT 不再有静噪尾音）' if enabled else '尾音消除已关闭'
                            elif action=='region':
                                region=data.get('region','')
                                if not isinstance(region,str):
                                    raise ValueError('地区必须是文本')
                                saved=radio.set_region(channel_id,region)
                                await radio.broadcast(radio.snapshot())
                                result=f'第 {channel_id+1} 信道的地区已设为 {saved or "（空）"}'
                            elif action=='tune':
                                await radio.tune(
                                    channel_id, data['rx'], data['tx'],
                                    power=data.get('power', UNSET),
                                    rx_sub_audio=data.get('rx_sub_audio', UNSET),
                                    tx_sub_audio=data.get('tx_sub_audio', UNSET),
                                    name=data.get('name', UNSET),
                                    region=data.get('region', UNSET),
                                    switch=data.get('switch', True) is not False)
                                switch_after=data.get('switch', True) is not False
                                result=(f'已写入并切换到第 {channel_id+1} 信道（频率、名称、功率与亚音读回验证通过）'
                                        if switch_after else
                                        f'已修改第 {channel_id+1} 信道（频率、名称、功率与亚音读回验证通过，未切换当前信道）')
                            elif action=='select_tx_channel':
                                await radio.select_tx_channel(channel_id)
                                result=f'发射信道已手动切换到第 {channel_id+1} 信道，接收守候不受影响'
                            elif action=='select_rx_channel':
                                await radio.select_rx_channel(channel_id)
                                result=f'接收守候信道已切换到第 {channel_id+1} 信道，发射信道不受影响'
                            else:
                                await radio.select_channel(channel_id)
                                result=f'已切换到第 {channel_id+1} 信道（电台状态已确认）'
                            operation.update(state='done',message=result)
                            radio.last_operation=operation
                            radio.remember_operator()
                            audit.log(user, action, result, sid=sid)
                            LOG.info('Radio operation %s channel=%s completed',action,channel_id)
                            await radio.broadcast(radio.snapshot())
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='ok',message=result))
                        elif action == 'operator_restore':
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能改设置记忆')
                            enabled = data.get('enabled')
                            if type(enabled) is not bool:
                                raise ValueError('设置记忆开关必须是布尔值')
                            radio.set_operator_restore(enabled)
                            await radio.broadcast(radio.snapshot())
                            audit.log(user, 'operator_restore',
                                      '开启：网关重连后自动恢复上次设置' if enabled else '关闭：网关重连后不再恢复上次设置',
                                      sid=sid)
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='ok', message=(
                                    '已开启：网关重连后自动恢复上次设置（%s）' % (radio.operator_summary() or '暂无记录')
                                    if enabled else '已关闭：网关重连后不再恢复上次设置')))
                        elif action == 'record':
                            radio.recording = bool(data.get('enabled'))
                            if not radio.recording:
                                radio.recorder.close()
                            radio.remember_operator()
                            await radio.broadcast(radio.snapshot())
                            audit.log(user, 'record', '开启录音' if radio.recording else '关闭录音', sid=sid)
                        elif action == 'monitor_set':
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能改 APRS 监听参数')
                            enabled = data.get('enabled')
                            if type(enabled) is not bool:
                                raise ValueError('APRS / 信令识别开关必须是布尔值')
                            frequency = data.get('frequency', radio.signal_monitor.snapshot().get('frequency'))
                            radio.signal_monitor.set_enabled(enabled, frequency)
                            await radio.broadcast(radio.snapshot())
                            audit.log(user, 'monitor_set', (
                                '开启 APRS / 信令识别，监听频率 %.3f MHz' % radio.signal_monitor.snapshot()['frequency']
                                if enabled else '关闭 APRS / 信令识别'), sid=sid)
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='ok', message=(
                                    'APRS / 信令识别已开启，监听频率 %.3f MHz' % radio.signal_monitor.snapshot()['frequency']
                                    if enabled else 'APRS / 信令识别已关闭，分析缓存已清空')))
                        elif action == 'monitor_clear':
                            radio.signal_monitor.clear()
                            await radio.broadcast(radio.snapshot())
                            audit.log(user, 'monitor_clear', '清空 APRS / 信令识别历史', sid=sid)
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='ok', message='APRS / 信令识别历史已清空'))
                        elif action == 'igate_config':
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能修改 IGATE 上传配置')
                            igate.configure(data.get('changes'))
                            await radio.broadcast(radio.snapshot())
                            audit.log(user, 'igate_config',
                                      '开启 IGATE 上传' if igate.status()['enabled'] else '关闭 IGATE 上传', sid=sid)
                        elif action == 'aprs_send':
                            if not rights['ptt']:
                                raise ValueError('当前账号没有发射权限，不能发送 APRS 报文')
                            source = str(data.get('source') or '').strip()
                            destination = str(data.get('destination') or 'APRS').strip()
                            info = str(data.get('info') or '').strip()
                            path = data.get('path') or []
                            if not source or not info:
                                raise ValueError('APRS 报文需要填写来源呼号和报文内容')
                            if len(info.encode('utf-8')) > 156:
                                raise ValueError('APRS 报文内容不能超过 156 字节')
                            if isinstance(path, str):
                                path = [p for p in path.split(',') if p.strip()]
                            if not isinstance(path, list) or len(path) > 3:
                                raise ValueError('APRS 路径最多 3 跳')
                            channel_id = data.get('channel_id')
                            if channel_id is not None and (not isinstance(channel_id, int) or isinstance(channel_id, bool) or not 0 <= channel_id < 32):
                                raise ValueError('APRS 发射信道无效')
                            frame = encode_ax25_ui(source, destination, info, path)
                            await radio.send_tnc_frame(frame, channel_id)
                            digest = f'{source}>{destination}:{info[:60]}'
                            audit.log(user, 'aprs_send', digest, sid=sid)
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='ok', message='APRS 报文已通过电台内置 TNC 发出'))
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='igate', igate=igate.status()))
                                await ws.send_json(dict(type='ok', message=(
                                    'IGATE 已开启，正在连接 APRS-IS' if igate.status()['enabled']
                                    else 'IGATE 已关闭')))
                        elif action == 'igate_status':
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='igate', igate=igate.status()))
                        elif action == 'bss_read':
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能读取信令设置')
                            raw_bss=await radio.read_bss_settings()
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='bss', bss=radio.bss, bss_hex=raw_bss.hex()))
                        elif action == 'bss_set':
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能修改信令设置')
                            changes=data.get('changes')
                            if not isinstance(changes, dict) or not changes:
                                raise ValueError('缺少信令设置改动')
                            await radio.write_bss_settings(changes)
                            audit.log(user, 'bss_set', data.get('message') or '信令设置已保存（回读验证通过）', sid=sid)
                            with contextlib.suppress(ConnectionError):
                                await ws.send_json(dict(type='bss', bss=radio.bss, bss_hex=radio.bss_raw.hex()))
                                await ws.send_json(dict(type='ok', message=data.get('message') or '信令设置已保存（回读验证通过）'))
                        elif action == 'diagnostics':
                            if not rights['settings']:
                                raise ValueError('当前账号没有电台设置权限，不能读取电台诊断数据')
                            raw_settings=await radio.read_settings()
                            raw_status=await radio.rpc(20)
                            bss_hex=''; bss=None; bss_error=''
                            try:
                                raw_bss=await radio.read_bss_settings()
                                bss_hex=raw_bss.hex(); bss=radio.bss
                            except Exception as bss_exc:
                                bss_error=str(bss_exc)
                                bss_hex=radio.bss_raw.hex()
                            await ws.send_json(dict(type='diagnostics',settings_hex=raw_settings.hex(),
                                                    status_hex=raw_status.hex(),settings=radio.settings,
                                                    status=status_dict(raw_status),
                                                    bss_hex=bss_hex,bss=bss,bss_error=bss_error))
                except Exception as exc:
                    await radio.stop_ptt(ws)
                    if ptt_started is not None:
                        audit.log(conn_user or '', 'ptt_stop',
                                  f'发射中断，时长 {max(1, int(time.time() - ptt_started))} 秒', sid=conn_sid)
                        ptt_started = None
                    if operation is not None:
                        operation.update(state='error',message=str(exc))
                        radio.last_operation=operation
                        await radio.broadcast(radio.snapshot())
                        LOG.warning('Radio operation failed: %s',str(exc))
                    if action and action not in ('ping', 'ptt_keepalive'):
                        audit.log(conn_user or '', action, '失败：' + str(exc), sid=conn_sid)
                    with contextlib.suppress(ConnectionError):
                        await ws.send_json(dict(type='error', message=str(exc)))
        finally:
            expiry_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await expiry_task
            if ptt_started is not None:
                audit.log(conn_user or '', 'ptt_stop',
                          f'连接断开，发射自动结束，时长 {max(1, int(time.time() - ptt_started))} 秒', sid=conn_sid)
                ptt_started = None
            await radio.stop_ptt(ws)
            radio.clients.discard(ws)
            radio.head_clients.discard(ws)
            radio.head_last.pop(ws, None)
            dropped = radio.client_labels.pop(ws, '客户端')
            LOG.info('WS 断开：%s，剩余连接 %d（机头 %d）', dropped, len(radio.clients), len(radio.head_clients))
            await ws.close()
        return ws

    async def audio_stream(request):
        origin(request)
        authenticated(request)
        format=request.query.get('format','voice')
        if format not in ('voice','pcm'):
            raise web.HTTPBadRequest(text='Unsupported audio format')
        ws=web.WebSocketResponse(heartbeat=10,max_msg_size=2048)
        await ws.prepare(request)
        await ws.send_json(dict(type='audio_format',codec='mulaw' if format=='voice' else 'pcm',
                                rate=16000 if format=='voice' else RATE))
        subscriber=AudioSubscriber(ws,format)
        radio.listeners.add(subscriber)
        subscriber.start()
        async def expire_audio():
            await asyncio.sleep(sessions.remaining(request.cookies.get('session','')))
            await ws.close(code=1008,message=b'Login expired')
        expiry=asyncio.create_task(expire_audio())
        try:
            async for msg in ws:
                if session_of(request) is None:break
        finally:
            expiry.cancel()
            with contextlib.suppress(asyncio.CancelledError):await expiry
            radio.listeners.discard(subscriber)
            await subscriber.close()
            await ws.close()
        return ws

    async def files(request):
        authenticated(request)
        # Scanning the directory and opening WAV headers must not run on the
        # event loop: it used to block audio for seconds after every transmission.
        items = await asyncio.to_thread(radio.recorder.files)
        response = web.json_response(items, headers={'Cache-Control': 'no-store'})
        response.enable_compression()
        return response

    RECORDING_NAME = re.compile(r'\d{8}T\d{6}-(rx|tx)-[a-f0-9]{8}\.(?:wav|ogg)')

    def stored_recording(request):
        """Resolve a stored recording, accepting both Opus and legacy WAV."""
        name = request.match_info['name']
        if not RECORDING_NAME.fullmatch(name):
            raise web.HTTPNotFound()
        file = radio.recorder.directory / name
        if not file.is_file() or file in {v[2] for v in radio.recorder.active.values()}:
            raise web.HTTPNotFound()
        return name, file

    async def wav_copy(file):
        """Temporary 32 kHz WAV for export, ASR and Morse (Opus is stored)."""
        return await asyncio.to_thread(export_wav, file, radio.recorder.exports)

    async def morse_decode(request):
        origin(request)
        authenticated(request)
        name, file = stored_recording(request)
        temp = await wav_copy(file)
        try:
            text = await asyncio.to_thread(morse_for_recording, temp)
        except RuntimeError as exc:
            raise web.HTTPUnprocessableEntity(text=str(exc))
        finally:
            if temp != file:
                temp.unlink(missing_ok=True)
        return web.json_response({'name': name, 'text': text}, headers={'Cache-Control': 'no-store'})

    signal_cache = {}
    signal_slots = asyncio.Semaphore(2)

    def remember_signal(key, report):
        if len(signal_cache) > 512:
            oldest = next(iter(signal_cache))
            signal_cache.pop(oldest, None)
        signal_cache[key] = report

    async def signal_worker():
        """Decode tail signaling on the N1 box itself as recordings finish.

        Only recordings announced by the recorder are decoded: no periodic
        directory scans, and pruning runs here instead of on the audio path.
        The web page no longer asks for per-bubble decodes.
        """
        next_prune = 0.0
        while True:
            try:
                await asyncio.sleep(1.0)
                now = time.monotonic()
                if radio.recorder.prune_requested() and now >= next_prune:
                    next_prune = now + 5.0
                    await asyncio.to_thread(radio.recorder.prune)
                for name in radio.recorder.take_closed():
                    path = radio.recorder.directory / name
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    if stat.st_size < 512:
                        continue
                    key = (name, stat.st_mtime_ns, stat.st_size)
                    if key in signal_cache:
                        continue
                    try:
                        report = await asyncio.to_thread(analysis_process.analyze_tail, path)
                    except Exception:
                        LOG.warning('尾音信令后台解码失败：%s', name, exc_info=True)
                        continue
                    remember_signal(key, report)
                    if report.get('detected'):
                        LOG.info('尾音信令：%s %s', name, report.get('summary') or '检测到信令')
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception('尾音信令后台解码循环失败')

    async def recording_signal(request):
        authenticated(request)
        name, file = stored_recording(request)
        try:
            stat = file.stat()
            key = (name, stat.st_mtime_ns, stat.st_size)
        except OSError:
            raise web.HTTPNotFound()
        report = signal_cache.get(key)
        if report is None:
            # Fallback for direct API callers; the page itself no longer polls
            # this endpoint, the background worker fills the cache instead.
            async with signal_slots:
                report = signal_cache.get(key)
                if report is None:
                    report = await asyncio.to_thread(analysis_process.analyze_tail, file)
                    remember_signal(key, report)
        return web.json_response(dict(report, name=name), headers={'Cache-Control': 'no-store'})

    async def delete_recording(request):
        origin(request)
        record = require(request, 'settings')
        name, file = stored_recording(request)
        try:
            await asyncio.to_thread(radio.recorder.delete, name)
        except OSError:
            raise web.HTTPNotFound(text='录音不存在或无法删除')
        for key in [key for key in signal_cache if key[0] == name]:
            signal_cache.pop(key, None)
        LOG.info('删除录音：%s（%s）', name, record.get('user'))
        return web.json_response({'ok': True, 'name': name}, headers={'Cache-Control': 'no-store'})

    async def set_recording_kept(request):
        origin(request)
        record = require(request, 'settings')
        name, file = stored_recording(request)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        kept = bool(payload.get('kept', True)) if isinstance(payload, dict) else True
        try:
            await asyncio.to_thread(radio.recorder.set_kept, name, kept)
            protected = await asyncio.to_thread(radio.recorder.is_protected, name)
        except OSError:
            raise web.HTTPNotFound(text='录音不存在或无法保存')
        LOG.info('%s录音：%s（%s）', '保存' if kept else '取消保存', name, record.get('user'))
        return web.json_response({'ok': True, 'name': name, 'kept': kept, 'protected': protected},
                                 headers={'Cache-Control': 'no-store'})

    async def download(request):
        authenticated(request)
        name, file = stored_recording(request)
        wanted = request.query.get('format')
        if wanted == 'wav' and file.suffix != '.wav':
            # Playback streams the stored Opus; only an explicit export pays for WAV.
            temp = await wav_copy(file)
            return web.FileResponse(temp, headers={
                'Cache-Control': 'no-store',
                'Content-Disposition': f'attachment; filename="{file.stem}.wav"',
            })
        if wanted == 'opus':
            # Same story for Opus: an old WAV recording is encoded once on export.
            target = await asyncio.to_thread(export_opus, file, radio.recorder.exports)
            return web.FileResponse(target, headers={
                'Cache-Control': 'no-store',
                'Content-Type': 'audio/ogg',
                'Content-Disposition': f'attachment; filename="{file.stem}.ogg"',
            })
        headers = {'Cache-Control': 'no-store'}
        if file.suffix == '.ogg':
            # aiohttp guesses octet-stream for .ogg, which <audio> refuses to play.
            headers['Content-Type'] = 'audio/ogg'
        return web.FileResponse(file, headers=headers)

    async def transcribe(request):
        origin(request)
        authenticated(request)
        name, file = stored_recording(request)
        temp = await wav_copy(file)
        try:
            text = await radio.transcriber.transcribe(temp)
        except RuntimeError as exc:
            raise web.HTTPServiceUnavailable(text=str(exc))
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='语音识别超时，请稍后重试')
        except Exception as exc:
            LOG.warning('Transcription failed for %s: %s', name, exc)
            raise web.HTTPBadGateway(text='语音识别失败，请稍后重试')
        finally:
            if temp != file:
                temp.unlink(missing_ok=True)
        return web.json_response({'name': name, 'text': text}, headers={'Cache-Control': 'no-store'})

    async def index(request):
        return web.FileResponse(ROOT / 'static' / 'index.html',headers={'Cache-Control':'no-cache'})

    async def demo_page(request):
        # The shareable simulator: same page, but demo-mock.js fakes the device.
        return web.FileResponse(ROOT / 'static' / 'index.html',headers={'Cache-Control':'no-cache'})

    async def leaflet_js(request):
        return web.FileResponse(ROOT / 'static' / 'leaflet.js',headers={'Cache-Control':'public, max-age=86400'})

    async def leaflet_css(request):
        return web.FileResponse(ROOT / 'static' / 'leaflet.css',headers={'Cache-Control':'public, max-age=86400'})

    async def demo_mock(request):
        return web.FileResponse(ROOT / 'static' / 'demo-mock.js',headers={'Cache-Control':'no-cache'})

    async def simulator_page(request):
        path = ROOT / 'static' / 'simulator.html'
        if not path.is_file():
            raise web.HTTPNotFound(text='simulator not built yet; run deploy/build-demo.py')
        return web.FileResponse(path, headers={'Cache-Control': 'no-cache'})

    async def local_webview(request):
        return web.FileResponse(ROOT / 'static' / 'local-webview.html', headers={'Cache-Control':'no-cache'})

    async def worklet(request):
        return web.FileResponse(ROOT / 'static' / 'pcm-worklet.js',headers={'Cache-Control':'no-cache'})

    async def natural_voice(request):
        return web.FileResponse(ROOT / 'static' / 'natural-voice.js', headers={'Cache-Control':'no-cache'})

    async def keytest_page(request):
        # Diagnostic page: proves whether a Bluetooth page-turner actually
        # reaches a web page on this phone, before building anything on it.
        return web.FileResponse(ROOT / 'static' / 'keytest.html', headers={'Cache-Control':'no-cache'})

    async def lifetime(app):
        task = asyncio.create_task(radio.watchdog())
        lease_task = asyncio.create_task(radio.lease_loop())
        signal_task = asyncio.create_task(signal_worker())
        await igate.start()
        yield
        await radio.stop_ptt()
        for pending in (task, lease_task, signal_task):
            pending.cancel()
        for pending in (task, lease_task, signal_task):
            with contextlib.suppress(asyncio.CancelledError):
                await pending
        await igate.close()
        await tailscale.close()
        radio.recorder.close()
        with contextlib.suppress(Exception):
            analysis_process.close()

    app.cleanup_ctx.append(lifetime)
    async def shutdown(app):
        await radio.stop_ptt()
        for record in list(sessions.records.values()):
            audit.close_session(record.get('sid'), 'restart')
        for client in list(radio.clients):
            await client.close(code=1001, message=b'Server shutdown')
        for subscriber in list(radio.listeners):
            await subscriber.ws.close(code=1001,message=b'Server shutdown')
        if radio.gateway is not None:
            await radio.gateway.close(code=1001, message=b'Server shutdown')
    app.on_shutdown.append(shutdown)
    app.router.add_get('/', index)
    app.router.add_get('/demo', demo_page)
    app.router.add_get('/demo-mock.js', demo_mock)
    app.router.add_get('/leaflet.js', leaflet_js)
    app.router.add_get('/leaflet.css', leaflet_css)
    app.router.add_get('/simulator.html', simulator_page)
    app.router.add_get('/local-webview', local_webview)
    app.router.add_get('/pcm-worklet.js', worklet)
    app.router.add_get('/natural-voice.js', natural_voice)
    app.router.add_get('/keytest', keytest_page)
    app.router.add_post('/login', login)
    app.router.add_post('/logout', logout)
    app.router.add_get('/api/me', whoami)
    app.router.add_get('/api/users', list_users)
    app.router.add_get('/api/users/{name}/audit', user_audit)
    app.router.add_post('/api/users', create_user)
    app.router.add_patch('/api/users/{name}', update_user)
    app.router.add_delete('/api/users/{name}', delete_user)
    app.router.add_post('/api/password', change_password)
    app.router.add_get('/api/htroom/state', ht_state)
    app.router.add_post('/api/htroom/login', ht_login)
    app.router.add_post('/api/htroom/logout', ht_logout)
    app.router.add_get('/api/htroom/channels', ht_channels)
    app.router.add_post('/api/htroom/join', ht_join)
    app.router.add_post('/api/htroom/leave', ht_leave)
    app.router.add_post('/api/htroom/active', ht_active)
    app.router.add_post('/api/htroom/mute', ht_mute)
    app.router.add_get('/api/htroom/members', ht_members)
    app.router.add_post('/api/htroom/chat', ht_chat_send)
    app.router.add_get('/api/htroom/voice/{vid}', ht_voice_clip)
    app.router.add_get('/htroom', ht_room_ws)
    app.router.add_get('/api/system', system_status)
    app.router.add_post('/api/settings/tx', update_tx)
    app.router.add_post('/api/settings/control-token', update_control_token)
    app.router.add_post('/api/tailscale/login', tailscale_login)
    app.router.add_post('/api/tailscale/serve', tailscale_serve)
    app.router.add_post('/api/tailscale/funnel', tailscale_funnel)
    app.router.add_get('/gateway', gateway)
    app.router.add_get('/control', control)
    app.router.add_get('/audio',audio_stream)
    app.router.add_get('/recordings', files)
    app.router.add_get('/recordings/{name}', download)
    app.router.add_delete('/recordings/{name}', delete_recording)
    app.router.add_post('/recordings/{name}/keep', set_recording_kept)
    app.router.add_get('/recordings/{name}/signal', recording_signal)
    app.router.add_post('/recordings/{name}/transcribe', transcribe)
    app.router.add_post('/recordings/{name}/morse', morse_decode)
    return app


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    # kill -USR1 dumps every thread's Python stack into the log (diagnostics).
    try:
        import faulthandler, signal as _signal
        if hasattr(_signal, 'SIGUSR1'):
            faulthandler.register(_signal.SIGUSR1, all_threads=True)
    except (ImportError, OSError, ValueError):
        pass
    port = int(os.environ.get('PORT', '8080'))
    if not 1 <= port <= 65535:
        raise ValueError('PORT out of range')
    web.run_app(create_app(), host='0.0.0.0', port=port, access_log=None)
