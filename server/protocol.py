"""N7500 RFCOMM GAIA framing; bit fields use the vendored benlink protocol."""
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


def settings_dict(raw):
    if len(raw) < 10:
        raise ValueError('该固件的设置块过短，需实机适配')
    return dict(channel_a=(raw[0] >> 4) | (raw[9] & 0xf0),
                channel_b=(raw[0] & 15) | ((raw[9] & 15) << 4),
                selected_vfo=(raw[1] >> 4) & 3, scan=bool(raw[1] & 0x80))


def patch_active_channel(original, channel_id):
    """Select A and stop scanning, preserving B and the other opaque settings."""
    settings=settings_dict(original)
    result=bytearray(original)
    result[0]=(result[0] & 15) | ((channel_id & 15) << 4)
    result[9]=(result[9] & 15) | (channel_id & 0xf0)
    result[1] &= 0x7f
    if settings['selected_vfo']:
        result[1]=(result[1] & 0xcf) | 0x10
    return bytes(result)


def status_dict(data):
    if len(data) not in (2, 4):
        raise ValueError(f'Unknown status length: {len(data)}')
    s = (p.StatusExt if len(data) == 4 else p.Status).from_bytes(data)
    upper = getattr(s, 'curr_channel_id_upper', 0)
    return dict(is_in_tx=s.is_in_tx, is_in_rx=s.is_in_rx, squelch_open=s.is_sq,
                selected_vfo=int(s.double_channel),
                channel=s.curr_ch_id_lower | (upper << 4),
                rssi_raw=round(s.rssi * 15 / 100) if hasattr(s, 'rssi') else None,
                region=getattr(s, 'curr_region', None))
