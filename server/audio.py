from collections import deque
from fractions import Fraction
import array
import json
import logging
import os
import struct
import threading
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

# Recordings are stored as Ogg/Opus at 16 kHz, 24 kbps VBR (3.2 kB/s) instead of
# 32 kHz WAV PCM (62.5 kB/s). Measured on real RX audio: 99.9% of the energy
# sits below 3.5 kHz, so 16 kHz keeps everything the radio chain can carry and
# 24 kbps mono keeps the spectrum within 0.2 dB of the source. WAV is produced
# on demand for export, transcription and Morse decoding.
OPUS_RATE = 16000
OPUS_BITRATE = 24000
RECORDING_SUFFIX = '.ogg'
LEGACY_SUFFIX = '.wav'
RECORDING_SUFFIXES = (RECORDING_SUFFIX, LEGACY_SUFFIX)
# Recordings longer than this are kept forever: automatic pruning never
# removes them, the operator deletes them by hand from the long-recordings tab.
LONG_RECORDING_SECONDS = 30.0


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


def _ogg_opus_duration(path):
    """Read the final Ogg page granule (48 kHz Opus clock) without decoding.

    Opening thousands of files with FFmpeg on the N1 box costs ~4 ms each;
    reading the last page directly is ~0.3 ms and returns the same duration.
    Returns None when the file does not end in a complete EOS Ogg page.
    """
    with open(path, 'rb') as handle:
        handle.seek(0, 2)
        size = handle.tell()
        if size < 64:
            return None
        tried = 0
        for limit in (8192, 65536):
            tail_len = min(size, limit)
            if tail_len <= tried:
                continue
            tried = tail_len
            handle.seek(size - tail_len)
            tail = handle.read(tail_len)
            search = len(tail) - 27
            while search >= 0:
                pos = tail.rfind(b'OggS', 0, search + 4)
                if pos < 0:
                    break
                if pos + 27 <= len(tail) and tail[pos + 4] == 0 and (tail[pos + 5] & 4):
                    granule = struct.unpack_from('<q', tail, pos + 6)[0]
                    segments = tail[pos + 26]
                    if granule > 0 and pos + 27 + segments <= len(tail):
                        page_len = 27 + segments + sum(tail[pos + 27:pos + 27 + segments])
                        if size - tail_len + pos + page_len == size:
                            return granule / 48000.0
                search = pos - 1
    return None


def recording_duration(path):
    """Seconds of a stored recording: Ogg reads the tail, WAV counts frames."""
    path = Path(path)
    if path.suffix == LEGACY_SUFFIX:
        with wave.open(str(path), 'rb') as wav:
            rate = wav.getframerate()
            return wav.getnframes() / float(rate) if rate else 0.0
    if path.suffix == RECORDING_SUFFIX:
        try:
            duration = _ogg_opus_duration(path)
        except OSError:
            return 0.0
        if duration is not None:
            return duration
    with av.open(str(path)) as container:
        stream = container.streams.audio[0]
        if stream.duration and stream.time_base:
            return float(stream.duration * stream.time_base)
    return 0.0


def export_wav(path, directory):
    """Return a WAV path for a stored recording, transcoding Ogg on demand."""
    path = Path(path)
    if path.suffix == LEGACY_SUFFIX:
        return path
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ('%s-%d.wav' % (path.stem, time.time_ns()))
    with av.open(str(path)) as source, av.open(str(target), 'w', format='wav') as sink:
        stream = sink.add_stream('pcm_s16le', rate=RATE, layout='mono')
        resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)
        for frame in source.decode(audio=0):
            for out in resampler.resample(frame):
                for packet in stream.encode(out):
                    sink.mux(packet)
        for out in resampler.resample(None):
            for packet in stream.encode(out):
                sink.mux(packet)
        for packet in stream.encode(None):
            sink.mux(packet)
    return target


class OpusWriter:
    """Incremental Ogg/Opus: takes 32 kHz PCM, stores 16 kHz 24 kbps VBR."""

    def __init__(self, path, rate=OPUS_RATE, bitrate=OPUS_BITRATE):
        self.container = av.open(str(path), 'w', format='ogg')
        self.stream = self.container.add_stream('libopus', rate=rate, layout='mono')
        self.stream.bit_rate = bitrate
        self.stream.options = {'application': 'voip', 'vbr': 'on', 'frame_duration': '20'}
        self.resampler = av.AudioResampler(format='s16', layout='mono', rate=rate)
        self.pts = 0
        self.closed = False

    def _mux(self, frames):
        for frame in frames:
            frame.pts = self.pts
            self.pts += frame.samples
            for packet in self.stream.encode(frame):
                self.container.mux(packet)

    def write(self, pcm):
        if not pcm:
            return
        frame = av.AudioFrame(format='s16', layout='mono', samples=len(pcm) // 2)
        frame.sample_rate = RATE
        frame.planes[0].update(pcm)
        self._mux(self.resampler.resample(frame))

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self._mux(self.resampler.resample(None))
            for packet in self.stream.encode(None):
                self.container.mux(packet)
        finally:
            self.container.close()


def export_opus(path, directory):
    """Return an Ogg/Opus path for a stored recording, transcoding legacy WAV."""
    path = Path(path)
    if path.suffix == RECORDING_SUFFIX:
        return path
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ('%s-%d.ogg' % (path.stem, time.time_ns()))
    writer = OpusWriter(target)
    try:
        with av.open(str(path)) as source:
            resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)
            for frame in source.decode(audio=0):
                for out in resampler.resample(frame):
                    writer.write(bytes(out.planes[0])[:out.samples * 2])
            for out in resampler.resample(None):
                writer.write(bytes(out.planes[0])[:out.samples * 2])
    finally:
        writer.close()
    return target


def recording_tail_pcm(path, seconds=3.0):
    """Return 32 kHz mono s16 PCM for the last N seconds of a recording."""
    path = Path(path)
    cap = max(1, int(RATE * float(seconds))) * 2
    with av.open(str(path)) as source:
        stream = source.streams.audio[0]
        try:
            duration = recording_duration(path)
            if duration > seconds + 0.5:
                source.seek(int(max(0.0, duration - seconds - 0.5) * 1_000_000), backward=True)
        except Exception:
            pass
        resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)
        tail = bytearray()
        for frame in source.decode(stream):
            for out in resampler.resample(frame):
                tail.extend(bytes(out.planes[0])[:out.samples * 2])
                if len(tail) > cap:
                    del tail[:-cap]
        for out in resampler.resample(None):
            tail.extend(bytes(out.planes[0])[:out.samples * 2])
        if len(tail) > cap:
            del tail[:-cap]
    return bytes(tail)


class Recorder:
    """Separate RX/TX recordings; close every five minutes or at end of traffic."""
    def __init__(self, directory, quota_bytes=200 * 1024**2, max_files=4000):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.exports = self.directory / 'exports'
        self.quota = quota_bytes
        self.max_files = max_files
        self.active = {}
        self._durations = {}
        self._protected = {}
        self._list_cache = (0.0, None)
        self._closed = deque()
        self._closed_lock = threading.Lock()
        self._prune_lock = threading.Lock()
        self._prune_requested = False
        self._kept = None
        self.prune()
        threading.Thread(target=self._warm_durations, name='n7500-recording-index', daemon=True).start()

    def _warm_durations(self):
        """Fill the duration/metadata cache in the background at startup.

        The first recording list after a restart used to open every stored file
        on the request path (seconds on N1). Warming only touches the cache;
        files() still validates mtime/size and rescans the directory, so new or
        changed recordings are never hidden.
        """
        try:
            with os.scandir(self.directory) as scan:
                entries = [entry for entry in scan if entry.name.endswith(RECORDING_SUFFIXES)]
        except OSError:
            return
        if len(entries) < 100:
            return
        for entry in entries:
            name = entry.name
            try:
                stat = entry.stat()
            except OSError:
                continue
            known = self._durations.get(name)
            if known and known[0] == stat.st_mtime and known[1] == stat.st_size:
                continue
            p = self.directory / name
            duration = 0.0
            try:
                duration = recording_duration(p)
            except (wave.Error, OSError, EOFError, ValueError, av.error.FFmpegError):
                duration = 0.0
            source = None
            if duration >= 1.0:
                try:
                    with open(str(p) + '.json', encoding='utf-8') as handle:
                        source = self._source(json.load(handle))
                except (OSError, ValueError, TypeError):
                    source = None
            self._durations[name] = (stat.st_mtime, stat.st_size, duration, source)

    def write(self, direction, pcm, source=None):
        if not pcm:
            return
        source = self._source(source)
        item = self.active.get(direction)
        if item and (item[1] + len(pcm) > RATE * 2 * 300 or item[3] != source):
            self.close(direction)
            item = None
        if item is None:
            # Pruning scans the whole recording directory (thousands of files);
            # run it from the background worker so audio never waits on it.
            self._prune_requested = True
            name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + direction + '-' + uuid.uuid4().hex[:8] + RECORDING_SUFFIX
            path = self.directory / name
            item = [OpusWriter(path), 0, path, source]
            self.active[direction] = item
            path.with_suffix(path.suffix + '.json').write_text(
                json.dumps(source, ensure_ascii=False), encoding='utf-8')
        item[0].write(pcm)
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
                with self._closed_lock:
                    self._closed.append(item[2].name)

    def take_closed(self):
        """Names of recordings finished since the last call (oldest first)."""
        with self._closed_lock:
            names = list(self._closed)
            self._closed.clear()
        return names

    def prune_requested(self):
        return self._prune_requested

    def _stored(self):
        """Every stored recording, oldest first, in either container."""
        # listdir + str sort is noticeably cheaper than sorting Path objects
        # in a 4000-entry directory on the N1 box.
        names = [name for name in os.listdir(self.directory)
                 if name.endswith(RECORDING_SUFFIXES)]
        names.sort()
        return [self.directory / name for name in names]

    def _sweep_exports(self, age=600):
        """Drop WAV exports nobody downloaded: they are temporary by design."""
        if not self.exports.is_dir():
            return
        cutoff = time.time() - age
        for file in self.exports.glob('*.wav'):
            try:
                if file.stat().st_mtime < cutoff:
                    file.unlink()
            except OSError:
                continue

    def _is_long_recording(self, path, stat):
        cached = self._protected.get(path.name)
        if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
            return cached[2]
        try:
            duration = recording_duration(path)
        except (wave.Error, OSError, EOFError, ValueError, av.error.FFmpegError):
            duration = 0.0
        protected = duration > LONG_RECORDING_SECONDS
        self._protected[path.name] = (stat.st_mtime, stat.st_size, protected)
        return protected

    def _keep_marker(self, name):
        return self.directory / (str(name) + '.keep')

    def is_kept(self, name):
        return self._keep_marker(name).is_file()

    def _kept_names(self):
        """Set of saved recording names; one directory scan instead of N stats."""
        if self._kept is None:
            self._kept = {p.name[:-len('.keep')] for p in self.directory.glob('*.keep')}
        return self._kept

    def set_kept(self, name, kept=True):
        """Manually save an arbitrary recording into the protected list."""
        marker = self._keep_marker(name)
        if kept:
            marker.touch(exist_ok=True)
        else:
            marker.unlink(missing_ok=True)
        if self._kept is not None:
            if kept:
                self._kept.add(str(name))
            else:
                self._kept.discard(str(name))
        self._list_cache = (0.0, None)

    def is_protected(self, name):
        path = self.directory / name
        try:
            stat = path.stat()
        except OSError:
            return False
        return self.is_kept(name) or self._is_long_recording(path, stat)

    def delete(self, name):
        """Delete one stored recording by name (manual operator action)."""
        with self._prune_lock:
            path = self.directory / name
            path.unlink()
            path.with_suffix(path.suffix + '.json').unlink(missing_ok=True)
            self._keep_marker(name).unlink(missing_ok=True)
            if self._kept is not None:
                self._kept.discard(str(name))
            self._durations.pop(name, None)
            self._protected.pop(name, None)
            self._list_cache = (0.0, None)

    def prune(self):
        """Keep the newest recordings only: at most max_files and quota bytes.

        Recordings longer than LONG_RECORDING_SECONDS and recordings the
        operator manually saved are protected from automatic deletion.
        """
        with self._prune_lock:
            return self._prune_locked()

    def _prune_locked(self):
        self._prune_requested = False
        self._sweep_exports()
        live = {v[2] for v in self.active.values()}
        entries = []
        for file in self._stored():
            try:
                stat = file.stat()
                entries.append((file, stat.st_size, stat))
            except OSError:
                continue
        total = sum(size for _, size, _ in entries)
        remaining = len(entries)
        removed = 0
        protected = 0
        index = 0
        while index < len(entries) and (remaining > self.max_files or total > self.quota):
            file, size, stat = entries[index]
            index += 1
            if file in live:
                continue
            if self.is_kept(file.name) or self._is_long_recording(file, stat):
                protected += 1
                continue
            try:
                file.unlink()
            except OSError:
                continue
            file.with_suffix(file.suffix + '.json').unlink(missing_ok=True)
            self._keep_marker(file.name).unlink(missing_ok=True)
            if self._kept is not None:
                self._kept.discard(file.name)
            self._durations.pop(file.name, None)
            self._protected.pop(file.name, None)
            self._list_cache = (0.0, None)
            remaining -= 1
            total -= size
            removed += 1
        if removed or protected:
            LOG.info('Recordings pruned: removed %d, protected %d saved/long, kept %d files / %.1f MB',
                     removed, protected, remaining, total / 1024**2)
        return removed

    def files(self):
        now = time.monotonic()
        cached_at, cached = self._list_cache
        if cached is not None and now - cached_at < 1.0:
            return cached
        live = {v[2] for v in self.active.values()}
        try:
            with os.scandir(self.directory) as scan:
                entries = [entry for entry in scan if entry.name.endswith(RECORDING_SUFFIXES)]
        except OSError:
            entries = []
        entries.sort(key=lambda entry: entry.name, reverse=True)
        result = []
        kept_names = self._kept_names()
        for entry in entries:
            p = self.directory / entry.name
            if p in live:
                continue
            try:
                stat = entry.stat()
            except OSError:
                continue
            name = entry.name
            known = self._durations.get(name)
            if known and known[0] == stat.st_mtime and known[1] == stat.st_size:
                duration, source = known[2], known[3]
            else:
                duration = 0.0
                try:
                    duration = recording_duration(p)
                except (wave.Error, OSError, EOFError, ValueError, av.error.FFmpegError):
                    duration = 0.0
                if duration < 1.0:
                    self._durations[name] = (stat.st_mtime, stat.st_size, duration, None)
                    continue
                source = None
                try:
                    with open(str(p) + '.json', encoding='utf-8') as handle:
                        source = self._source(json.load(handle))
                except (OSError, ValueError, TypeError):
                    source = None
                self._durations[name] = (stat.st_mtime, stat.st_size, duration, source)
            if duration < 1.0:
                continue
            kept = name in kept_names
            long_recording = duration > LONG_RECORDING_SECONDS
            protected = long_recording or kept
            self._protected[name] = (stat.st_mtime, stat.st_size, long_recording)
            result.append(dict(name=name, size=stat.st_size, source=source,
                               duration_seconds=round(duration, 3),
                               kept=kept, protected=protected))
        self._list_cache = (now, result)
        return result
