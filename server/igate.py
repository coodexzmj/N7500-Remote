"""APRS-IS IGATE for N7500.

Lifts APRS frames that were decoded locally (from the radio's 1200-baud AFSK)
to an APRS-IS server. Follows the original HT app's IGate path: RF -> internet,
with a qAR gateway tag. Disabled by default; callsign/passcode are stored in a
local config file (mode 0600) and never echoed back to the browser.

The uploader is deliberately conservative: it de-duplicates, rate-limits, and
never lets a network failure affect the receive/analysis path.
"""
import asyncio
import contextlib
import json
import os
import threading
import time
from collections import deque
from pathlib import Path

DEFAULT_SERVER = 'rotate.aprs.net'
DEFAULT_PORT = 14580
DEFAULT_FILTER = 'm/0'          # IGATE only uploads; suppress downlink traffic
KEEPALIVE_SECONDS = 30
DEDUP_SECONDS = 120.0
MIN_INTERVAL = 1.0
MAX_QUEUE = 128
CONNECT_TIMEOUT = 10.0
VERSION = 'N7500-IGATE 0.1'


def tnc2_frame(packet, via=None, path=None):
    """Rebuild a TNC2 monitor frame from a parsed AX.25 APRS packet.

    ``packet`` is the dict returned by signal_monitor.parse_aprs_packet.
    """
    source = str(packet.get('source') or '').strip()
    destination = str(packet.get('destination') or '').strip()
    info = packet.get('info') or ''
    if not source or not destination or not info:
        return ''
    if path is None:
        path = packet.get('path') or []
    parts = [str(item).strip() for item in path if str(item).strip()]
    if via:
        parts.extend(('qAR', str(via).strip()))
    header = source + '>' + destination + (',' + ','.join(parts) if parts else '')
    text = header + ':' + str(info)
    return text.encode('ascii', 'replace').decode('ascii')


class IgateClient:
    """Configurable, fail-safe APRS-IS uploader.

    ``submit`` is called from the signal-analysis thread and only touches a
    lock-protected deque; the async worker owns the socket so a blocking APRS-IS
    server can never stall the receiver.
    """

    def __init__(self, data_dir, on_status=None):
        self.path = Path(data_dir) / 'igate.json'
        self._on_status = on_status
        self._lock = threading.Lock()
        self.config = self._load()
        self._queue = deque()
        self._seen = {}
        self._sent = 0
        self._failed = 0
        self._connected = False
        self._last_error = ''
        self._last_sent = 0.0
        self._task = None
        self._stop = asyncio.Event()

    # -- configuration -------------------------------------------------------
    def _load(self):
        base = dict(enabled=False, callsign='', passcode='',
                    server=DEFAULT_SERVER, port=DEFAULT_PORT, filter=DEFAULT_FILTER)
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                return base
        except (OSError, ValueError):
            return base
        result = dict(base)
        for key in ('callsign', 'passcode', 'server', 'filter'):
            value = data.get(key)
            if isinstance(value, str):
                result[key] = value.strip()
        result['enabled'] = bool(data.get('enabled'))
        try:
            result['port'] = int(data.get('port', DEFAULT_PORT))
        except (TypeError, ValueError):
            result['port'] = DEFAULT_PORT
        return result

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + '.tmp')
            temporary.write_text(json.dumps(self.config, ensure_ascii=False, indent=1) + '\n',
                                 encoding='utf-8')
            with contextlib.suppress(OSError):
                os.chmod(str(temporary), 0o600)
            os.replace(temporary, self.path)
            with contextlib.suppress(OSError):
                os.chmod(str(self.path), 0o600)
        except OSError as exc:
            self._last_error = '配置写入失败：' + str(exc)

    def configure(self, changes):
        """Merge and persist a validated config patch. Returns public status."""
        if not isinstance(changes, dict):
            raise ValueError('IGATE 配置必须是对象')
        allowed = ('enabled', 'callsign', 'passcode', 'server', 'port', 'filter')
        patch = {key: changes[key] for key in allowed if key in changes}
        callsign = str(patch.get('callsign', self.config['callsign'])).strip().upper()[:12]
        if patch.get('passcode') is not None:
            passcode = str(patch['passcode']).strip()[:16]
            if passcode and not passcode.isdigit():
                raise ValueError('APRS-IS passcode 必须是数字')
        server = str(patch.get('server', self.config['server'])).strip()[:80]
        if not server or any(char.isspace() for char in server):
            raise ValueError('APRS-IS 服务器地址无效')
        port = patch.get('port', self.config['port'])
        try:
            port = int(port)
        except (TypeError, ValueError):
            raise ValueError('APRS-IS 端口必须是数字')
        if not 1 <= port <= 65535:
            raise ValueError('APRS-IS 端口超出范围')
        igate_filter = str(patch.get('filter', self.config['filter'])).strip()[:120]
        if any(char.isspace() for char in igate_filter):
            # APRS-IS filter spec must be a single token.
            igate_filter = igate_filter.replace(' ', '')
        enabled = patch.get('enabled', self.config['enabled'])
        if 'enabled' in patch and type(enabled) is not bool:
            raise ValueError('IGATE 开关必须是布尔值')
        self.config.update(dict(enabled=bool(enabled), callsign=callsign,
                                server=server, port=port, filter=igate_filter))
        if 'passcode' in patch:
            self.config['passcode'] = str(patch['passcode']).strip()[:16]
        self._save()
        self._last_error = ''
        self._notify()
        return self.status()

    def status(self):
        """Public status. Passcode is never included."""
        with self._lock:
            return dict(enabled=bool(self.config['enabled']),
                        configured=bool(self.config['callsign'] and self.config['passcode']),
                        callsign=self.config['callsign'],
                        server=self.config['server'], port=self.config['port'],
                        filter=self.config['filter'],
                        connected=bool(self._connected),
                        queued=len(self._queue), sent=self._sent, failed=self._failed,
                        last_error=self._last_error,
                        last_sent=self._last_sent)

    def _notify(self):
        if self._on_status is None:
            return
        try:
            self._on_status(self.status())
        except Exception:
            pass

    # -- receive side --------------------------------------------------------
    def submit(self, event):
        """Accept a decoded APRS event from the analyzer thread. Non-blocking."""
        if not isinstance(event, dict):
            return False
        packet = event.get('data') if isinstance(event.get('data'), dict) else event
        if not self.config['enabled'] or not self.config['callsign'] or not self.config['passcode']:
            return False
        frame = tnc2_frame(packet, via=self.config['callsign'])
        if not frame:
            return False
        key = packet.get('raw') or (frame.split(':', 1)[0] + ':' + frame.split(':', 1)[-1][:60])
        now = time.time()
        with self._lock:
            if len(self._seen) > 512:
                for old in [k for k, t in self._seen.items() if now - t > DEDUP_SECONDS]:
                    self._seen.pop(old, None)
            if key in self._seen and now - self._seen[key] < DEDUP_SECONDS:
                return False
            self._seen[key] = now
            if len(self._queue) >= MAX_QUEUE:
                self._queue.popleft()
            self._queue.append((now, frame))
        return True

    # -- async uploader ------------------------------------------------------
    async def start(self):
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name='n7500-igate')

    async def close(self):
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        with self._lock:
            self._connected = False
        self._notify()

    async def _run(self):
        backoff = 3.0
        while not self._stop.is_set():
            if not self.config['enabled'] or not self.config['callsign'] or not self.config['passcode']:
                await asyncio.sleep(2.0)
                continue
            try:
                await self._session()
                backoff = 3.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                with self._lock:
                    self._failed += 1
                    self._connected = False
                    self._last_error = str(exc)[:180]
                self._notify()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _session(self):
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.config['server'], self.config['port']),
            timeout=CONNECT_TIMEOUT)
        try:
            login = 'user %s pass %s vers %s filter %s\r\n' % (
                self.config['callsign'], self.config['passcode'], VERSION, self.config['filter'])
            writer.write(login.encode('ascii', 'replace'))
            await writer.drain()
            with self._lock:
                self._connected = True
                self._last_error = ''
            self._notify()
            last_keepalive = time.monotonic()
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_keepalive >= KEEPALIVE_SECONDS:
                    writer.write(('# %s keepalive\r\n' % VERSION).encode('ascii'))
                    await writer.drain()
                    last_keepalive = now
                item = None
                with self._lock:
                    if self._queue and time.time() - max(self._last_sent, 0) >= MIN_INTERVAL:
                        item = self._queue.popleft()
                if item is not None:
                    _, frame = item
                    writer.write((frame + '\r\n').encode('ascii', 'replace'))
                    await writer.drain()
                    with self._lock:
                        self._sent += 1
                        self._last_sent = time.time()
                    self._notify()
                    continue
                await asyncio.sleep(0.2)
        finally:
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()
            with self._lock:
                self._connected = False
            self._notify()
