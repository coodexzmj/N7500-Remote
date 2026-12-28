"""VR-N7500 built-in TNC (AX.25 / APRS) over GAIA, ported from HtStation.

Reference: Ylianst/HtStation (Apache-2.0), src/radio/Radio.js, src/AX25Packet.js,
src/AX25Address.js. The radio's internal TNC already demodulates 1200-baud AFSK
and validates CRC, so we exchange ready-made AX.25 frames instead of decoding
noisy audio ourselves:

  * REGISTER_NOTIFICATION(6) with event type 2 (DATA_RXD) enables reception.
  * EVENT_NOTIFICATION(9) with body[0] == 2 delivers encoded TNC fragments.
  * HT_SEND_DATA(31) transmits fragments (<= 50 bytes payload each).

Fragment byte layout (body of EVENT_NOTIFICATION after the event-type byte):
  flags: bit7 = final fragment, bit6 = channel_id present, bits0..5 = fragment_id
  data:  fragment payload
  channel_id: 1 byte, only when bit6 is set
"""
from __future__ import annotations

import time

from signal_monitor import parse_aprs_packet

MAX_FRAGMENT = 50
EVENT_DATA_RXD = 2
GAIA_REGISTER_NOTIFICATION = 6
GAIA_HT_SEND_DATA = 31


def encode_fragment(data: bytes, fragment_id: int = 0, final: bool = True,
                    channel_id: int | None = None) -> bytes:
    """Build one HT_SEND_DATA payload (HtStation Radio.sendTncFrame)."""
    if not data or len(data) > MAX_FRAGMENT:
        raise ValueError(f'TNC fragment must be 1..{MAX_FRAGMENT} bytes')
    flags = (fragment_id & 0x3F) | (0x80 if final else 0)
    if channel_id is None:
        return bytes([flags]) + data
    return bytes([flags | 0x40]) + data + bytes([channel_id & 0xFF])


def decode_fragment(body: bytes) -> dict | None:
    """Decode an EVENT_NOTIFICATION body (body[0] == 2) into one fragment."""
    if len(body) < 3 or body[0] != EVENT_DATA_RXD:
        return None
    flags = body[1]
    with_channel = bool(flags & 0x40)
    end = len(body) - 1 if with_channel else len(body)
    if end < 2:
        return None
    return dict(
        final=bool(flags & 0x80),
        fragment_id=flags & 0x3F,
        data=body[2:end],
        channel_id=body[-1] if with_channel else None,
    )


class TncReassembler:
    """Reassemble sequential DATA_RXD fragments into complete AX.25 frames."""

    def __init__(self):
        self._parts: list[bytes] = []
        self._expected = 0
        self._channel_id = None
        self._started = 0.0

    def reset(self):
        self._parts = []
        self._expected = 0
        self._channel_id = None
        self._started = 0.0

    def feed(self, fragment: dict | None) -> dict | None:
        if not fragment:
            return None
        fid = fragment['fragment_id']
        if fid == 0:
            self._parts = [fragment['data']]
            self._expected = 1
            self._channel_id = fragment.get('channel_id')
            self._started = time.time()
        elif self._parts and fid == self._expected and time.time() - self._started < 10:
            self._parts.append(fragment['data'])
            self._expected += 1
            if fragment.get('channel_id') is not None:
                self._channel_id = fragment['channel_id']
        else:
            self.reset()
            if fid != 0:
                return None
            self._parts = [fragment['data']]
            self._expected = 1
            self._channel_id = fragment.get('channel_id')
            self._started = time.time()

        if not fragment['final']:
            return None
        frame = dict(data=b''.join(self._parts),
                     channel_id=self._channel_id,
                     fragments=len(self._parts))
        self.reset()
        return frame


def _encode_address(callsign: str, ssid: int = 0, last: bool = False,
                    cr: bool = False) -> bytes:
    """Encode one AX.25 address (6 call bytes shifted left + SSID/flags byte)."""
    call = callsign.strip().upper()
    if not call or len(call) > 6 or not (0 <= ssid <= 15):
        raise ValueError(f'invalid AX.25 address: {callsign}-{ssid}')
    out = bytearray((ord(c) << 1) for c in call.ljust(6))
    ssid_byte = (ssid << 1) | 0x60  # CRBit2/CRBit3 reserved = 1
    if cr:
        ssid_byte |= 0x80
    if last:
        ssid_byte |= 0x01
    out.append(ssid_byte)
    return bytes(out)


def _split_address(text: str) -> tuple[str, int]:
    if '-' in text:
        call, ssid = text.rsplit('-', 1)
        return call.strip().upper(), int(ssid)
    return text.strip().upper(), 0


def encode_ax25_ui(source: str, destination: str, info: str,
                   path: list[str] | tuple[str, ...] = ()) -> bytes:
    """Build an AX.25 Unnumbered Information frame for APRS transmission."""
    addrs = [(destination, False), (source, True)] + [(p, False) for p in path]
    out = bytearray()
    for index, (text, is_source) in enumerate(addrs):
        call, ssid = _split_address(text)
        out += _encode_address(call, ssid,
                               last=(index == len(addrs) - 1),
                               cr=is_source)
    out += b'\x03\xf0'  # UI control + APRS PID (no layer 3)
    out += info.encode('utf-8', errors='replace')
    return bytes(out)


def frame_to_aprs_event(frame: bytes, channel_id: int | None = None):
    """Turn a CRC-valid AX.25 frame from the radio TNC into our APRS event."""
    packet = parse_aprs_packet(frame)
    if packet is None:
        return None
    event = dict(kind='aprs', title=packet.get('kind') or 'APRS',
                 summary=packet.get('summary') or '收到 APRS 报文',
                 detail=packet.get('info') or '',
                 raw=packet.get('raw') or '',
                 source='tnc', source_label='电台内置 TNC', confidence=1.0,
                 via='电台内置 TNC', data=packet)
    if channel_id is not None:
        event['channel_id'] = channel_id
    return event


def split_tnc_frame(frame: bytes, channel_id: int | None = None) -> list[bytes]:
    """Split an AX.25 frame into HT_SEND_DATA fragments (HtStation MAX_MTU=50)."""
    if not frame:
        raise ValueError('empty TNC frame')
    chunks = [frame[i:i + MAX_FRAGMENT] for i in range(0, len(frame), MAX_FRAGMENT)]
    return [encode_fragment(chunk, i, i == len(chunks) - 1, channel_id)
            for i, chunk in enumerate(chunks)]
