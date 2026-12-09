"""Small, receive-only Morse helpers used by recording actions.

Encoding is only used to create a local preview. Decoding reads a completed WAV
file and never touches the radio transport or PTT path.

The decoder deliberately avoids a fixed sidetone: stations use anything from
600 to 900 Hz, and a decoder locked to 700 Hz simply hears nothing from an
880 Hz operator. It finds the dominant tone first, then slices the envelope
with hysteresis and a two-cluster estimate of the dot length.
"""

import math
import wave
from pathlib import Path

MORSE_CODE = {
    'A': '.-', 'B': '-...', 'C': '-.-.', 'D': '-..', 'E': '.', 'F': '..-.',
    'G': '--.', 'H': '....', 'I': '..', 'J': '.---', 'K': '-.-', 'L': '.-..',
    'M': '--', 'N': '-.', 'O': '---', 'P': '.--.', 'Q': '--.-', 'R': '.-.',
    'S': '...', 'T': '-', 'U': '..-', 'V': '...-', 'W': '.--', 'X': '-..-',
    'Y': '-.--', 'Z': '--..', '0': '-----', '1': '.----', '2': '..---',
    '3': '...--', '4': '....-', '5': '.....', '6': '-....', '7': '--...',
    '8': '---..', '9': '----.', '.': '.-.-.-', ',': '--..--', '?': '..--..',
    "'": '.----.', '/': '-..-.', '(': '-.--.', ')': '-.--.-', ':': '---...',
    '-': '-....-', '@': '.--.-.',
}
MORSE_DECODE = {value: key for key, value in MORSE_CODE.items()}
if len(MORSE_DECODE) != len(MORSE_CODE):
    # A duplicate pattern silently shadows a letter: W once shipped as '.-' and
    # every decoded A came back as W.
    raise RuntimeError('Morse table contains duplicate patterns')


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


def _resample(samples, rate, target=8000.0):
    """Decimate with a boxcar; the envelope only needs 8 kHz."""
    factor = max(1, int(round(rate / target)))
    if factor <= 1:
        return samples, float(rate)
    out = []
    for start in range(0, len(samples) - factor + 1, factor):
        chunk = samples[start:start + factor]
        out.append(sum(chunk) / factor)
    return out, rate / factor


def _goertzel(chunk, rate, freq):
    omega = 2.0 * math.pi * freq / rate
    coeff = 2.0 * math.cos(omega)
    s1 = s2 = 0.0
    for value in chunk:
        s0 = value + coeff * s1 - s2
        s2 = s1
        s1 = s0
    return max(0.0, s1 * s1 + s2 * s2 - coeff * s1 * s2)


def _dominant_frequency(samples, rate, low=300.0, high=1400.0):
    """Find the CW sidetone by scanning the loudest window."""
    window = min(len(samples), max(64, int(rate * 0.25)))
    if window < 64:
        return None
    stride = max(1, window // 4)
    best_start, best_energy = 0, -1.0
    for start in range(0, max(1, len(samples) - window + 1), stride):
        energy = 0.0
        for value in samples[start:start + window]:
            energy += abs(value)
        if energy > best_energy:
            best_energy, best_start = energy, start
    chunk = samples[best_start:best_start + window]
    best_freq, best_power = None, -1.0
    freq = low
    while freq <= high:
        power = _goertzel(chunk, rate, freq)
        if power > best_power:
            best_power, best_freq = power, freq
        freq += 10.0
    if best_freq is None:
        return None
    # Refine around the coarse peak.
    centre = best_freq
    freq = centre - 10.0
    while freq <= centre + 10.0:
        power = _goertzel(chunk, rate, freq)
        if power > best_power:
            best_power, best_freq = power, freq
        freq += 2.5
    return best_freq


def _envelope(samples, rate, freq, frame_ms=20.0, hop_ms=10.0):
    """Tone-band energy and RMS per frame, tolerant of a small carrier offset."""
    frame = max(16, int(rate * frame_ms / 1000.0))
    hop = max(1, int(rate * hop_ms / 1000.0))
    offsets = (-40.0, 0.0, 40.0)
    tones, levels = [], []
    for start in range(0, len(samples) - frame + 1, hop):
        chunk = samples[start:start + frame]
        power = 0.0
        for offset in offsets:
            power += _goertzel(chunk, rate, freq + offset)
        tones.append(math.sqrt(power) / frame)
        levels.append(math.sqrt(sum(value * value for value in chunk) / frame))
    return tones, levels


def _slice(tones, low, high):
    """Two-level slicer: enter above `high`, leave below `low`."""
    states = []
    on = False
    for value in tones:
        if on:
            if value < low:
                on = False
        elif value > high:
            on = True
        states.append(on)
    return states


def _runs(states, tones, min_frames):
    """Collapse to runs of (is_on, frames, mean tone energy).

    Runs shorter than min_frames are absorbed, so a one-frame dropout inside a
    dash cannot split it in two.
    """
    if not states:
        return []
    runs = []
    current, count, total = states[0], 1, tones[0]
    for state, tone in zip(states[1:], tones[1:]):
        if state == current:
            count += 1
            total += tone
        else:
            runs.append([current, count, total / count])
            current, count, total = state, 1, tone
    runs.append([current, count, total / count])
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for index, run in enumerate(runs):
            if run[1] >= min_frames or index == 0 or index == len(runs) - 1:
                continue
            run[0] = runs[index - 1][0]
            del runs[index]
            previous = runs[index - 1]
            absorbed = runs[index]
            previous[2] = (previous[1] * previous[2] + run[1] * run[2] + absorbed[1] * absorbed[2]) / (
                previous[1] + run[1] + absorbed[1])
            previous[1] += run[1] + absorbed[1]
            changed = True
            break
    merged = []
    for state, count, level in runs:
        if merged and merged[-1][0] == state:
            merged[-1][2] = ((merged[-1][1] * merged[-1][2] + count * level) / (merged[-1][1] + count))
            merged[-1][1] += count
        else:
            merged.append([state, count, level])
    return merged


def _estimate_dot(marks, gaps):
    """Dot length in seconds: two-cluster split of marks, capped by the typical gap."""
    marks = sorted(m for m in marks if m > 0)
    if not marks:
        return None
    low, high = marks[0], marks[-1]
    if high / max(low, 1e-6) < 1.9:
        dot = low
    else:
        centre_low, centre_high = low, high
        for _ in range(30):
            group_low = [m for m in marks if abs(m - centre_low) <= abs(m - centre_high)]
            group_high = [m for m in marks if abs(m - centre_low) > abs(m - centre_high)]
            next_low = sum(group_low) / len(group_low) if group_low else centre_low
            next_high = sum(group_high) / len(group_high) if group_high else centre_high
            if abs(next_low - centre_low) < 1e-6 and abs(next_high - centre_high) < 1e-6:
                centre_low, centre_high = next_low, next_high
                break
            centre_low, centre_high = next_low, next_high
        dot = min(centre_low, centre_high)
    short_gaps = sorted(g for g in gaps if g > 0)
    if short_gaps:
        # The minimum gap is usually a glitch; the low quantile is the real
        # inter-element spacing.
        reference = short_gaps[min(len(short_gaps) - 1, max(0, len(short_gaps) // 4))]
        dot = min(dot, reference)
    return max(dot, 1e-6)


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
    samples, work_rate = _resample(samples, rate)
    if len(samples) < 32:
        return ''
    freq = _dominant_frequency(samples, work_rate)
    if not freq:
        return ''
    tones, levels = _envelope(samples, work_rate, freq)
    if not tones:
        return ''
    ordered = sorted(tones)
    noise = ordered[max(0, int(len(ordered) * 0.2) - 1)]
    peak = ordered[max(0, int(len(ordered) * 0.97) - 1)]
    if peak <= 0 or peak / max(noise, 1e-9) < 3.0:
        return ''
    hop = 0.01
    span = peak - noise
    states = _slice(tones, noise + span * 0.28, noise + span * 0.45)
    runs = _runs(states, tones, 2)
    # A hiss at the edge of a recording can look exactly like a dot. A real
    # element carries close to the tone energy of its neighbours, so anything
    # far below the median mark is dropped before the timing maths runs.
    mark_levels = sorted(level for state, _, level in runs if state)
    if not mark_levels:
        return ''
    floor = mark_levels[len(mark_levels) // 2] * 0.55
    for run in runs:
        if run[0] and run[2] < floor:
            run[0] = False
    collapsed = []
    for state, count, level in runs:
        if collapsed and collapsed[-1][0] == state:
            previous = collapsed[-1]
            previous[2] = (previous[1] * previous[2] + count * level) / (previous[1] + count)
            previous[1] += count
        else:
            collapsed.append([state, count, level])
    runs = collapsed
    # Where the first mark starts, so absolute timings stay meaningful after the
    # edge silence is trimmed.
    offset = 0.0
    for state, count, _level in runs:
        if state:
            break
        offset += count * hop
    # Drop the leading/trailing silence so the gap statistics stay honest.
    while runs and not runs[0][0]:
        runs.pop(0)
    while runs and not runs[-1][0]:
        runs.pop()
    if not any(state for state, _, _ in runs):
        return ''
    marks = [count * hop for state, count, _ in runs if state]
    gaps = [count * hop for state, count, _ in runs if not state]
    dot = _estimate_dot(marks, gaps)
    if not dot:
        return ''
    # A mark shorter than half a dot at the very end is usually a truncated tail.
    while runs and runs[-1][0] and runs[-1][1] * hop < dot * 0.55:
        runs.pop()
        while runs and not runs[-1][0]:
            runs.pop()
    symbols = []
    # A lone dot sitting at the very end of the recording, a full word gap away
    # from the previous letter, is the PTT release transient far more often than
    # it is a letter. Dropping it turns 'DE BR4AAE' back into 'DE BR4AA'.
    if len(runs) >= 3 and runs[-1][0] and runs[-1][1] * hop < dot * 1.6:
        previous_gap = runs[-2][1] * hop if not runs[-2][0] else 0.0
        end_time = offset + sum(count * hop for _state, count, _level in runs)
        if previous_gap >= dot * 5.0 and end_time >= len(samples) / work_rate - 0.35:
            runs.pop()
            while runs and not runs[-1][0]:
                runs.pop()
    for state, count, _level in runs:
        length = count * hop
        if state:
            if length < dot * 0.55:
                continue
            symbols.append('.' if length < dot * 2.0 else '-')
        elif symbols:
            if length >= dot * 5.0:
                symbols.append(' / ')
            elif length >= dot * 2.0:
                symbols.append(' ')
    words = []
    for token in ''.join(symbols).split(' / '):
        letters = [MORSE_DECODE.get(code, '□') for code in token.split()]
        if letters:
            words.append(''.join(letters))
    text = ' '.join(words)
    # A sub-second slice that yields a single dot is a fragment of a longer
    # transmission (the radio split it), not an answer worth showing.
    if text == 'E' and len(samples) / work_rate < 1.2:
        return ''
    return text


def morse_for_recording(path):
    return decode_wav(Path(path))
