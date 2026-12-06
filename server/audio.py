from fractions import Fraction
import json
from datetime import datetime, timezone
from pathlib import Path
import uuid
import wave
import av

RATE = 32000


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
    def __init__(self, directory, quota_bytes=2 * 1024**3):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.quota = quota_bytes
        self.active = {}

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

    def prune(self):
        live = {v[2] for v in self.active.values()}
        files = sorted(self.directory.glob('*.wav'))
        total = sum(p.stat().st_size for p in files)
        for file in files:
            if total <= self.quota:
                break
            if file not in live:
                total -= file.stat().st_size
                file.unlink()
                file.with_suffix(file.suffix + '.json').unlink(missing_ok=True)

    def files(self):
        live = {v[2] for v in self.active.values()}
        result = []
        for p in sorted(self.directory.glob('*.wav'), reverse=True):
            if p in live:
                continue
            source = None
            metadata = p.with_suffix(p.suffix + '.json')
            if metadata.is_file():
                try:
                    source = self._source(json.loads(metadata.read_text(encoding='utf-8')))
                except (OSError, ValueError, TypeError):
                    source = None
            duration = 0.0
            try:
                with wave.open(str(p), 'rb') as wav:
                    frames = wav.getnframes()
                    rate = wav.getframerate()
                    if rate > 0:
                        duration = frames / float(rate)
            except (wave.Error, OSError, EOFError):
                duration = 0.0
            if duration < 1.0:
                continue
            result.append(dict(name=p.name, size=p.stat().st_size, source=source,
                               duration_seconds=round(duration, 3)))
        return result
