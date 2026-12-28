"""Offline receiver-side APRS and signaling analysis.

The monitor only consumes decoded receive PCM. It never opens PTT, never
writes radio settings, and runs analysis on a bounded background worker so a
noisy burst cannot delay playback, recording, or speech recognition.
"""

import math
import os
import queue
import re
import threading
import time
from collections import deque

# Single-threaded BLAS: multi-threaded matrix helpers spin extra CPU cores on
# the N1 and make the live audio event loop stutter.
for _threads_var in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS',
                     'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ.setdefault(_threads_var, '1')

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


def _clean_hdlc_bits(bits, min_bytes=17):
    if len(bits) < min_bytes * 8:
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
    if len(cleaned) < min_bytes * 8 or len(cleaned) % 8:
        return None
    data = bytearray()
    for start in range(0, len(cleaned), 8):
        value = 0
        for offset in range(8):
            if cleaned[start + offset]:
                value |= 1 << offset
        data.append(value)
    return bytes(data)


def _valid_hdlc(data, min_payload=4):
    if len(data) < min_payload + 2:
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


def _valid_ax25(data):
    if len(data) < 17:
        return False, None
    return _valid_hdlc(data, 15)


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


BSS_FIELD_TYPES = {
    0x20: '来源呼号', 0x21: '目标呼号', 0x24: '消息', 0x25: '位置',
    0x27: '位置请求', 0x28: '呼叫请求',
}
BSS_LOCATION_SCALE = 30000.0


def _bss_signed24(chunk):
    value = int.from_bytes(chunk, 'big')
    return value - 0x1000000 if value & 0x800000 else value


def _parse_bss_location(value):
    """Decode the 12-byte BSS location blob: 24-bit lat/lon fixed point
    (degrees * 30000), 16-bit altitude, speed and heading (0xFFFF = unknown).
    """
    if len(value) < 6:
        return None
    latitude = _bss_signed24(value[0:3]) / BSS_LOCATION_SCALE
    longitude = _bss_signed24(value[3:6]) / BSS_LOCATION_SCALE
    if not (-90.0 <= latitude <= 90.0) or not (-180.0 <= longitude <= 180.0):
        return None
    location = dict(latitude=round(latitude, 5), longitude=round(longitude, 5),
                    altitude=None, speed=None, heading=None, raw=value.hex())
    if len(value) >= 8:
        altitude = int.from_bytes(value[6:8], 'big', signed=True)
        location['altitude'] = None if altitude == -1 else altitude
    if len(value) >= 10:
        speed = int.from_bytes(value[8:10], 'big')
        location['speed'] = None if speed == 0xFFFF else speed
    if len(value) >= 12:
        heading = int.from_bytes(value[10:12], 'big')
        location['heading'] = None if heading == 0xFFFF else heading
    return location


def _format_bss_location(location):
    if not location or 'latitude' not in location:
        return ''
    latitude, longitude = location['latitude'], location['longitude']
    text = '%.5f°%s %.5f°%s' % (abs(latitude), 'N' if latitude >= 0 else 'S',
                                abs(longitude), 'E' if longitude >= 0 else 'W')
    if location.get('altitude') is not None:
        text += ' 高度 %d' % location['altitude']
    return text


def _parse_bss_tlvs(payload, start):
    fields = []
    counter = None
    index = start
    while index < len(payload):
        length = payload[index]
        if length == 0x85:
            if index + 3 > len(payload):
                return None
            counter = int.from_bytes(payload[index + 1:index + 3], 'big')
            index += 3
            continue
        if length < 1 or index + length + 1 > len(payload):
            return None
        field_type = payload[index + 1]
        value = payload[index + 2:index + length + 1]
        fields.append((field_type, value))
        index += length + 1
    if not fields or fields[0][0] not in BSS_FIELD_TYPES:
        return None
    if not any(field_type in BSS_FIELD_TYPES for field_type, _ in fields):
        return None
    return fields, counter


def parse_bss_payload(payload):
    """Parse the proprietary BSS length/type/value packet carried by AFSK.

    Stock firmware emits the 0x01 marker directly followed by TLVs, while
    some radios (N7500 tail ident seen on air) insert a short fixed header
    between 0x01 and the first TLV. Scan forward for a TLV stream that
    consumes the rest of the payload so both layouts decode.
    """
    if not payload or payload[0] != 0x01:
        return None
    parsed_fields = None
    offset = 1
    for start in range(1, len(payload) - 2):
        result = _parse_bss_tlvs(payload, start)
        if result:
            parsed_fields = result
            offset = start
            break
    if not parsed_fields:
        return None
    fields, counter = parsed_fields
    parsed = dict(kind='BSS', title='BSS', from_='', to='', message='',
                  location=None, fields=[], message_counter=counter,
                  raw=payload.hex(), prefix=payload[1:offset].hex())
    parts = []
    for field_type, value in fields:
        name = BSS_FIELD_TYPES.get(field_type, '0x%02X' % field_type)
        if field_type in (0x20, 0x21, 0x24, 0x27, 0x28):
            text = value.decode('utf-8', errors='replace').strip('\x00 ').strip()
            if field_type == 0x20:
                parsed['from_'] = text
            elif field_type == 0x21:
                parsed['to'] = text
            elif field_type == 0x24:
                parsed['message'] = text
            parsed['fields'].append(dict(type=field_type, name=name, text=text))
            if text:
                parts.append('%s %s' % (name, text))
        elif field_type == 0x25:
            location = _parse_bss_location(value)
            if location:
                parsed['location'] = location
                text = _format_bss_location(location)
            else:
                parsed['location'] = dict(raw=value.hex())
                text = value.hex()
            parsed['fields'].append(dict(type=field_type, name=name, text=text))
            parts.append('位置 ' + text)
        else:
            hex_value = value.hex()
            parsed['fields'].append(dict(type=field_type, name=name, text=hex_value))
            parts.append('%s %s' % (name, hex_value))
    parsed['summary'] = 'BSS ' + ' · '.join(parts) if parts else 'BSS 信令'
    return parsed


def _hdlc_frames_from_decisions(tone_bits, min_bytes=4):
    if np is None or len(tone_bits) < 2:
        return []
    # AX.25 NRZI: no transition means 1, a transition means 0.
    tones = np.asarray(tone_bits, dtype=np.uint8)
    nrzi = np.equal(tones[1:], tones[:-1]).astype(np.uint8)
    if nrzi.size < 8:
        return []
    # Vectorised sliding 8-bit window scan for flag bytes (0x7e) so the
    # phase/clock grid sweeps below stay cheap even on 12 s bursts.
    span = nrzi.size - 7
    window = nrzi[:span].copy()
    for offset in range(1, 8):
        window = (window << 1) | nrzi[offset:offset + span]
    starts = np.flatnonzero(window == 0x7e)
    flags = []
    last = -8
    for position in starts.tolist():
        if position - last >= 8:
            flags.append(position)
            last = position
    bits = nrzi
    frames = []
    for previous, current in zip(flags, flags[1:]):
        if current <= previous + 8:
            continue
        candidate = _clean_hdlc_bits(bits[previous + 8:current], min_bytes)
        if not candidate:
            continue
        good, payload = _valid_hdlc(candidate, min_bytes)
        if good and payload:
            frames.append(payload)
    return frames


def _boxcar_mag(x, time_index, frequency, width, rate):
    """Magnitude of a complex tone correlator over a sliding `width` window."""
    n = len(x)
    mixed = x * np.exp(-2j * np.pi * frequency * time_index / rate)
    left = width // 2
    right = width - left - 1
    padded = np.concatenate((np.zeros(left, dtype=complex), mixed, np.zeros(right, dtype=complex)))
    cumulative = np.concatenate(([0j], np.cumsum(padded)))
    return np.abs(cumulative[width:width + n] - cumulative[:n])


def _boxcar_mean_square(values, width):
    n = len(values)
    if n < width:
        return np.full(n, float(np.mean(values * values)) if n else 0.0)
    left = width // 2
    padded = np.concatenate((np.zeros(left), values * values, np.zeros(width - left)))
    cumulative = np.concatenate(([0.0], np.cumsum(padded)))
    return np.maximum(cumulative[width:width + n] - cumulative[:n], 0.0) / width


def _afsk_frames(samples, rate=RATE):
    """Demodulate Bell-202 AFSK/HDLC frames (APRS or BSS payloads).

    Robustness notes (all verified against synthetic bursts in
    test_signal_monitor): 250-3400 Hz band limiting removes hum/out-of-band
    noise; each tone correlator is normalised by its own slow envelope so the
    radio's de-emphasis tilt (1200 Hz is ~13 dB hotter than 2200 Hz) cannot
    bias the slicing; symbol phase is swept at quarter-sample resolution; and
    a clock-offset sweep (+-0.4 %) covers baud mismatch between transmitter
    and receiver clocks.
    """
    if np is None or samples is None or len(samples) < int(rate * .08):
        return []
    x = np.asarray(samples, dtype=np.float64)
    if x.size > int(rate * MAX_BURST_SECONDS):
        x = x[:int(rate * MAX_BURST_SECONDS)]
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak < .005:
        return []
    n = len(x)
    if n < 64:
        return []
    # Coherent phase-trellis receiver first: it is the one that decodes real
    # on-air APRS traffic, where the 2200 Hz tone sits ~6-12 dB below 1200 Hz.
    frames = _afsk_coherent_frames(x, rate)
    if frames:
        return frames
    spectrum = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1.0 / rate)
    spectrum[(freqs < 250.0) | (freqs > min(3400.0, rate * .45))] = 0.0
    x = np.fft.irfft(spectrum, n)

    spb = float(rate) / APRS_BAUD
    width = max(8, int(round(spb * .8)))
    time_index = np.arange(n, dtype=np.float64)
    mark = _boxcar_mag(x, time_index, APRS_MARK_HZ, width, rate)
    space = _boxcar_mag(x, time_index, APRS_SPACE_HZ, width, rate)
    # Per-tone slow AGC: RMS envelope over ~24 symbol periods.
    hold = max(8, int(round(spb * 24)))
    mark_rms = np.sqrt(_boxcar_mean_square(mark, hold))
    space_rms = np.sqrt(_boxcar_mean_square(space, hold))
    floor = float(np.median(mark_rms + space_rms)) * .05 + 1e-9
    soft = mark / (mark_rms + floor) - space / (space_rms + floor)

    frames = []
    seen = set()

    def sweep(step, phases):
        if step <= 0:
            return
        count = int((n - width) / step)
        if count < 32:
            return
        positions = np.arange(count)
        for index in range(phases):
            phase = index * step / phases
            sample_at = np.floor(positions * step + phase + width // 2).astype(int)
            sample_at = sample_at[sample_at < len(soft)]
            if sample_at.size < 32:
                continue
            for frame in _hdlc_frames_from_decisions(soft[sample_at] > 0):
                key = bytes(frame)
                if key not in seen:
                    seen.add(key)
                    frames.append(frame)

    # Nominal 1200 baud: quarter-sample phase sweep over one symbol.
    sweep(spb, max(16, int(round(spb * 4))))
    if not frames:
        # Clock mismatch between TX and RX: retry with a scaled symbol step.
        for error in (.0005, -.0005, .001, -.001, .002, -.002, .003, -.003, .004, -.004):
            sweep(spb * (1.0 + error), 12)
            if frames:
                break
    if not frames:
        frames = _afsk_fm_frames(x, rate)
    return frames


def _afsk_fm_frames(samples, rate=RATE):
    """Fallback demodulator: FM discriminator (instantaneous frequency) slicer.

    The amplitude-correlator path above needs both tones to survive the audio
    chain.  Many handhelds and the N1 SBC audio path apply heavy de-emphasis /
    low-pass tilt (1200 Hz can be ~12 dB hotter than 2200 Hz), which breaks an
    amplitude slicer even with no additive noise.  Instantaneous frequency is
    independent of that tilt, so this second pass averages the analytic-signal
    frequency over a symbol, sweeps phase/clock/threshold and reuses the same
    HDLC flag scanner.  It only runs when the primary demodulator found nothing.
    """
    if np is None or samples is None:
        return []
    x = np.asarray(samples, dtype=np.float64)
    n = len(x)
    if n < 64:
        return []
    spectrum = np.fft.fft(x)
    half = np.zeros(n)
    half[0] = 1.0
    if n % 2 == 0:
        half[n // 2] = 1.0
        half[1:n // 2] = 2.0
    else:
        half[1:(n + 1) // 2] = 2.0
    analytic = np.fft.ifft(spectrum * half)
    phase = np.unwrap(np.angle(analytic))
    frequency = np.empty(n)
    frequency[0] = 0.0
    frequency[1:] = np.diff(phase) * rate / (2.0 * np.pi)
    cumulative = np.concatenate(([0.0], np.cumsum(frequency)))
    spb = float(rate) / APRS_BAUD
    width = max(8, int(round(spb * .9)))
    left = width // 2
    frames = []
    seen = set()

    def sweep(step, phases):
        if step <= 0:
            return
        count = int((n - width - left) / step)
        if count < 32:
            return
        positions = np.arange(count, dtype=np.float64)
        for index in range(phases):
            phase_offset = index * step / phases
            starts = np.floor(positions * step + phase_offset + left).astype(int)
            starts = starts[(starts >= 0) & (starts + width <= n)]
            if starts.size < 32:
                continue
            averaged = (cumulative[starts + width] - cumulative[starts]) / width
            for threshold in (1600.0, 1750.0, 1900.0):
                for frame in _hdlc_frames_from_decisions((averaged > threshold).astype(np.uint8), 4):
                    key = bytes(frame)
                    if key not in seen:
                        seen.add(key)
                        frames.append(frame)

    # Keep this pass bounded: a 12 s noise burst must stay well under a second.
    sweep(spb, 16)
    if not frames:
        for error in (.001, -.001, .002, -.002, .003, -.003):
            sweep(spb * (1.0 + error), 10)
            if frames:
                break
    return frames


def _afsk_analytic(samples, rate, lo=450.0, hi=3600.0, edge=100.0):
    """Band-limited analytic signal of the receive audio."""
    x = np.asarray(samples, dtype=np.float64)
    x = x - float(np.mean(x))
    n = len(x)
    spectrum = np.fft.fft(x)
    frequency = np.fft.fftfreq(n, 1.0 / rate)
    magnitude = np.abs(frequency)
    weight = (np.clip((magnitude - lo) / edge, 0.0, 1.0)
              * np.clip((hi - magnitude) / edge, 0.0, 1.0))
    weight = np.sin(weight * np.pi / 2.0) ** 2
    spectrum *= 2.0 * weight * (frequency > 0.0)
    return np.fft.ifft(spectrum)


def _afsk_tone_envelope(analytic, frequency, width, rate):
    """Centered boxcar magnitude of the analytic signal mixed down to a tone."""
    n = len(analytic)
    times = np.arange(n, dtype=np.float64) / rate
    mixed = analytic * np.exp(-2j * np.pi * frequency * times)
    left = width // 2
    right = width - left - 1
    padded = np.concatenate((np.zeros(left, dtype=complex), mixed,
                             np.zeros(right, dtype=complex)))
    cumulative = np.concatenate(([0j], np.cumsum(padded)))
    return np.abs(cumulative[width:width + n] - cumulative[:n]) / width


def _afsk_streams(analytic, rate, offset_hz=0.0):
    """Cumulative tone correlations for the 1200/2200 Hz pair."""
    n = len(analytic)
    times = np.arange(n, dtype=np.float64) / rate
    mark = np.concatenate(([0j], np.cumsum(
        analytic * np.exp(-2j * np.pi * (APRS_MARK_HZ + offset_hz) * times))))
    space = np.concatenate(([0j], np.cumsum(
        analytic * np.exp(-2j * np.pi * (APRS_SPACE_HZ + offset_hz) * times))))
    return mark, space


def _afsk_interpolate(cumulative, positions):
    index = np.floor(positions).astype(np.int64)
    fraction = positions - index
    index = np.clip(index, 0, len(cumulative) - 2)
    return cumulative[index] * (1.0 - fraction) + cumulative[index + 1] * fraction


def _afsk_pilot_phase(known):
    increment = np.where(known == 1, 0.0, 5.0 / 6.0) * (2.0 * np.pi)
    return np.cumsum(np.r_[0.0, increment[:-1]])


def _afsk_tone_samples(mark_cum, space_cum, rate, bounds, known):
    mark = np.diff(_afsk_interpolate(mark_cum, bounds))
    space = np.diff(_afsk_interpolate(space_cum, bounds))
    space = space * np.exp(2j * np.pi * (APRS_SPACE_HZ - APRS_MARK_HZ)
                           * (bounds[:-1] / rate))
    return np.where(known == 1, mark, space)


def _afsk_preamble_symbols(metric, spb, limit=5):
    """Locate repeated HDLC flag preambles in a normalized tone metric.

    Flags leave an 8-symbol periodic tone pattern: seven marks followed by one
    space (or the inverse when the transmitter idles on space).  The metric is
    sampled on 12 trial symbol grids and matched against a zero-mean pattern
    template, so a plain mark carrier scores zero and only the tone contrast
    counts.  The longest progressions of hits spaced 8 symbols apart are
    returned (best first) so a data pattern that happens to look similar can
    be rejected by the coherent pilot fit.
    """
    n = len(metric)
    if n < int(spb * 24):
        return []
    weights = np.array([1.0] * 7 + [-1.0])
    weights = (weights - np.mean(weights)) / 3.5
    candidates = []
    for phase in np.arange(12, dtype=np.float64) * (spb / 12.0):
        count = int((n - 1 - phase) / spb)
        if count < 24:
            continue
        positions = phase + np.arange(count, dtype=np.float64) * spb
        index = np.clip(np.floor(positions).astype(np.int64), 0, n - 1)
        values = metric[index]
        span = values.size - 7
        score = np.zeros(span)
        for step in range(8):
            score += weights[step] * values[step:step + span]
        for invert, hits in ((False, np.flatnonzero(score > 0.3)),
                             (True, np.flatnonzero(score < -0.3))):
            if hits.size < 8:
                continue
            hit_set = set(hits.tolist())
            for start in hits.tolist():
                if start - 8 in hit_set:
                    continue
                cursor = start
                present = 0
                misses = 0
                flags = 0
                while cursor < span:
                    if cursor in hit_set:
                        present += 1
                        misses = 0
                    else:
                        misses += 1
                        if misses > 1:
                            break
                    flags += 1
                    cursor += 8
                if present < 8 or present * 4 < flags * 3:
                    continue
                values_on = [abs(score[start + 8 * k]) for k in range(flags)
                             if start + 8 * k in hit_set]
                quality = float(np.mean(values_on))
                candidates.append(dict(invert=invert, phase=float(phase),
                                       start=int(start), flags=present,
                                       span=flags, quality=quality))
    candidates.sort(key=lambda item: -(item['flags'] * item['quality']))
    unique = []
    seen = set()
    for item in candidates:
        key = (item['invert'], round(item['phase'], 3), item['start'])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= limit:
            break
    return unique


def _afsk_pilot_fit(mark_cum, space_cum, rate, guess, spb, known):
    """Fit symbol timing, baud step, carrier phase and tone amplitudes.

    The transmitter is phase-continuous (CPFSK): a mark symbol keeps the phase
    state, a space symbol advances it by 5/6 of a turn.  With the known
    preamble tone sequence the complex correlations add coherently once the
    boundary grid, baud step and start phase are right, so a short grid search
    recovers all of them at once.
    """
    n = len(mark_cum) - 1
    count = len(known)
    phase = _afsk_pilot_phase(known)

    def evaluate(origin, step):
        bounds = origin + np.arange(count + 1, dtype=np.float64) * step
        if bounds[0] < 1.0 or bounds[-1] >= n - 2:
            return None
        samples = _afsk_tone_samples(mark_cum, space_cum, rate, bounds, known)
        phasor = np.sum(samples * np.exp(-1j * phase))
        return abs(phasor), samples, phasor

    best = None
    for timing in np.linspace(-1.05, 1.05, 16) * spb:
        for error in (-0.003, -0.002, -0.001, 0.0, 0.001, 0.002, 0.003):
            origin = guess + timing
            step = spb * (1.0 + error)
            result = evaluate(origin, step)
            if result is None:
                continue
            if best is None or result[0] > best[0]:
                best = (result[0], origin, step)
    if best is None:
        return None
    _, base_origin, base_step = best
    for timing in np.linspace(-0.2, 0.2, 9) * spb:
        for error in (-0.0003, 0.0, 0.0003):
            origin = base_origin + timing
            step = base_step * (1.0 + error)
            result = evaluate(origin, step)
            if result is None:
                continue
            if result[0] > best[0]:
                best = (result[0], origin, step)
    score, origin, step = best
    checked = evaluate(origin, step)
    samples, phasor = checked[1], checked[2]
    theta = float(np.angle(phasor))
    residual = samples * np.exp(-1j * (phase + theta))
    mark_amp = float(np.mean(residual[known == 1].real))
    space_amp = float(np.mean(residual[known == 0].real))
    if mark_amp <= 0.0 or space_amp <= 0.0:
        return None
    coherence = float(score / (np.sum(np.abs(samples)) + 1e-9))
    offset = 0.0
    times = (origin + np.arange(count, dtype=np.float64) * step) / rate
    mark_times = times[known == 1]
    if mark_times.size >= 8:
        unwrapped = np.unwrap(np.angle(residual[known == 1]))
        slope = float(np.polyfit(mark_times - mark_times[0], unwrapped, 1)[0])
        offset = slope / (2.0 * np.pi)
    return dict(A=float(origin), step=float(step), theta=theta,
                a_mark=mark_amp, a_space=space_amp, score=float(score),
                coherence=coherence, offset=offset)


def _afsk_viterbi_tones(mark_cum, space_cum, rate, origin, step, theta,
                        a_mark, a_space, limit, deltas=(0.0,)):
    """Coherent 6-state phase trellis over several symbol-clock hypotheses.

    Each symbol boundary may carry any of six carrier phases (the 1200 Hz
    reference advances 5/6 turn per space symbol).  The trellis keeps the
    phase state consistent across symbols, which recovers weak signals far
    better than per-symbol envelope comparison.  The forward pass runs all
    baud-rate hypotheses (`step * (1 + delta)`) in parallel as one vectorised
    DP, because a short flag preamble cannot determine the clock to the
    precision a long frame needs; the full-frame path score then picks the
    right clock.  Returns [(score, delta, tones), ...] best first.
    """
    n = len(mark_cum) - 1
    deltas = np.asarray(deltas, dtype=np.float64)
    hypotheses = len(deltas)
    slowest = float(np.max(step * (1.0 + deltas)))
    count = int(min((n - 2 - origin) / slowest, limit))
    if count < 2:
        return []
    grid = origin + (np.arange(count + 1, dtype=np.float64)[None, :]
                     * (step * (1.0 + deltas))[:, None])
    mark = np.diff(_afsk_interpolate(mark_cum, grid), axis=1)
    space = np.diff(_afsk_interpolate(space_cum, grid), axis=1)
    space = space * np.exp(2j * np.pi * (APRS_SPACE_HZ - APRS_MARK_HZ)
                           * (grid[:, :-1] / rate))
    states = theta + np.arange(6) * (2.0 * np.pi / 6.0)
    weight = np.exp(-1j * states)
    scale = 1.0 / max(abs(a_mark), 1e-9)
    # Rewards are indexed by the phase state *before* the symbol; the
    # transition lookup `[source]` maps a space symbol's prior state to the
    # state it advances into (prior + 5/6 turn).
    reward_mark = np.real(mark[:, :, None]
                          * (weight[None, None, :] * (a_mark * scale))).astype(np.float32)
    reward_space = np.real(space[:, :, None]
                           * (weight[None, None, :] * (a_space * scale))).astype(np.float32)
    del mark, space
    source = (np.arange(6) - 5) % 6
    states_index = np.arange(6)
    back_bit = np.zeros((hypotheses, count, 6), dtype=np.uint8)
    back_state = np.zeros((hypotheses, count, 6), dtype=np.uint8)
    totals = np.full((hypotheses, 6), -1e18)
    totals[:, 0] = 0.0
    for index in range(count):
        stay = totals + reward_mark[:, index, :]
        move = (totals + reward_space[:, index, :])[:, source]
        choose = move > stay
        totals = np.where(choose, move, stay)
        back_bit[:, index, :] = choose
        back_state[:, index, :] = np.where(choose, source, states_index)
    scores = np.max(totals, axis=1)
    order = np.argsort(-scores)[:2]
    results = []
    for choice in order.tolist():
        state = int(np.argmax(totals[choice]))
        tones = np.empty(count, dtype=np.uint8)
        for index in range(count - 1, -1, -1):
            tones[index] = 1 - int(back_bit[choice, index, state])
            state = int(back_state[choice, index, state])
        results.append((float(scores[choice]), float(deltas[choice]), tones))
    return results


def _afsk_coherent_frames(samples, rate=RATE):
    """Coherent CPFSK receiver for Bell-202 AFSK/AX.25 bursts.

    The receive chain is: analytic band-pass, normalized tone envelopes for a
    polarity-independent preamble search, a coarse carrier offset scan, a
    coherent pilot fit on the flag preamble (timing, phase, amplitudes), a
    multi-hypothesis Viterbi pass over the 6-state phase trellis for the baud
    clock, then the regular HDLC flag/CRC scan.  The coherent phase tracking
    is what makes real on-air recordings decode, where plain envelope slicing
    loses the weaker 2200 Hz tone in the radio's de-emphasis tilt and band
    noise.
    """
    if np is None or samples is None or len(samples) < int(rate * 0.15):
        return []
    x = np.asarray(samples, dtype=np.float64)
    if x.size > int(rate * MAX_BURST_SECONDS):
        x = x[:int(rate * MAX_BURST_SECONDS)]
    x = x - float(np.mean(x))
    if float(np.max(np.abs(x))) < 0.005:
        return []
    spb = float(rate) / APRS_BAUD
    analytic = _afsk_analytic(x, rate)
    n = analytic.size
    width = max(8, int(round(spb * 0.85)))
    mark_env = _afsk_tone_envelope(analytic, APRS_MARK_HZ, width, rate)
    space_env = _afsk_tone_envelope(analytic, APRS_SPACE_HZ, width, rate)
    metric = (mark_env - space_env) / (mark_env + space_env + 1e-9)
    preambles = _afsk_preamble_symbols(metric, spb)
    if not preambles:
        return []

    # Trim the Viterbi pass shortly after the burst's active tail.
    window = max(64, int(rate * 0.03))
    energy = _boxcar_mean_square(x, window)
    end_sample = n
    if energy.size:
        peak_energy = float(np.max(energy))
        if peak_energy > 0.0:
            active = np.flatnonzero(energy > peak_energy * 0.04)
            if active.size:
                end_sample = min(n, int(active[-1] + rate * 0.3))

    best = None
    for preamble in preambles:
        flags = max(4, min(32, preamble['flags'] - 2))
        if flags < 4:
            continue
        start_symbol = preamble['start'] + 8
        pattern = [1] * 7 + [0]
        if preamble['invert']:
            pattern = [0] * 7 + [1]
        known = np.tile(np.array(pattern, dtype=np.uint8), flags)
        guess = preamble['phase'] + start_symbol * spb - 0.5 * spb
        # Work on a slice around the preamble while estimating the carrier offset.
        segment_start = max(0, int(guess - 3.0 * spb))
        segment_end = min(n, int(guess + (len(known) + 5.0) * spb))
        segment = analytic[segment_start:segment_end]
        local_guess = guess - segment_start
        if len(segment) < int(rate * 0.08) or local_guess < 2.0 * spb:
            continue
        local_bounds = local_guess + np.arange(len(known) + 1, dtype=np.float64) * spb
        phase = _afsk_pilot_phase(known)

        def coherence(offset_hz):
            mark_cum, space_cum = _afsk_streams(segment, rate, offset_hz)
            samples = _afsk_tone_samples(mark_cum, space_cum, rate, local_bounds, known)
            return float(abs(np.sum(samples * np.exp(-1j * phase))))

        best_offset = 0.0
        best_score = -1.0
        for offset in np.arange(-200.0, 200.01, 20.0):
            value = coherence(offset)
            if value > best_score:
                best_score, best_offset = value, float(offset)
        for reach, step_hz in ((20.0, 4.0), (4.0, 1.0)):
            base = best_offset
            for offset in np.arange(base - reach, base + reach + 1e-9, step_hz):
                value = coherence(offset)
                if value > best_score:
                    best_score, best_offset = value, float(offset)
        mark_cum, space_cum = _afsk_streams(segment, rate, best_offset)
        fit = _afsk_pilot_fit(mark_cum, space_cum, rate, local_guess, spb, known)
        if fit is None or fit['coherence'] < 0.55:
            continue
        if 1.0 < abs(fit['offset']) < 60.0:
            candidate = best_offset + fit['offset']
            mark_cum, space_cum = _afsk_streams(segment, rate, candidate)
            refined = _afsk_pilot_fit(mark_cum, space_cum, rate, fit['A'],
                                      fit['step'], known)
            if refined is not None and refined['coherence'] >= fit['coherence']:
                fit = refined
                best_offset = candidate
        if best is None or fit['coherence'] > best[0]:
            best = (fit['coherence'], fit, segment_start, best_offset)
        if fit['coherence'] > 0.85:
            break
    if best is None:
        return []
    _, fit, segment_start, best_offset = best
    origin = segment_start + fit['A']
    limit = max(0.0, min((end_sample - origin) / fit['step'],
                         (n - 2 - origin) / fit['step']))
    if limit < 32:
        return []
    mark_cum, space_cum = _afsk_streams(analytic, rate, best_offset)
    deltas = np.arange(-0.005, 0.00501, 0.00025)
    results = _afsk_viterbi_tones(mark_cum, space_cum, rate, origin, fit['step'],
                                  fit['theta'], fit['a_mark'], fit['a_space'],
                                  limit, deltas)
    for _, _, tones in results:
        if tones.size < 32:
            continue
        frames = _hdlc_frames_from_decisions(tones, 4)
        if frames:
            return frames
    return []


def decode_afsk_signals(samples, rate=RATE):
    """Return (aprs_packets, bss_packets) decoded from one AFSK burst."""
    aprs_frames = []
    bss_frames = []
    seen = set()
    for frame in _afsk_frames(samples, rate):
        if frame in seen:
            continue
        seen.add(frame)
        if frame[:1] == b'\x01':
            parsed = parse_bss_payload(frame)
            if parsed:
                bss_frames.append(parsed)
                continue
        parsed = parse_aprs_packet(frame)
        if parsed:
            parsed['kriss'] = False
            aprs_frames.append(parsed)
    return aprs_frames, bss_frames


def decode_aprs_audio(samples, rate=RATE):
    """Decode 1200-baud Bell-202 APRS/AX.25 packets from a PCM burst."""
    return decode_afsk_signals(samples, rate)[0]


def decode_bss_audio(samples, rate=RATE):
    """Decode 1200-baud Bell-202 BSS signaling packets from a PCM burst."""
    return decode_afsk_signals(samples, rate)[1]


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
    aprs_packets, bss_packets = decode_afsk_signals(samples, rate)
    for packet in aprs_packets:
        events.append(dict(kind='aprs', title=packet.get('kind') or 'APRS',
                           summary=packet.get('summary') or '收到 APRS 报文',
                           detail=packet.get('info') or '',
                           raw=packet.get('raw') or '',
                           source=source, confidence=1.0,
                           data=packet))
    for packet in bss_packets:
        events.append(dict(kind='bss', title=packet.get('title') or 'BSS',
                           summary=packet.get('summary') or '收到 BSS 信令',
                           detail=packet.get('message') or '',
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


TAIL_ANALYSIS_SECONDS = 3.0
TAIL_SIGNAL_KINDS = ('bss', 'aprs', 'dtmf')


def analyze_tail_pcm(pcm, seconds=TAIL_ANALYSIS_SECONDS, rate=RATE):
    """Decode signaling found in the tail (last N seconds) of a recording."""
    samples = _pcm_samples(pcm)
    if samples is None:
        return dict(detected=False, events=[], summary='没有可分析的音频',
                    analyzed_seconds=0.0, tail_seconds=float(seconds))
    cap = max(1, int(rate * seconds))
    tail = samples[-cap:] if len(samples) > cap else samples
    clipped = np.clip(tail, -1.0, 1.0)
    tail_bytes = np.rint(clipped * 32767).astype('<i2').tobytes()
    events = []
    for event in analyze_pcm(tail_bytes, rate=rate):
        kind = event.get('kind')
        if kind not in TAIL_SIGNAL_KINDS:
            continue
        if kind == 'dtmf':
            # A single stray key tone is common in noisy/garbled tails; only a
            # real multi-digit sequence counts as deliberate tail signaling.
            digits = (event.get('data') or {}).get('digits') or ''
            if len(digits) < 3:
                continue
        events.append(dict(kind=event['kind'], title=event.get('title') or '',
                           summary=event.get('summary') or '',
                           detail=event.get('detail') or '',
                           raw=event.get('raw') or ''))
    parts = []
    for event in events:
        text = event.get('summary') or event.get('title') or ''
        if text and text not in parts:
            parts.append(text)
    return dict(detected=bool(events), events=events,
                summary='；'.join(parts) if parts else '未检测到尾音信令',
                analyzed_seconds=round(len(tail) / float(rate), 2),
                tail_seconds=float(seconds))


class SignalMonitor:
    """Bounded, non-blocking background analyzer for received audio bursts."""

    def __init__(self, rate=RATE, enabled=True, frequency=144.640, analyzer=None, on_event=None):
        self.rate = rate
        self._enabled = bool(enabled)
        self._frequency = float(frequency)
        # Optional out-of-process analyzer(pcm, source, rate) -> events; keeps
        # numpy off this process's GIL so live audio cannot stutter.
        self._analyzer = analyzer
        # Optional non-blocking event hook (e.g. IGATE upload). Called from the
        # analysis thread; must not block or touch asyncio objects directly.
        self.on_event = on_event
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
                if self._analyzer is not None:
                    events = self._analyzer(pcm, source, self.rate)
                else:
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
                    if self.on_event is not None:
                        for event in events:
                            if event.get('kind') != 'aprs':
                                continue
                            try:
                                self.on_event(event)
                            except Exception:
                                pass   # IGATE/observer must never break analysis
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

    def add_event(self, event):
        """Inject an externally decoded event (e.g. the radio's built-in TNC)."""
        if not isinstance(event, dict):
            return None
        with self._lock:
            now = time.time()
            self._sequence += 1
            self._total_events += 1
            event = dict(event)
            event['time'] = time.strftime('%H:%M:%S', time.localtime(now))
            event['at'] = now
            event['source_label'] = event.get('source_label') or _source_label(event.get('source'))
            event['id'] = '%d-%d' % (int(now * 1000), self._sequence)
            self._events.appendleft(event)
            self._revision += 1
        if self.on_event is not None and event.get('kind') == 'aprs':
            try:
                self.on_event(event)
            except Exception:
                pass   # IGATE/observer must never break radio notifications
        return event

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
