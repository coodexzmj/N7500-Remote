from fractions import Fraction
import array
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
import uuid
import wave
import av

LOG = logging.getLogger('n7500')

RATE = 32000
# The browser sends 20 ms of 16 kHz G.711 mu-law on the uplink (320 bytes) so a
# transmission costs 16 kB/s instead of the 64 kB/s of raw 32 kHz PCM.
UPLINK_BYTES = 320
UPLINK_RATE = 16000


def _mulaw_table():
    table = array.array('h', bytes(512))
    for index in range(256):
        u = (~index) & 0xFF
        t = (((u & 15) << 3) + 132) << ((u >> 4) & 7)
        table[index] = 132 - t if (u & 128) else t - 132
    return table


MULAW_TABLE = _mulaw_table()


def mulaw_uplink_to_pcm16(frame):
    """Decode a 16 kHz mu-law frame and upsample it to the 32 kHz SBC rate."""
    samples = array.array('h', bytes(len(frame) * 2))
    table = MULAW_TABLE
    for index, byte in enumerate(frame):
        samples[index] = table[byte]
    doubled = array.array('h', bytes(len(samples) * 4))
    total = len(samples)
    for index in range(total):
        value = samples[index]
        doubled[index * 2] = value
        doubled[index * 2 + 1] = (value + samples[index + 1]) >> 1 if index + 1 < total else value
    return doubled.tobytes()


def uplink_pcm(frame):
    """Normalise an uplink frame to 32 kHz s16 mono for the SBC encoder."""
    if len(frame) == UPLINK_BYTES:
        return mulaw_uplink_to_pcm16(frame)
    if len(frame) == UPLINK_BYTES * 2:  # intermediate: 20 ms of 16 kHz PCM
        samples = array.array('h')
        samples.frombytes(frame)
        doubled = array.array('h', bytes(len(samples) * 4))
        total = len(samples)
        for index in range(total):
            value = samples[index]
            doubled[index * 2] = value
            doubled[index * 2 + 1] = (value + samples[index + 1]) >> 1 if index + 1 < total else value
        return doubled.tobytes()
    return frame  # legacy 32 kHz PCM (1280 bytes) passes through


class SbcDecoder:
    def __init__(self):
        self.codec = av.CodecContext.create('sbc', 'r')
        self.resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)

    def decode(self, data):
        for packet in self.codec.parse(data):
            for frame in self.codec.decode(packet):
                for out in self.resampler.resample(frame):
                    yield bytes(out.planes[0])[:out.samples * 2]

    def finish(self):
        for packet in self.codec.parse(b''):
            for frame in self.codec.decode(packet):
                for out in self.resampler.resample(frame):
                    yield bytes(out.planes[0])[:out.samples * 2]
        for out in self.resampler.resample(None):
            yield bytes(out.planes[0])[:out.samples * 2]


class SbcEncoder:
    def __init__(self):
        self.codec = av.CodecContext.create('sbc', 'w')
        self.codec.sample_rate = RATE
        self.codec.layout = 'mono'
        self.codec.format = 's16'
        # FFmpeg 8 rounds the old benlink delay to 12 blocks. 7.5 ms selects 16.
        self.codec.options = {'global_quality': str(16 * 118), 'sbc_delay': '0.0075', 'msbc': 'false'}
        self.codec.open()
        if self.codec.frame_size != 128:
            raise RuntimeError('Unexpected SBC frame size')
        self.buffer = b''
        self.pts = 0

    def encode(self, pcm):
        self.buffer += pcm
        result = bytearray()
        while len(self.buffer) >= 256:
            chunk, self.buffer = self.buffer[:256], self.buffer[256:]
            frame = av.AudioFrame(format='s16', layout='mono', samples=128)
            frame.sample_rate = RATE
            frame.time_base = Fraction(1, RATE)
            frame.pts = self.pts
            self.pts += 128
            frame.planes[0].update(chunk)
            for packet in self.codec.encode(frame):
                result.extend(bytes(packet))
        return bytes(result)


class Recorder:
    """Separate RX/TX WAVs; close every five minutes or at end of traffic."""
    def __init__(self, directory, quota_bytes=100 * 1024**2, max_files=200):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.quota = quota_bytes
        self.max_files = max_files
        self.active = {}
        self._durations = {}
        self._list_cache = (0.0, None)
        self.prune()

    def write(self, direction, pcm, source=None):
        if not pcm:
            return
        source = self._source(source)
        item = self.active.get(direction)
        if item and (item[1] + len(pcm) > RATE * 2 * 300 or item[3] != source):
            self.close(direction)
            item = None
        if item is None:
            self.prune()
            name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + direction + '-' + uuid.uuid4().hex[:8] + '.wav'
            path = self.directory / name
            wav = wave.open(str(path), 'wb')
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            item = [wav, 0, path, source]
            self.active[direction] = item
            path.with_suffix(path.suffix + '.json').write_text(
                json.dumps(source, ensure_ascii=False), encoding='utf-8')
        item[0].writeframes(pcm)
        item[1] += len(pcm)

    @staticmethod
    def _source(source):
        if not isinstance(source, dict):
            return {'side': 'unknown', 'channel_id': None, 'channel_name': ''}
        return {
            'side': str(source.get('side') or 'unknown'),
            'channel_id': source.get('channel_id') if isinstance(source.get('channel_id'), int) else None,
            'channel_name': str(source.get('channel_name') or ''),
        }

    def close(self, direction=None):
        keys = list(self.active) if direction is None else [direction]
        for key in keys:
            item = self.active.pop(key, None)
            if item:
                item[0].close()
                self._list_cache = (0.0, None)

    def prune(self):
        """Keep the newest recordings only: at most max_files and quota bytes."""
        live = {v[2] for v in self.active.values()}
        entries = []
        for file in sorted(self.directory.glob('*.wav')):
            try:
                entries.append((file, file.stat().st_size))
            except OSError:
                continue
        total = sum(size for _, size in entries)
        remaining = len(entries)
        removed = 0
        index = 0
        while index < len(entries) and (remaining > self.max_files or total > self.quota):
            file, size = entries[index]
            index += 1
            if file in live:
                continue
            try:
                file.unlink()
            except OSError:
                continue
            file.with_suffix(file.suffix + '.json').unlink(missing_ok=True)
            self._durations.pop(file.name, None)
            self._list_cache = (0.0, None)
            remaining -= 1
            total -= size
            removed += 1
        if removed:
            LOG.info('Recordings pruned: removed %d, kept %d files / %.1f MB',
                     removed, remaining, total / 1024**2)
        return removed

    def files(self):
        now = time.monotonic()
        cached_at, cached = self._list_cache
        if cached is not None and now - cached_at < 1.0:
            return cached
        live = {v[2] for v in self.active.values()}
        result = []
        for p in sorted(self.directory.glob('*.wav'), reverse=True):
            if p in live:
                continue
            try:
                stat = p.stat()
            except OSError:
                continue
            known = self._durations.get(p.name)
            if known and known[0] == stat.st_mtime and known[1] == stat.st_size:
                duration, source = known[2], known[3]
            else:
                duration = 0.0
                try:
                    with wave.open(str(p), 'rb') as wav:
                        frames = wav.getnframes()
                        rate = wav.getframerate()
                        if rate > 0:
                            duration = frames / float(rate)
                except (wave.Error, OSError, EOFError):
                    duration = 0.0
                source = None
                metadata = p.with_suffix(p.suffix + '.json')
                if metadata.is_file():
                    try:
                        source = self._source(json.loads(metadata.read_text(encoding='utf-8')))
                    except (OSError, ValueError, TypeError):
                        source = None
                self._durations[p.name] = (stat.st_mtime, stat.st_size, duration, source)
            if duration < 1.0:
                continue
            result.append(dict(name=p.name, size=stat.st_size, source=source,
                               duration_seconds=round(duration, 3)))
        self._list_cache = (now, result)
        return result
