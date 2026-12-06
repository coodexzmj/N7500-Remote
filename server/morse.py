"""Small, receive-only Morse helpers used by recording actions.

Encoding is only used to create a local preview. Decoding reads a completed WAV
file and never touches the radio transport or PTT path.
"""

import math
import wave
from collections import Counter
from pathlib import Path

MORSE_CODE = {
    'A': '.-', 'B': '-...', 'C': '-.-.', 'D': '-..', 'E': '.', 'F': '..-.',
    'G': '--.', 'H': '....', 'I': '..', 'J': '.---', 'K': '-.-', 'L': '.-..',
    'M': '--', 'N': '-.', 'O': '---', 'P': '.--.', 'Q': '--.-', 'R': '.-.',
    'S': '...', 'T': '-', 'U': '..-', 'V': '...-', 'W': '.-', 'X': '-..-',
    'Y': '-.--', 'Z': '--..', '0': '-----', '1': '.----', '2': '..---',
    '3': '...--', '4': '....-', '5': '.....', '6': '-....', '7': '--...',
    '8': '---..', '9': '----.', '.': '.-.-.-', ',': '--..--', '?': '..--..',
    "'": '.----.', '/': '-..-.', '(': '-.--.', ')': '-.--.-', ':': '---...',
    '-': '-....-', '@': '.--.-.',
}
MORSE_DECODE = {value: key for key, value in MORSE_CODE.items()}


def encode_text(text):
    """Return normalized Morse for letters, digits and common punctuation."""
    words = []
    for word in str(text).upper().split():
        letters = []
        for char in word:
            code = MORSE_CODE.get(char)
            if code:
                letters.append(code)
        if letters:
            words.append(' '.join(letters))
    return ' / '.join(words)


def _tone_frames(samples, rate, center_hz=700.0):
    frame_size = max(32, int(rate * 0.02))
    step = frame_size // 2
    frames = []
    for start in range(0, max(0, len(samples) - frame_size + 1), step):
        chunk = samples[start:start + frame_size]
        rms = math.sqrt(sum(value * value for value in chunk) / len(chunk))
        phase = 0.0
        real = imag = 0.0
        omega = 2.0 * math.pi * center_hz / rate
        for value in chunk:
            real += value * math.cos(phase)
            imag -= value * math.sin(phase)
            phase += omega
        tone = math.sqrt(real * real + imag * imag) / len(chunk)
        frames.append((rms, tone, start + frame_size / 2.0))
    if not frames:
        return []
    peak = max(tone for _, tone, _ in frames)
    if peak <= 1e-5:
        return []
    threshold = peak * 0.28
    noise = sorted(rms for rms, _, _ in frames)[max(0, len(frames) // 5 - 1)]
    return [(tone >= threshold and rms >= max(noise * 1.35, 1e-4), position / rate)
            for rms, tone, position in frames]


def decode_wav(path):
    """Best-effort Morse decoder for completed recordings.

    The result is intentionally conservative: a clear tone envelope is
    required. The UI labels this as an auxiliary decode, not a guaranteed
    transcription.
    """
    with wave.open(str(path), 'rb') as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        raw = wav.readframes(wav.getnframes())
    if width not in (1, 2):
        raise RuntimeError('仅支持 8 位或 16 位 WAV')
    if width == 1:
        samples = [(value - 128) / 128.0 for value in raw]
    else:
        samples = []
        for index in range(0, len(raw) - 1, 2):
            value = int.from_bytes(raw[index:index + 2], 'little', signed=True)
            samples.append(value / 32768.0)
    if channels > 1:
        samples = [sum(samples[i:i + channels]) / channels
                   for i in range(0, len(samples), channels)]
    frames = _tone_frames(samples, rate)
    if not frames:
        return ''
    runs = []
    current = frames[0][0]
    count = 1
    for active, _ in frames[1:]:
        if active == current:
            count += 1
        else:
            runs.append((current, count))
            current, count = active, 1
    runs.append((current, count))
    active_counts = [count for active, count in runs if active and count >= 2]
    silence_counts = [count for active, count in runs if not active and count >= 1]
    if not active_counts:
        return ''
    unit = max(1.0, min(Counter(active_counts).most_common(1)[0][0],
                        sorted(silence_counts)[len(silence_counts) // 2] if silence_counts else 2))
    output = []
    word_gap = False
    for active, count in runs:
        if active:
            output.append('.' if count < unit * 1.8 else '-')
            word_gap = False
        elif output:
            if count >= unit * 5.0:
                output.append(' / ')
                word_gap = True
            elif count >= unit * 2.5:
                output.append(' ')
    text = []
    for token in ''.join(output).split(' / '):
        chars = []
        for code in token.split():
            chars.append(MORSE_DECODE.get(code, '□'))
        text.append(''.join(chars))
    return ' '.join(text).replace('□□', '□').strip()


def morse_for_recording(path):
    return decode_wav(Path(path))
