"""Offline speech-to-text for completed radio recordings."""
import array
import asyncio
import audioop
import json
import os
import re
import sys
import wave
from pathlib import Path

from audio import RATE

TARGET_RATE = 16000
CHUNK_BYTES = 4096
SENSEVOICE_MAX_SECONDS = 28
SENSEVOICE_CHUNK_BYTES = TARGET_RATE * 2 * SENSEVOICE_MAX_SECONDS


class Transcriber:
    """Lazy offline transcriber with SenseVoice preferred and Vosk fallback."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.cache_dir = self.data_dir / 'transcripts'
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._model = None
        self._sensevoice_model = None
        self._warmup_task = None
        try:
            self._sensevoice_threads = max(1, min(4, int(os.environ.get('SENSEVOICE_THREADS', '3'))))
        except ValueError:
            self._sensevoice_threads = 3

    @staticmethod
    def _is_model_dir(path):
        # Vosk model packages keep the acoustic model at am/final.mdl and the
        # decoding graph under graph/, not at the package root.
        return path.is_dir() and (path / 'am' / 'final.mdl').is_file() and (path / 'graph' / 'Gr.fst').is_file()

    @staticmethod
    def _is_sensevoice_model_dir(path):
        if not path.is_dir() or not (path / 'tokens.txt').is_file():
            return False
        return any((path / name).is_file() for name in ('model.int8.onnx', 'model.onnx'))

    def _configured_engine(self):
        return os.environ.get('ASR_ENGINE', 'auto').strip().lower()

    def sensevoice_model_path(self):
        candidates = []
        configured = os.environ.get('SENSEVOICE_MODEL_PATH', '').strip()
        if configured:
            candidates.append(Path(configured))
        candidates.extend((self.data_dir / 'sensevoice', self.data_dir / 'sherpa-onnx-sense-voice'))
        for candidate in candidates:
            if self._is_sensevoice_model_dir(candidate):
                return candidate.resolve()
            if candidate.is_dir():
                children = [p for p in candidate.iterdir() if self._is_sensevoice_model_dir(p)]
                if children:
                    return sorted(children)[-1].resolve()
        return None

    def model_path(self):
        candidates = []
        configured = os.environ.get('VOSK_MODEL_PATH', '').strip()
        if configured:
            candidates.append(Path(configured))
        candidates.extend((self.data_dir / 'vosk', self.data_dir / 'vosk-model-small-cn'))
        for candidate in candidates:
            if self._is_model_dir(candidate):
                return candidate.resolve()
            if candidate.is_dir():
                children = [p for p in candidate.iterdir() if self._is_model_dir(p)]
                if children:
                    return sorted(children)[-1].resolve()
        return None

    def _selected_engine(self):
        configured = self._configured_engine()
        if configured == 'sensevoice':
            return 'sensevoice' if self.sensevoice_model_path() is not None else None
        if configured == 'vosk':
            return 'vosk' if self.model_path() is not None else None
        if self.sensevoice_model_path() is not None:
            return 'sensevoice'
        if self.model_path() is not None:
            return 'vosk'
        return None

    def engine_name(self):
        return self._selected_engine() or 'none'

    def available(self):
        return self._selected_engine() is not None

    def cache_path(self, recording):
        return self.cache_dir / (Path(recording).stem + '.json')

    def _load_sensevoice(self):
        if self._sensevoice_model is not None:
            return self._sensevoice_model
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise RuntimeError('N1 尚未安装 SenseVoice 语音识别引擎') from exc
        path = self.sensevoice_model_path()
        if path is None:
            raise RuntimeError('SenseVoice 语音识别模型未部署')
        model_file = path / 'model.int8.onnx'
        if not model_file.is_file():
            model_file = path / 'model.onnx'
        self._sensevoice_model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_file),
            tokens=str(path / 'tokens.txt'),
            num_threads=self._sensevoice_threads,
            language=os.environ.get('SENSEVOICE_LANGUAGE', 'zh'),
            use_itn=True,
            debug=False,
        )
        return self._sensevoice_model

    def _load_model(self):
        if self._model is not None:
            return self._model
        try:
            from vosk import Model
        except ImportError as exc:
            raise RuntimeError('N1 尚未安装 Vosk 语音识别引擎') from exc
        path = self.model_path()
        if path is None:
            raise RuntimeError('Vosk 语音识别模型未部署')
        self._model = Model(str(path))
        return self._model

    def _load_selected(self):
        engine = self._selected_engine()
        if engine == 'sensevoice':
            return self._load_sensevoice()
        if engine == 'vosk':
            return self._load_model()
        configured = self._configured_engine()
        if configured == 'sensevoice':
            raise RuntimeError('SenseVoice 语音识别模型未部署')
        if configured == 'vosk':
            raise RuntimeError('Vosk 语音识别模型未部署')
        raise RuntimeError('语音识别模型未部署')

    def _convert_wav(self, path):
        with wave.open(str(path), 'rb') as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise RuntimeError('录音格式不支持，仅支持单声道 16 位 WAV')
            source_rate = wav.getframerate()
            frames = wav.readframes(wav.getnframes())
        if source_rate == TARGET_RATE:
            return frames
        converted, _ = audioop.ratecv(frames, 2, 1, source_rate, TARGET_RATE, None)
        return converted

    @staticmethod
    def _split_pcm(pcm):
        """Split long traffic near the quietest point to cap decoder memory."""
        if len(pcm) <= SENSEVOICE_CHUNK_BYTES:
            return [pcm]
        parts = []
        start = 0
        window_bytes = 3200
        search_bytes = TARGET_RATE * 2 * 5
        while len(pcm) - start > SENSEVOICE_CHUNK_BYTES:
            earliest = start + SENSEVOICE_CHUNK_BYTES - search_bytes
            latest = start + SENSEVOICE_CHUNK_BYTES
            cut = latest
            best_rms = None
            for offset in range(earliest, latest, window_bytes):
                sample = pcm[offset:min(offset + window_bytes, latest)]
                if len(sample) < 2:
                    continue
                level = audioop.rms(sample, 2)
                if best_rms is None or level < best_rms:
                    best_rms = level
                    cut = offset + len(sample)
            parts.append(pcm[start:cut])
            start = cut
        parts.append(pcm[start:])
        return parts

    @staticmethod
    def _pcm_to_samples(pcm):
        samples = array.array('h')
        samples.frombytes(pcm)
        if sys.byteorder == 'big':
            samples.byteswap()
        return samples

    def _recognize_sensevoice(self, path):
        recognizer = self._load_sensevoice()
        pcm = self._convert_wav(path)
        texts = []
        for part in self._split_pcm(pcm):
            stream = recognizer.create_stream()
            stream.accept_waveform(TARGET_RATE, self._pcm_to_samples(part))
            recognizer.decode_stream(stream)
            text = self._normalize_text(stream.result.text)
            if text:
                texts.append(text)
        return self._join_text(texts)

    def _recognize_vosk(self, path):
        from vosk import KaldiRecognizer
        model = self._load_model()
        recognizer = KaldiRecognizer(model, TARGET_RATE)
        pcm = self._convert_wav(path)
        for index in range(0, len(pcm), CHUNK_BYTES):
            recognizer.AcceptWaveform(pcm[index:index + CHUNK_BYTES])
        result = recognizer.FinalResult()
        # vosk wheels may return either a JSON string or an already-decoded dict.
        if isinstance(result, str):
            result = json.loads(result)
        return self._normalize_text(result.get('text', ''))

    def _recognize(self, path):
        if self._selected_engine() == 'sensevoice':
            return self._recognize_sensevoice(path)
        if self._selected_engine() == 'vosk':
            return self._recognize_vosk(path)
        self._load_selected()
        raise RuntimeError('语音识别模型未部署')

    @staticmethod
    def _normalize_text(text):
        text = re.sub(r'\s+', ' ', (text or '').strip())
        # The Chinese small model emits spaces between every Han character.
        return re.sub(r'(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '', text)

    @classmethod
    def _join_text(cls, parts):
        result = ''
        for raw in parts:
            text = cls._normalize_text(raw)
            if not text:
                continue
            if not result:
                result = text
            elif re.search(r'[\u4e00-\u9fff，。！？、；：]$', result) or re.match(r'[\u4e00-\u9fff]', text):
                result += text
            else:
                result += ' ' + text
        return result

    def _read_cache(self, recording):
        cache = self.cache_path(recording)
        if not cache.is_file():
            return None
        try:
            data = json.loads(cache.read_text(encoding='utf-8'))
            if data.get('engine') != self.engine_name():
                cache.unlink(missing_ok=True)
                return None
            return str(data['text'])
        except (OSError, ValueError, KeyError, TypeError):
            cache.unlink(missing_ok=True)
            return None

    def _write_cache(self, recording, text):
        cache = self.cache_path(recording)
        temporary = cache.with_suffix('.tmp')
        temporary.write_text(json.dumps({'engine': self.engine_name(), 'text': text}, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, cache)

    async def warmup(self):
        async with self._lock:
            await asyncio.to_thread(self._load_selected)

    def start_warmup(self):
        if self._warmup_task is None or self._warmup_task.done():
            async def run():
                try:
                    await self.warmup()
                except Exception:
                    # A missing model remains reportable from the transcribe endpoint.
                    pass
            self._warmup_task = asyncio.create_task(run())
        return self._warmup_task

    async def transcribe(self, recording):
        recording = Path(recording)
        cached = self._read_cache(recording)
        if cached is not None:
            return cached
        async with self._lock:
            cached = self._read_cache(recording)
            if cached is not None:
                return cached
            text = await asyncio.to_thread(self._recognize, recording)
            self._write_cache(recording, text)
            return text
