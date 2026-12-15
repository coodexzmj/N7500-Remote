"""N7500 RFCOMM GAIA framing; bit fields use the vendored benlink protocol."""
import math
import sys
import struct
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / 'vendor'))
from benlink import protocol as p


def gaia(command: int, body: bytes = b'', reply: bool = False) -> bytes:
    if len(body) > 255:
        raise ValueError('GAIA payload too long')
    return b'\xff\x01\x00' + bytes([len(body)]) + b'\x00\x02' + (command | (0x8000 if reply else 0)).to_bytes(2, 'big') + body


class GaiaParser:
    def __init__(self):
        self.buffer = b''

    def feed(self, data):
        self.buffer += data
        while len(self.buffer) >= 4:
            pos = self.buffer.find(b'\xff\x01')
            if pos < 0:
                self.buffer = self.buffer[-1:]
                return
            self.buffer = self.buffer[pos:]
            if len(self.buffer) < 4:
                return
            flags, length = self.buffer[2:4]
            if flags not in (0, 1):
                self.buffer = self.buffer[1:]
                continue
            total = 8 + length + bool(flags & 1)
            if len(self.buffer) < total:
                return
            packet, self.buffer = self.buffer[:total], self.buffer[total:]
            if flags & 1:
                checksum = 0
                for b in packet:
                    checksum ^= b
                if checksum:
                    continue
            if packet[4:6] != b'\x00\x02':
                continue
            cmd = int.from_bytes(packet[6:8], 'big')
            yield cmd & 0x7fff, bool(cmd & 0x8000), packet[8:8+length]


UNSET = object()


class AudioParser:
    def __init__(self):
        self.buffer = b''

    def feed(self, data):
        self.buffer += data
        if len(self.buffer) > 65536:
            self.buffer = b''
            raise ValueError('Audio frame too long')
        while True:
            start = self.buffer.find(b'\x7e')
            if start < 0:
                self.buffer = b''
                return
            self.buffer = self.buffer[start:]
            end = self.buffer.find(b'\x7e', 1)
            if end < 0:
                return
            frame, self.buffer = self.buffer[1:end], self.buffer[end+1:]
            if not frame:
                continue
            try:
                yield p.unescape_bytes(frame)
            except IndexError:
                continue


def audio_data(sbc):
    return p.audio_message_to_bytes(p.AudioData(sbc))


END = p.audio_message_to_bytes(p.AudioEnd())


def decode_channel(raw):
    """Decode legacy Chinese names without changing the bytes held by the radio."""
    if len(raw) not in (25, 27):
        raise ValueError(f'Unsupported channel block length: {len(raw)}')
    # The fixed 10-byte name starts at offset 15. Parsing it as UTF-8 in
    # upstream benlink rejects names stored by Chinese HT firmware as GBK.
    sanitized = raw[:15] + bytes(10) + raw[25:]
    channel = (p.RfChDMR if len(raw) == 27 else p.RfCh).from_bytes(sanitized)
    name = raw[15:25].rstrip(b'\0')
    for encoding in ('utf-8', 'gb18030'):
        try:
            channel.name_str = name.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        channel.name_str = name.decode('utf-8', errors='replace')
    return channel


def patch_channel_frequencies(original, rx, tx):
    """Patch the 30-bit Hz fields; preserve modulation and all other bytes."""
    if len(original) not in (25, 27):
        raise ValueError('Unsupported channel block length')
    result = bytearray(original)
    for offset, value in ((1, tx), (5, rx)):
        hz = round(value * 1_000_000)
        if not 0 <= hz < 1 << 30:
            raise ValueError('Frequency does not fit the radio protocol')
        word = struct.unpack_from('>I', original, offset)[0]
        struct.pack_into('>I', result, offset, (word & 0xc0000000) | hz)
    return bytes(result)


def sub_audio_json(value):
    """Return the channel sub-audio in a stable JSON-safe representation."""
    if value is None:
        return None
    if isinstance(value, p.DCS):
        return f'DCS{value.n:03d}'
    tone = float(value)
    if not math.isfinite(tone):
        raise ValueError('亚音频率无效')
    return round(tone, 1)


def encode_sub_audio(value):
    """Normalize webpage / JSON sub-audio values for the radio protocol."""
    if value is UNSET:
        return UNSET
    if value is None:
        return None
    if isinstance(value, p.DCS):
        if not 0 < value.n < 6700:
            raise ValueError('DCS 编码无效')
        return value
    if isinstance(value, bool):
        raise ValueError('亚音格式无效')
    if isinstance(value, (int, float)):
        tone = float(value)
    elif isinstance(value, str):
        text = value.strip().upper().replace(' ', '')
        if not text:
            return None
        if text.startswith('DCS'):
            code = text[3:]
        elif text.startswith('D'):
            code = text[1:]
        else:
            code = ''
        if code:
            if not code.isdigit():
                raise ValueError('DCS 编码须为数字，例如 DCS023')
            number = int(code)
            if not 0 < number < 6700:
                raise ValueError('DCS 编码须在 001–6699 之间')
            return p.DCS(number)
        if text.startswith('CTCSS'):
            text = text[5:]
        elif text.startswith('T'):
            text = text[1:]
        try:
            tone = float(text)
        except ValueError as exc:
            raise ValueError('亚音格式无效，请输入 88.5、CTCSS88.5 或 DCS023') from exc
    else:
        raise ValueError('亚音格式无效')
    if not math.isfinite(tone) or not 67 <= tone <= 254.1:
        raise ValueError('CTCSS 亚音须在 67.0–254.1 Hz 之间')
    return round(tone, 1)


def empty_channel(channel_id, length=25):
    """Build the empty channel block used by the N7500 channel writer."""
    if type(channel_id) is not int or not 0 <= channel_id <= 255:
        raise ValueError('信道编号无效')
    if length not in (25, 27):
        raise ValueError('Unsupported channel block length')
    result = bytearray(length)
    result[0] = channel_id
    # Match the reference empty channel: high power and narrow bandwidth.
    result[13] = 0x40
    return bytes(result)

def channel_power(channel):
    return 'high' if channel.tx_at_max_power else 'medium' if channel.tx_at_med_power else 'low'


def patch_channel_power(original, level):
    if len(original) not in (25,27):
        raise ValueError('Unsupported channel block length')
    flags={'low':0,'medium':0x02,'high':0x40}
    if level not in flags:
        raise ValueError('功率档位无效')
    result=bytearray(original)
    result[13]=(result[13] & ~0x42) | flags[level]
    return bytes(result)


def patch_channel_sub_audios(original, rx=UNSET, tx=UNSET):
    """Patch one or both 16-bit sub-audio fields and preserve all other bytes."""
    if len(original) not in (25, 27):
        raise ValueError('Unsupported channel block length')
    result = bytearray(original)
    mapper = p.SubAudioMap()
    for offset, value in ((9, tx), (11, rx)):
        if value is UNSET:
            continue
        normalized = encode_sub_audio(value)
        struct.pack_into('>H', result, offset, mapper.back(normalized))
    return bytes(result)


def patch_channel_name(original, name):
    """Patch the fixed 10-byte channel name and preserve every other field."""
    if len(original) not in (25, 27):
        raise ValueError('Unsupported channel block length')
    if name is None:
        name = ''
    if not isinstance(name, str):
        raise ValueError('Channel name must be text')
    encoded = name.encode('gb18030')
    if len(encoded) > 10:
        raise ValueError('Channel name is longer than the 10-byte radio limit')
    result = bytearray(original)
    result[15:25] = encoded.ljust(10, b'\0')
    return bytes(result)


def patch_channel_settings(original, rx, tx, power=UNSET, rx_sub_audio=UNSET,
                           tx_sub_audio=UNSET, name=UNSET):
    """Apply a combined channel edit in memory without preserving stale intermediate copies."""
    result = bytearray(patch_channel_frequencies(original, rx, tx))
    if power is not UNSET:
        result[:] = patch_channel_power(bytes(result), power)
    result[:] = patch_channel_sub_audios(bytes(result), rx=rx_sub_audio, tx=tx_sub_audio)
    if name is not UNSET:
        result[:] = patch_channel_name(bytes(result), name)
    return bytes(result)


def _validate_settings(original):
    if len(original) < 10:
        raise ValueError('Unsupported settings block length')


def _stop_scan(result):
    result[1] &= 0x7f


def patch_dual_watch(original, enabled):
    """Turn firmware dual watch on or off while keeping A/B and the selected VFO."""
    _validate_settings(original)
    current = (original[1] >> 4) & 3
    # The HT protocol uses 1=A selected and 2=B selected. Enabling dual watch
    # must not silently move an operator from B back to A.
    value = current if enabled and current in (1, 2) else (1 if enabled else 0)
    result = bytearray(original)
    result[1] = (result[1] & 0xcf) | (value << 4)
    _stop_scan(result)
    return bytes(result)


def patch_selected_vfo(original, vfo):
    """Select the firmware VFO used for PTT without changing A/B channel slots."""
    _validate_settings(original)
    normalized = str(vfo).strip().upper()
    value = {'A': 1, 'B': 2}.get(normalized)
    if value is None:
        raise ValueError('VFO 必须是 A 或 B')
    result = bytearray(original)
    result[1] = (result[1] & 0xcf) | (value << 4)
    _stop_scan(result)
    return bytes(result)


def patch_channel_slot(original, side, channel_id):
    """Change only the A or B channel slot, preserving the selected VFO."""
    _validate_settings(original)
    normalized = str(side).strip().upper()
    if normalized not in ('A', 'B'):
        raise ValueError('信道槽位必须是 A 或 B')
    if type(channel_id) is not int or not 0 <= channel_id <= 255:
        raise ValueError('信道编号无效')
    result = bytearray(original)
    if normalized == 'A':
        result[0] = (result[0] & 15) | ((channel_id & 15) << 4)
        result[9] = (result[9] & 15) | (channel_id & 0xf0)
    else:
        result[0] = (result[0] & 0xf0) | (channel_id & 15)
        result[9] = (result[9] & 0xf0) | ((channel_id >> 4) & 15)
    _stop_scan(result)
    return bytes(result)


def settings_dict(raw):
    if len(raw) < 10:
        raise ValueError('该固件的设置块过短，需实机适配')
    double_channel = (raw[1] >> 4) & 3
    return dict(channel_a=(raw[0] >> 4) | (raw[9] & 0xf0),
                channel_b=(raw[0] & 15) | ((raw[9] & 15) << 4),
                selected_vfo=double_channel, dual_watch=double_channel != 0,
                squelch_level=raw[1] & 0x0f,
                scan=bool(raw[1] & 0x80),
                tail_elim=bool(raw[2] & 0x80))


def patch_active_channel(original, channel_id):
    """Set the A channel slot and stop scanning, preserving B and the VFO."""
    return patch_channel_slot(original, 'A', channel_id)


def patch_watch_channel(original, channel_id):
    """Compatibility alias: change the B slot without selecting A."""
    return patch_channel_slot(original, 'B', channel_id)


def patch_tail_elim(original, enabled):
    """Turn the firmware tail-elimination bit (settings byte 2, bit 7) on or off.

    Matches the HT app's 「尾音消除 / Tail elimination」 switch: when set, the
    radio trims the FM squelch tail/roger chirp on release.
    """
    _validate_settings(original)
    result = bytearray(original)
    if enabled:
        result[2] |= 0x80
    else:
        result[2] &= 0x7f
    _stop_scan(result)
    return bytes(result)


def patch_squelch_level(original, level):
    """Set the radio-wide squelch level (low nibble of settings byte 1).

    The firmware keeps one squelch level for the whole radio, not per VFO.
    """
    _validate_settings(original)
    value = max(0, min(15, int(level)))
    result = bytearray(original)
    result[1] = (result[1] & 0xf0) | value
    _stop_scan(result)
    return bytes(result)


def _bss_class(length):
    if length == p.BSSSettingsV2.length() // 8:
        return p.BSSSettingsV2
    if length == p.BSSSettings.length() // 8:
        return p.BSSSettings
    raise ValueError('未知的信令设置块长度：%s' % length)


def bss_settings_dict(raw):
    """Decode the radio's BSS/APRS signaling settings (50 or 52 bytes)."""
    raw = bytes(raw)
    s = _bss_class(len(raw)).from_bytes(raw)
    return dict(length=len(raw),
                max_fwd_times=int(s.max_fwd_times),
                time_to_live=int(s.time_to_live),
                ptt_release_send_location=bool(s.ptt_release_send_location),
                ptt_release_send_id_info=bool(s.ptt_release_send_id_info),
                ptt_release_send_bss_user_id=bool(s.ptt_release_send_bss_user_id),
                should_share_location=bool(s.should_share_location),
                send_pwr_voltage=bool(s.send_pwr_voltage),
                packet_format=int(s.packet_format),
                allow_position_check=bool(s.allow_position_check),
                smart_beacon_en=bool(s.smart_beacon_en),
                mic_e_en=bool(s.mic_e_en),
                send_id_by_aprs=bool(s.send_id_by_aprs),
                location_share_interval=int(s.location_share_interval),
                bss_user_id=(int(s.bss_user_id_upper) << 32) | int(s.bss_user_id_lower),
                ptt_release_id_info=s.ptt_release_id_info,
                beacon_message=s.beacon_message,
                aprs_symbol=s.aprs_symbol,
                aprs_callsign=s.aprs_callsign,
                aprs_ssid=int(s.aprs_ssid),
                smart_beacon_min_interval=int(getattr(s, 'smart_beacon_min_interval', 0)),
                smart_beacon_max_interval=int(getattr(s, 'smart_beacon_max_interval', 0)))


def patch_bss_settings(original, changes):
    """Change selected BSS/APRS signaling fields, preserving every other byte."""
    raw = bytes(original)
    cls = _bss_class(len(raw))
    s = cls.from_bytes(raw)
    for name in ('ptt_release_send_location', 'ptt_release_send_id_info',
                 'ptt_release_send_bss_user_id', 'should_share_location',
                 'send_pwr_voltage', 'allow_position_check', 'smart_beacon_en',
                 'mic_e_en', 'send_id_by_aprs'):
        if name in changes:
            setattr(s, name, bool(changes[name]))
    if 'packet_format' in changes:
        s.packet_format = p.PacketFormat(int(changes['packet_format']))
    for name, limit in (('max_fwd_times', 15), ('time_to_live', 15), ('aprs_ssid', 15)):
        if name in changes:
            setattr(s, name, max(0, min(limit, int(changes[name]))))
    if 'location_share_interval' in changes:
        s.location_share_interval = max(0, min(2550, int(changes['location_share_interval'])))
    if 'bss_user_id' in changes:
        uid = int(changes['bss_user_id']) & 0xFFFFFFFFFFFFFFFF
        s.bss_user_id_lower = uid & 0xFFFFFFFF
        s.bss_user_id_upper = uid >> 32
    for name, limit in (('smart_beacon_min_interval', 15), ('smart_beacon_max_interval', 31)):
        if name in changes and hasattr(s, name):
            setattr(s, name, max(0, min(limit, int(changes[name]))))
    for name, limit in (('ptt_release_id_info', 12), ('beacon_message', 18),
                        ('aprs_symbol', 2), ('aprs_callsign', 6)):
        if name in changes:
            text = '' if changes[name] is None else str(changes[name])
            if len(text.encode('utf-8')) > limit:
                raise ValueError(f'{name} 最多 {limit} 字节')
            setattr(s, name, text)
    payload = s.to_bytes()
    if len(payload) != len(raw):
        raise ValueError('信令设置重编码长度不一致')
    return payload


def status_dict(data):
    if len(data) not in (2, 4):
        raise ValueError(f'Unknown status length: {len(data)}')
    s = (p.StatusExt if len(data) == 4 else p.Status).from_bytes(data)
    upper = getattr(s, 'curr_channel_id_upper', 0)
    return dict(is_in_tx=s.is_in_tx, is_in_rx=s.is_in_rx, squelch_open=s.is_sq,
                selected_vfo=int(s.double_channel), dual_watch=bool(s.double_channel),
                channel=s.curr_ch_id_lower | (upper << 4),
                rssi_raw=round(s.rssi * 15 / 100) if hasattr(s, 'rssi') else None,
                region=getattr(s, 'curr_region', None))
