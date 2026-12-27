import math
import struct
import time
import unittest

import numpy as np

from signal_monitor import (
    RATE, SignalMonitor, _crc_x25, _valid_ax25, analyze_pcm, analyze_tail_pcm,
    decode_aprs_audio, decode_bss_audio, detect_ctcss, detect_dtmf, parse_aprs_packet,
    parse_bss_payload,
)


def pcm_bytes(samples):
    values = np.clip(np.asarray(samples, dtype=np.float64), -1, 1)
    return struct.pack('<' + 'h' * len(values), *np.rint(values * 32767).astype(np.int16))


def tx_address(call, last=False, ssid=0):
    call = call.upper().ljust(6)[:6]
    return b''.join(bytes([(ord(char) << 1) & 0xfe]) for char in call) + bytes([(ssid << 1) | int(last)])


def ax25_payload(source='N1ABC-9', destination='APRS', path=('WIDE1-1',),
                 info='!3112.34N/12130.56E- test'):
    parts = source.split('-')
    source_ssid = int(parts[1]) if len(parts) == 2 else 0
    addresses = [tx_address(destination)]
    addresses.append(tx_address(parts[0], ssid=source_ssid))
    for item in path:
        call_ssid = item.split('-')
        addresses.append(tx_address(call_ssid[0], ssid=int(call_ssid[1]) if len(call_ssid) == 2 else 0,
                                    last=item == path[-1]))
    if not addresses[1][-1] & 1:
        if len(path) == 0:
            addresses[1] = addresses[1][:-1] + bytes([addresses[1][-1] | 1])
    return b''.join(addresses) + b'\x03\xf0' + info.encode('ascii')


def hdlc_bits(payload):
    def stuff(data):
        bits = []
        ones = 0
        for byte in data:
            for bit_index in range(8):
                bit = (byte >> bit_index) & 1
                bits.append(bit)
                if bit:
                    ones += 1
                    if ones == 5:
                        bits.append(0)
                        ones = 0
                else:
                    ones = 0
        return bits

    fcs = _crc_x25(payload).to_bytes(2, 'little')
    data = stuff(payload + fcs)
    flag = [0, 1, 1, 1, 1, 1, 1, 0]
    return flag * 4 + data + flag


def afsk_samples(payload, amplitude=.55, noise=.008, offset=0.0, baud=1200.0, seed=7, tilt_db=0.0):
    bits = hdlc_bits(payload)
    tone = 1
    tones = []
    for bit in bits:
        if bit == 0:
            tone = 1 - tone
        tones.append(tone)
    rng = np.random.default_rng(seed)
    space_gain = 10 ** (-tilt_db / 20.0)
    phase = 0.0
    pieces = []
    spb = RATE / baud
    for index, item in enumerate(tones):
        count = int(math.floor((index + 1) * spb) - math.floor(index * spb))
        frequency = (1200.0 if item else 2200.0) + offset
        times = np.arange(count, dtype=np.float64) / RATE
        gain = 1.0 if item else space_gain
        pieces.append(gain * np.sin(phase + 2 * np.pi * frequency * times))
        phase = (phase + 2 * np.pi * frequency * count / RATE) % (2 * np.pi)
    body = amplitude * np.concatenate(pieces)
    lead = .18 * amplitude * np.sin(2 * np.pi * (1200 + offset) * np.arange(int(RATE * .18)) / RATE)
    tail = np.zeros(int(RATE * .12))
    return np.concatenate((lead, body, tail)) + rng.normal(0, noise, len(lead) + len(body) + len(tail))


def dtmf_samples(sequence='123', tone_seconds=.18, gap_seconds=.09):
    rows = (697.0, 770.0, 852.0, 941.0)
    cols = (1209.0, 1336.0, 1477.0, 1633.0)
    mapping = {
        '1': (0, 0), '2': (0, 1), '3': (0, 2),
        '4': (1, 0), '5': (1, 1), '6': (1, 2),
        '7': (2, 0), '8': (2, 1), '9': (2, 2),
        '*': (3, 0), '0': (3, 1), '#': (3, 2),
    }
    pieces = [np.zeros(int(RATE * .08))]
    for digit in sequence:
        row, col = mapping[digit]
        times = np.arange(int(RATE * tone_seconds)) / RATE
        pieces.append(.22 * (np.sin(2 * np.pi * rows[row] * times) +
                             np.sin(2 * np.pi * cols[col] * times)))
        pieces.append(np.zeros(int(RATE * gap_seconds)))
    pieces.append(np.zeros(int(RATE * .12)))
    return np.concatenate(pieces)


class SignalMonitorTests(unittest.TestCase):
    def test_crc_x25_known_vector_and_ax25_validation(self):
        self.assertEqual(_crc_x25(b'123456789'), 0x906e)
        payload = ax25_payload()
        fcs = _crc_x25(payload).to_bytes(2, 'little')
        self.assertTrue(_valid_ax25(payload + fcs)[0])
        self.assertFalse(_valid_ax25(payload + b'\x00\x00')[0])

    def test_aprs_parser_extracts_station_path_message_and_position(self):
        payload = ax25_payload(info=':CQTEST   :hello from APRS')
        packet = parse_aprs_packet(payload)
        self.assertEqual(packet['source'], 'N1ABC-9')
        self.assertEqual(packet['destination'], 'APRS')
        self.assertEqual(packet['path'], ['WIDE1-1'])
        self.assertEqual(packet['kind'], 'APRS 消息')
        self.assertEqual(packet['message_target'], 'CQTEST')
        self.assertEqual(packet['message'], 'hello from APRS')

        position = parse_aprs_packet(ax25_payload())['position']
        self.assertAlmostEqual(position['latitude'], 31.2056667, places=6)
        self.assertAlmostEqual(position['longitude'], 121.5093333, places=6)

    def test_synthetic_1200_baud_afsk_decodes_aprs(self):
        payload = ax25_payload()
        frames = decode_aprs_audio(afsk_samples(payload))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]['source'], 'N1ABC-9')
        self.assertEqual(frames[0]['kind'], 'APRS')
        self.assertAlmostEqual(frames[0]['position']['latitude'], 31.2056667, places=6)

    def test_afsk_survives_noise_offset_and_clock_mismatch(self):
        # Long beacon-like payload: the old fixed-window correlator lost these.
        payload = ax25_payload(info='!3112.34N/12130.56E- ' + 'X' * 60)
        for kwargs in (dict(noise=.25, seed=1),
                       dict(offset=150.0, noise=.1, seed=2),
                       dict(baud=1196.0, seed=3),
                       dict(baud=1204.0, seed=4)):
            frames = decode_aprs_audio(afsk_samples(payload, **kwargs))
            self.assertEqual(len(frames), 1, kwargs)
            self.assertEqual(frames[0]['source'], 'N1ABC-9')

    def test_coherent_afsk_survives_deemphasis_tilt_and_noise(self):
        # Real handhelds (and the SBC/Opus path of the N1) tilt the audio so
        # 2200 Hz sits 10-13 dB below 1200 Hz, which broke the old parallel
        # amplitude slicer. The coherent CPFSK phase-trellis receiver must
        # still decode through tilt + noise + frequency offset + baud error.
        payload = ax25_payload(info='!3112.34N/12130.56E- ' + 'X' * 60)
        for kwargs in (dict(tilt_db=12, noise=.02, seed=5),
                       dict(tilt_db=12, noise=.01, offset=40.0, seed=6),
                       dict(tilt_db=12, noise=.008, baud=1204.0, seed=7),
                       dict(tilt_db=12, noise=.008, baud=1196.0, seed=8)):
            frames = decode_aprs_audio(afsk_samples(payload, **kwargs))
            self.assertEqual(len(frames), 1, kwargs)
            self.assertEqual(frames[0]['source'], 'N1ABC-9')

    def test_synthetic_1200_baud_afsk_decodes_bss(self):
        payload = bytes.fromhex('010520414637370121052441463737')
        frames = decode_bss_audio(afsk_samples(payload))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]['kind'], 'BSS')
        self.assertEqual(frames[0]['from_'], 'AF77')
        self.assertEqual(frames[0]['message'], 'AF77')
        self.assertIn('AF77', frames[0]['summary'])
        self.assertEqual(decode_aprs_audio(afsk_samples(payload)), [])

    def test_bss_with_firmware_prefix_and_location_decodes(self):
        # Captured on air from N7500 tail ident: 0x01 marker followed by a
        # 5-byte firmware header before the standard TLV stream.
        payload = bytes.fromhex(
            '018b0000f1b507204248344754470d250e4907379b87002a0000ffff')
        frames = decode_bss_audio(afsk_samples(payload))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]['from_'], 'BH4GTG')
        self.assertEqual(frames[0]['prefix'], '8b0000f1b5')
        self.assertEqual(frames[0]['location']['latitude'], 31.20663)
        self.assertEqual(frames[0]['location']['longitude'], 121.4765)
        self.assertEqual(frames[0]['location']['altitude'], 42)
        self.assertEqual(frames[0]['location']['speed'], 0)
        self.assertIsNone(frames[0]['location']['heading'])
        self.assertIn('来源呼号 BH4GTG', frames[0]['summary'])
        self.assertIn('31.20663°N 121.47650°E', frames[0]['summary'])
        # Documented KK7VZT example decodes to the Portland, OR area.
        example = parse_bss_payload(bytes.fromhex(
            '0107204B4B37565A540D2514C72DC7CDF1002A00000151'))
        self.assertEqual(example['from_'], 'KK7VZT')
        self.assertAlmostEqual(example['location']['latitude'], 45.3903, places=4)
        self.assertAlmostEqual(example['location']['longitude'], -122.76103, places=4)
        self.assertEqual(example['location']['heading'], 337)
        self.assertEqual(decode_aprs_audio(afsk_samples(payload)), [])
        report = analyze_tail_pcm(pcm_bytes(np.concatenate((
            np.zeros(int(RATE * 1.0)), afsk_samples(payload)))))
        self.assertTrue(report['detected'])
        self.assertIn('BH4GTG', report['summary'])

    def test_tail_analysis_only_reports_signaling_at_the_tail(self):
        payload = bytes.fromhex('010520414637370121052441463737')
        burst = afsk_samples(payload)
        silence = np.zeros(int(RATE * 3.2))
        at_tail = pcm_bytes(np.concatenate((silence, burst, np.zeros(int(RATE * .2)))))
        report = analyze_tail_pcm(at_tail)
        self.assertTrue(report['detected'])
        self.assertGreaterEqual(len(report['events']), 1)
        self.assertEqual(report['events'][0]['kind'], 'bss')
        self.assertIn('AF77', report['summary'])
        self.assertLessEqual(report['analyzed_seconds'], 3.01)
        at_head = pcm_bytes(np.concatenate((burst, silence)))
        self.assertFalse(analyze_tail_pcm(at_head)['detected'],
                         'signaling early in the recording is not tail signaling')
        single = pcm_bytes(np.concatenate((silence, dtmf_samples('1'), np.zeros(int(RATE * .5)))))
        self.assertFalse(analyze_tail_pcm(single)['detected'],
                         'a single DTMF digit is not reported as tail signaling')
        sequence = pcm_bytes(np.concatenate((silence, dtmf_samples('123'), np.zeros(int(RATE * .5)))))
        report = analyze_tail_pcm(sequence)
        self.assertTrue(report['detected'])
        self.assertIn('123', report['summary'])

    def test_synthetic_dtmf_sequence(self):
        events = detect_dtmf(dtmf_samples('123'))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['digits'], '123')
        self.assertGreaterEqual(events[0]['confidence'], .5)

    def test_standard_ctcss_tone(self):
        times = np.arange(int(RATE * 2.1)) / RATE
        tone = .20 * np.sin(2 * np.pi * 88.5 * times)
        noise = np.random.default_rng(9).normal(0, .015, len(tone))
        events = detect_ctcss(tone + noise)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['tone'], 88.5)

    def test_noise_does_not_emit_aprs_or_dtmf(self):
        noise = np.random.default_rng(11).normal(0, .18, int(RATE * 2.2))
        self.assertEqual(decode_aprs_audio(noise), [])
        self.assertEqual(detect_dtmf(noise), [])

    def test_analyze_pcm_labels_receiver_source(self):
        events = analyze_pcm(pcm_bytes(dtmf_samples('9')),
                             dict(side='B', channel_id=2, channel_name='中继B'))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['source']['side'], 'B')
        self.assertEqual(events[0]['source']['channel_name'], '中继B')

    def test_background_monitor_is_bounded_and_clearable(self):
        monitor = SignalMonitor()
        started = time.perf_counter()
        monitor.feed(pcm_bytes(dtmf_samples('5')), dict(side='A', channel_id=0, channel_name='测试A'))
        self.assertTrue(monitor.finish())
        self.assertLess(time.perf_counter() - started, .12)
        deadline = time.time() + 4
        while time.time() < deadline:
            snapshot = monitor.snapshot()
            if snapshot['latest']['dtmf']:
                break
            time.sleep(.05)
        self.assertIsNotNone(monitor.snapshot()['latest']['dtmf'])
        monitor.feed(pcm_bytes(np.zeros(int(RATE * 13))), dict(side='B', channel_id=1, channel_name='测试B'))
        self.assertLessEqual(monitor.snapshot()['pending_seconds'], 12.01)
        monitor.clear()
        cleared = monitor.snapshot()
        self.assertEqual(cleared['events'], [])
        self.assertEqual(cleared['event_count'], 0)
        self.assertEqual(cleared['pending_seconds'], 0)

    def test_clear_discards_pending_burst(self):
        monitor = SignalMonitor()
        monitor.feed(pcm_bytes(dtmf_samples('7')), dict(side='A', channel_id=0, channel_name='测试A'))
        self.assertGreater(monitor.snapshot()['pending_seconds'], 0)
        monitor.clear()
        self.assertEqual(monitor.snapshot()['pending_seconds'], 0)
        self.assertFalse(monitor.finish())

    def test_full_queue_drop_keeps_busy_count_accurate(self):
        class StalledMonitor(SignalMonitor):
            def _run(self):
                time.sleep(3600)

        monitor = StalledMonitor()
        pcm = pcm_bytes(dtmf_samples('5'))
        for _ in range(monitor._queue.maxsize + 1):
            monitor.feed(pcm, dict(side='A', channel_id=0, channel_name='测试A'))
            self.assertTrue(monitor.finish())
        self.assertEqual(monitor.snapshot()['analyzing'], monitor._queue.maxsize)
        monitor.clear()
        self.assertEqual(monitor.snapshot()['analyzing'], 0)

    def test_history_is_limited(self):
        monitor = SignalMonitor()
        for _ in range(100):
            with monitor._lock:
                monitor._events.appendleft(dict(kind='dtmf', id=str(_), source={}))
        self.assertEqual(len(monitor.snapshot()['events']), 24)


if __name__ == '__main__':
    unittest.main()
