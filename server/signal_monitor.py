"""Offline receiver-side APRS and signaling analysis.

The monitor only consumes decoded receive PCM. It never opens PTT, never
writes radio settings, and runs analysis on a bounded background worker so a
noisy burst cannot delay playback, recording, or speech recognition.
"""

import math
import queue
import re
import threading
import time
from collections import deque

try:
    import numpy as np
except Exception:  # pragma: no cover - production reports this as unavailable
    np = None

RATE = 32000
MAX_BURST_SECONDS = 12.0
MAX_EVENTS = 80
APRS_BAUD = 1200
APRS_MARK_HZ = 1200
APRS_SPACE_HZ = 2200

DTMF_ROWS = (697.0, 770.0, 852.0, 941.0)
DTMF_COLS = (1209.0, 1336.0, 1477.0, 1633.0)
DTMF_MAP = (
    ('1', '2', '3', 'A'),
    ('4', '5', '6', 'B'),
    ('7', '8', '9', 'C'),
    ('*', '0', '#', 'D'),
)
CTCSS_TONES = (
    67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5,
    94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0,
    127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2,
    165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9,
    192.8, 196.6, 199.5, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1,
    233.6, 241.8, 250.3, 254.1,
)


def _source_copy(source):
    if not isinstance(source, dict):
        return dict(side='unknown', channel_id=None, channel_name='')
    return dict(side=str(source.get('side') or 'unknown'),
                channel_id=source.get('channel_id') if isinstance(source.get('channel_id'), int) else None,
                channel_name=str(source.get('channel_name') or ''))


def _source_label(source):
    source = _source_copy(source)
    side = source['side'] if source['side'] in ('A', 'B', 'A/B', 'TX') else '未知'
    channel = source['channel_name'] or ('第 %d 信道' % (source['channel_id'] + 1)
                                         if isinstance(source['channel_id'], int) else '')
    return (side + (' · ' + channel if channel else '')).strip()


def _pcm_samples(pcm):
    if np is None or not pcm:
        return None
    raw = np.frombuffer(pcm, dtype='<i2')
    if not raw.size:
        return None
    samples = raw.astype(np.float64) / 32768.0
    return samples


def _crc_x25(data):
    crc = 0xFFFF
    for value in data:
        crc ^= int(value)
        for _ in range(8):
            crc = ((crc >> 1) ^ 0x8408) if crc & 1 else (crc >> 1)
    return crc ^ 0xFFFF


def _clean_hdlc_bits(bits):
    if len(bits) < 17 * 8:
        return None
    cleaned = []
    ones = 0
    for bit in bits:
        if ones == 5:
            if bit != 0:
                return None
            ones = 0
            continue
        cleaned.append(int(bit))
        ones = ones + 1 if bit else 0
    if len(cleaned) < 17 * 8 or len(cleaned) % 8:
        return None
    data = bytearray()
    for start in range(0, len(cleaned), 8):
        value = 0
        for offset in range(8):
            if cleaned[start + offset]:
                value |= 1 << offset
        data.append(value)
    return bytes(data)


def _valid_ax25(data):
    if len(data) < 17:
        return False, None
    # Preferred check: the CRC residue is 0xF0B8 for X.25 FCS.
    residue = 0xFFFF
    for value in data:
        residue ^= int(value)
        for _ in range(8):
            residue = ((residue >> 1) ^ 0x8408) if residue & 1 else (residue >> 1)
    payload, sent = data[:-2], data[-2:]
    good = residue == 0xF0B8
    if not good:
        calculated = _crc_x25(payload)
        good = calculated in (int.from_bytes(sent, 'little'), int.from_bytes(sent, 'big'))
    return good, payload if good else None


def _decode_address(data, start):
    if start + 7 > len(data):
        return None
    callsign = ''.join(chr((value >> 1) & 0x7f) for value in data[start:start + 6]).strip()
    ssid_byte = data[start + 6]
    ssid = (ssid_byte >> 1) & 0x0f
    return (callsign + ('-%d' % ssid if ssid else ''), bool(ssid_byte & 1), start + 7)


def _position_from_info(info):
    if not info:
        return None
    # Standard uncompressed APRS position: DDMM.mmN/DDDMM.mmW.
    match = re.match(r'([!=@/])(\d{2})(\d{2}\.\d{2})([NS])([/\\>])(\d{3})(\d{2}\.\d{2})([EW])', info)
    if match:
        lat = int(match.group(2)) + float(match.group(3)) / 60.0
        lon = int(match.group(6)) + float(match.group(7)) / 60.0
        if match.group(4) == 'S':
            lat = -lat
        if match.group(8) == 'W':
            lon = -lon
        symbol = info[match.end()] if len(info) > match.end() else ''
        comment = info[match.end() + 1:] if symbol else ''
        return dict(latitude=round(lat, 6), longitude=round(lon, 6),
                    display='%.6f, %.6f' % (lat, lon), symbol=symbol,
                    comment=comment, format='uncompressed')
    return None


def parse_aprs_packet(payload):
    """Parse a CRC-valid UI AX.25 packet into a compact APRS event."""
    start = 0
    destination = source = None
    path = []
    while start + 7 <= len(payload):
        address = _decode_address(payload, start)
        if address is None:
            return None
        call, last, next_start = address
        if destination is None:
            destination = call
        elif source is None:
            source = call
        else:
            path.append(call)
        start = next_start
        if last:
            break
    if source is None or start + 2 > len(payload):
        return None
    control = payload[start]
    pid = payload[start + 1]
    info = payload[start + 2:].decode('utf-8', errors='replace')
    if control != 0x03 or pid not in (0xF0, 0xCF):
        # Keep a useful raw event even for a non-UI frame from the same station.
        kind = 'AX.25 帧'
    else:
        kind = 'APRS'
    position = _position_from_info(info)
    message = ''
    message_target = ''
    if info.startswith(':'):
        parts = info.split(':', 2)
        if len(parts) >= 3:
            kind = 'APRS 消息'
            message_target = parts[1].strip()
            message = parts[2].strip()
    elif info.startswith('>'):
        kind = 'APRS 状态'
    elif info.startswith(("'", '`')):
        kind = 'APRS Mic-E'
    elif not position and info.startswith(('!', '=', '@', '/')):
        kind = 'APRS 位置'
    summary_parts = [source]
    if destination:
        summary_parts.append('>' + destination)
    if path:
        summary_parts.append('经 ' + '、'.join(path))
    if position:
        summary_parts.append(position['display'])
    elif message_target:
        summary_parts.append('发给 ' + message_target + ('：' + message if message else ''))
    elif info:
        summary_parts.append(info[:90])
    return dict(source=source, destination=destination, path=path,
                kind=kind, info=info, position=position,
                message_target=message_target, message=message,
                summary=' · '.join(summary_parts), raw=payload.hex())


def _hdlc_frames_from_decisions(tone_bits):
    if np is None or len(tone_bits) < 2:
        return []
    # AX.25 NRZI: no transition means 1, a transition means 0.
    nrzi = np.equal(tone_bits[1:], tone_bits[:-1]).astype(np.uint8)
    bits = nrzi.tolist()
    flags = []
    window = 0
    for index, bit in enumerate(bits):
        window = ((window << 1) | bit) & 0xff
        if window == 0x7e:
            flags.append(index - 7)
    frames = []
    for previous, current in zip(flags, flags[1:]):
        if current <= previous + 8:
            continue
        candidate = _clean_hdlc_bits(bits[previous + 8:current])
        if not candidate:
            continue
        good, payload = _valid_ax25(candidate)
        if good and payload:
            frames.append(payload)
    return frames


def decode_aprs_audio(samples, rate=RATE):
    """Decode 1200-baud Bell-202 APRS/AX.25 packets from a PCM burst."""
    if np is None or samples is None or len(samples) < int(rate * .15):
        return []
    x = np.asarray(samples, dtype=np.float64)
    if x.size > int(rate * MAX_BURST_SECONDS):
        x = x[:int(rate * MAX_BURST_SECONDS)]
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak < .005:
        return []

    spb = float(rate) / APRS_BAUD
    win = max(8, int(round(spb * .66)))
    n = len(x)
    time_index = np.arange(n, dtype=np.float64)
    mark_base = x * np.exp(-2j * np.pi * APRS_MARK_HZ * time_index / rate)
    space_base = x * np.exp(-2j * np.pi * APRS_SPACE_HZ * time_index / rate)

    def centered_window(base):
        left = win // 2
        right = win - left - 1
        padded = np.pad(base, (left, right), mode='constant')
        cumulative = np.concatenate(([0j], np.cumsum(padded)))
        return np.abs(cumulative[win:] - cumulative[:-win])

    mark = centered_window(mark_base)
    space = centered_window(space_base)
    if not len(mark):
        return []
    decisions = mark > space
    # The matched filters are sampled over one bit. Try every clock phase; a
    # successful AX.25 CRC is the final gate, so random speech cannot be shown
    # as a packet.
    frames = []
    seen = set()
    first_center = min(win // 2, n - 1)
    for phase_index in range(0, int(math.ceil(spb * 2)) + 8):
        phase = phase_index / 2.0
        idx = np.floor(np.arange(int((n - first_center) / spb) + 1) * spb + first_center + phase).astype(int)
        idx = idx[(idx >= 0) & (idx < n)]
        if len(idx) < 64:
            continue
        tone_bits = decisions[idx]
        for frame in _hdlc_frames_from_decisions(tone_bits):
            key = frame[:80]
            if key in seen:
                continue
            # _hdlc_frames_from_decisions already removed and validated FCS.
            parsed = parse_aprs_packet(frame)
            if parsed:
                parsed['raw'] = frame.hex()
                parsed['kriss'] = False
                frames.append(parsed)
                seen.add(key)
    return frames


def detect_dtmf(samples, rate=RATE):
    if np is None or samples is None or len(samples) < int(rate * .04):
        return []
    x = np.asarray(samples, dtype=np.float64)
    frame = max(128, int(round(rate * .03)))
    hop = max(32, int(round(rate * .01)))
    if len(x) < frame:
        return []
    windows = np.lib.stride_tricks.sliding_window_view(x, frame)[::hop]
    if not len(windows):
        return []
    taper = np.hanning(frame)
    tone_time = np.arange(frame, dtype=np.float64) / rate
    frequencies = DTMF_ROWS + DTMF_COLS
    projections = np.exp(-2j * np.pi * np.outer(frequencies, tone_time))
    projected = np.abs(windows * taper @ projections.conj().T)
    energy = np.sqrt(np.sum((windows * taper) ** 2, axis=1)) + 1e-12
    scores = projected / energy[:, None]
    rows = scores[:, :4]
    cols = scores[:, 4:]
    row_index = np.argmax(rows, axis=1)
    col_index = np.argmax(cols, axis=1)
    row_score = rows[np.arange(len(rows)), row_index]
    col_score = cols[np.arange(len(cols)), col_index]
    combined = np.sqrt(row_score ** 2 + col_score ** 2)
    row_focus = row_score / (np.sum(rows, axis=1) - row_score + 1e-12)
    col_focus = col_score / (np.sum(cols, axis=1) - col_score + 1e-12)
    # Projection is normalized by window energy. A real DTMF pair produces
    # scores near sqrt(N/2); random noise stays near 1. Requiring both a high
    # absolute score and a clear peak among the row/column candidates avoids
    # mistaking speech formants or white noise for a keypad tone.
    valid = ((row_score > 8.0) & (col_score > 8.0) & (combined > 12.0)
             & (row_focus > 1.5) & (col_focus > 1.5))
    detected = []
    for index in range(len(windows)):
        if not valid[index]:
            continue
        digit = DTMF_MAP[int(row_index[index])][int(col_index[index])]
        detected.append((index, index * hop / rate, digit,
                         float(combined[index])))
    # Group stable tones; require at least two 30 ms windows. Consecutive
    # digits separated by less than 160 ms form one call sequence.
    tones = []
    current = None
    last_index = None
    for index, start_time, digit, score in detected:
        if current and digit == current['digit'] and index - last_index <= 2:
            current['end'] = start_time + frame / rate
            current['frames'] += 1
            current['scores'].append(score)
        else:
            if current:
                tones.append(current)
            current = dict(digit=digit, start=start_time,
                           end=start_time + frame / rate, frames=1,
                           scores=[score])
        last_index = index
    if current:
        tones.append(current)
    tones = [tone for tone in tones if tone['frames'] >= 2]
    sequences = []
    current_sequence = None
    for tone in tones:
        if current_sequence and tone['start'] - current_sequence['end'] <= .16:
            current_sequence['digits'].append(tone['digit'])
            current_sequence['end'] = tone['end']
            current_sequence['scores'].extend(tone['scores'])
        else:
            if current_sequence:
                sequences.append(current_sequence)
            current_sequence = dict(digits=[tone['digit']], start=tone['start'],
                                    end=tone['end'], scores=list(tone['scores']))
    if current_sequence:
        sequences.append(current_sequence)
    return [dict(digits=''.join(item['digits']),
                 start=round(item['start'], 2), end=round(item['end'], 2),
                 confidence=round(min(1.0, max(.5, (sum(item['scores']) / len(item['scores']) - 12.0) / 18.0)), 2))
            for item in sequences]


def detect_ctcss(samples, rate=RATE):
    if np is None or samples is None or len(samples) < int(rate * .55):
        return []
    x = np.asarray(samples, dtype=np.float64)
    frame = int(round(rate * .75))
    hop = int(round(rate * .35))
    if len(x) < frame:
        return []
    windows = np.lib.stride_tricks.sliding_window_view(x, frame)[::hop]
    taper = np.hanning(frame)
    candidates = []
    for window in windows[:12]:
        spectrum = np.abs(np.fft.rfft(window * taper))
        frequencies = np.fft.rfftfreq(frame, 1.0 / rate)
        low_band = (frequencies >= 55) & (frequencies <= 270)
        low_indices = np.where(low_band)[0]
        noise = float(np.median(spectrum[low_indices])) + 1e-12
        for tone in CTCSS_TONES:
            near = np.abs(frequencies - tone) <= 1.6
            if not np.any(near):
                continue
            peak = float(np.max(spectrum[near]))
            ratio = peak / noise
            candidates.append((tone, ratio))
    # The same narrow tone must be present in most usable windows.
    tally = {}
    for tone, ratio in candidates:
        if ratio >= 8.0:
            tally.setdefault(tone, []).append(ratio)
    if not tally:
        return []
    usable = min(len(windows), 12)
    best = None
    for tone, ratios in tally.items():
        if len(ratios) >= max(1, int(usable * .55)):
            score = float(np.median(ratios))
            if best is None or score > best[1]:
                best = (tone, score)
    if not best:
        return []
    tone, ratio = best
    confidence = min(1.0, max(.35, (ratio - 8.0) / 35.0))
    return [dict(tone=round(tone, 1), confidence=round(confidence, 2))]


def analyze_pcm(pcm, source=None, rate=RATE):
    samples = _pcm_samples(pcm)
    if samples is None:
        return []
    events = []
    source = _source_copy(source)
    for packet in decode_aprs_audio(samples, rate):
        events.append(dict(kind='aprs', title=packet.get('kind') or 'APRS',
                           summary=packet.get('summary') or '收到 APRS 报文',
                           detail=packet.get('info') or '',
                           raw=packet.get('raw') or '',
                           source=source, confidence=1.0,
                           data=packet))
    for item in detect_dtmf(samples, rate):
        events.append(dict(kind='dtmf', title='DTMF ' + item['digits'],
                           summary='收到 DTMF 数字序列 ' + item['digits'],
                           detail='持续 %.2f 秒' % (item['end'] - item['start']),
                           source=source, confidence=item['confidence'],
                           data=item))
    for item in detect_ctcss(samples, rate):
        events.append(dict(kind='ctcss', title='CTCSS %.1f Hz' % item['tone'],
                           summary='检测到 CTCSS 亚音 %.1f Hz' % item['tone'],
                           detail='仅供辅助判断；接收信道配置可在控制页查看',
                           source=source, confidence=item['confidence'],
                           data=item))
    return events


class SignalMonitor:
    """Bounded, non-blocking background analyzer for received audio bursts."""

    def __init__(self, rate=RATE, enabled=True, frequency=144.640):
        self.rate = rate
        self._enabled = bool(enabled)
        self._frequency = float(frequency)
        self.max_bytes = int(rate * 2 * MAX_BURST_SECONDS)
        self._pending = bytearray()
        self._pending_source = None
        self._busy = 0
        self._events = deque(maxlen=MAX_EVENTS)
        self._last_source = None
        self._last_analyzed = 0.0
        self._error = ''
        self._revision = 0
        self._generation = 0
        self._sequence = 0
        self._total_events = 0
        self._lock = threading.Lock()
        self._queue = queue.Queue(maxsize=4)
        self._worker = threading.Thread(target=self._run, name='n7500-signal-monitor', daemon=True)
        self._worker.start()

    def feed(self, pcm, source=None):
        if np is None or not pcm or not self._enabled:
            return
        with self._lock:
            if self._pending_source is None:
                self._pending_source = _source_copy(source)
            self._pending.extend(pcm)
            if len(self._pending) > self.max_bytes:
                # Drop only the old prefix. Appending to a bytearray avoids the
                # full-buffer copy caused by ``bytes += chunk`` on every PCM
                # packet; the expensive trim occurs only once per overflow.
                del self._pending[:len(self._pending) - self.max_bytes]

    def finish(self, source=None):
        if not self._enabled:
            return False
        with self._lock:
            if not self._pending:
                return False
            pcm = bytes(self._pending)
            src = self._pending_source or _source_copy(source)
            self._pending.clear()
            self._pending_source = None
            self._busy += 1
            self._last_source = src
            generation = self._generation
        try:
            self._queue.put_nowait((pcm, src, generation))
        except queue.Full:
            # Monitoring must never back-pressure the receiver. Drop the oldest
            # queued burst if a user is rapidly generating many transmissions.
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            else:
                with self._lock:
                    self._busy = max(0, self._busy - 1)
            try:
                self._queue.put_nowait((pcm, src, generation))
            except queue.Full:
                with self._lock:
                    self._busy = max(0, self._busy - 1)
                return False
        return True

    def _run(self):
        while True:
            pcm, source, generation = self._queue.get()
            try:
                events = analyze_pcm(pcm, source, self.rate)
                with self._lock:
                    # A clear operation invalidates results already queued.
                    if generation != self._generation:
                        continue
                    for event in events:
                        now = time.time()
                        self._sequence += 1
                        self._total_events += 1
                        event['time'] = time.strftime('%H:%M:%S', time.localtime(now))
                        event['at'] = now
                        event['source_label'] = _source_label(event.get('source'))
                        event['id'] = '%d-%d' % (int(now * 1000), self._sequence)
                        self._events.appendleft(event)
                    if events:
                        self._revision += 1
                    self._last_analyzed = time.time()
                    self._error = ''
            except Exception as exc:
                with self._lock:
                    self._error = '信号分析失败：' + str(exc)
                    self._revision += 1
            finally:
                with self._lock:
                    self._busy = max(0, self._busy - 1)

    def revision(self):
        with self._lock:
            return self._revision

    def set_enabled(self, enabled, frequency=None):
        enabled = bool(enabled)
        frequency = None if frequency is None else float(frequency)
        if frequency is not None and not 130.0 <= frequency <= 500.0:
            raise ValueError('监听频率必须在 130.000 至 500.000 MHz 之间')
        with self._lock:
            self._enabled = enabled
            if frequency is not None:
                self._frequency = frequency
            self._revision += 1
        if not enabled:
            self.clear()

    def clear(self):
        with self._lock:
            self._generation += 1
            self._pending.clear()
            self._pending_source = None
            self._events.clear()
            self._last_analyzed = 0.0
            self._total_events = 0
            self._revision += 1
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
                self._busy = max(0, self._busy - 1)

    def snapshot(self):
        with self._lock:
            events = list(self._events)
            latest_aprs = next((event for event in events if event.get('kind') == 'aprs'), None)
            latest_dtmf = next((event for event in events if event.get('kind') == 'dtmf'), None)
            latest_ctcss = next((event for event in events if event.get('kind') == 'ctcss'), None)
            return dict(available=np is not None,
                        enabled=self._enabled,
                        frequency=round(self._frequency, 3),
                        analyzing=self._busy,
                        pending_seconds=round(len(self._pending) / (self.rate * 2), 2),
                        last_source=self._last_source,
                        last_source_label=_source_label(self._last_source) if self._last_source else '',
                        last_analyzed=int(self._last_analyzed * 1000) if self._last_analyzed else None,
                        error=self._error,
                        revision=self._revision,
                        event_count=self._total_events,
                        capabilities=['APRS 1200 baud', 'Bell 202', 'AX.25', 'DTMF', 'CTCSS'],
                        events=events[:24],
                        latest=dict(aprs=latest_aprs, dtmf=latest_dtmf, ctcss=latest_ctcss))
