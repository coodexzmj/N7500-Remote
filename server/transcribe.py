"""Offline speech-to-text for completed radio recordings."""
import asyncio
from pathlib import Path
import json
import os
import re
import wave

from audio import RATE

TARGET_RATE = 16000
CHUNK_BYTES = 4096


class Transcriber:
    """Lazy, single-job Vosk transcriber with server-side result cache."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.cache_dir = self.data_dir / 'transcripts'
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._model = None

    @staticmethod
    def _is_model_dir(path):
        # Vosk model packages keep the acoustic model at am/final.mdl and the
        # decoding graph under graph/, not at the package root.
        return path.is_dir() and (path / 'am' / 'final.mdl').is_file() and (path / 'graph' / 'Gr.fst').is_file()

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

    def available(self):
        return self.model_path() is not None

    def cache_path(self, recording):
        return self.cache_dir / (Path(recording).stem + '.json')

    def _load_model(self):
        if self._model is not None:
            return self._model
        try:
            from vosk import Model
        except ImportError as exc:
            raise RuntimeError('N1 尚未安装语音识别引擎') from exc
        path = self.model_path()
        if path is None:
            raise RuntimeError('语音识别模型未部署，请先安装中文小模型')
        self._model = Model(str(path))
        return self._model

    def _convert_wav(self, path):
        with wave.open(str(path), 'rb') as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise RuntimeError('录音格式不支持，仅支持单声道 16 位 WAV')
            source_rate = wav.getframerate()
            frames = wav.readframes(wav.getnframes())
        import audioop
        if source_rate == TARGET_RATE:
            return frames
        converted, _ = audioop.ratecv(frames, 2, 1, source_rate, TARGET_RATE, None)
        return converted

    def _recognize(self, path):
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

    @staticmethod
    def _normalize_text(text):
        text = text.strip()
        # The Chinese small model emits spaces between every Han character.
        return re.sub(r'(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '', text)

    async def transcribe(self, recording):
        recording = Path(recording)
        cache = self.cache_path(recording)
        if cache.is_file():
            try:
                return json.loads(cache.read_text(encoding='utf-8'))['text']
            except (OSError, ValueError, KeyError):
                cache.unlink(missing_ok=True)
        async with self._lock:
            if cache.is_file():
                try:
                    return json.loads(cache.read_text(encoding='utf-8'))['text']
                except (OSError, ValueError, KeyError):
                    cache.unlink(missing_ok=True)
            text = await asyncio.to_thread(self._recognize, recording)
            temporary = cache.with_suffix('.tmp')
            temporary.write_text(json.dumps({'text': text}, ensure_ascii=False), encoding='utf-8')
            os.replace(temporary, cache)
            return text
