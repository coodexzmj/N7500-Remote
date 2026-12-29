"""Built-in TNC AX.25/APRS framing tests (HtStation-compatible)."""
import asyncio
import tempfile
import unittest

from app import Radio
from tnc import (TncReassembler, decode_fragment, encode_fragment,
                 encode_ax25_ui, frame_to_aprs_event, split_tnc_frame)


def data_rxd(fragment: bytes) -> bytes:
    return bytes([2]) + fragment


class TncTests(unittest.TestCase):
    def test_single_fragment_roundtrip(self):
        payload = encode_fragment(b'hello', 0, True, 11)
        frag = decode_fragment(data_rxd(payload))
        self.assertEqual(frag, dict(final=True, fragment_id=0, data=b'hello', channel_id=11))
        frame = TncReassembler().feed(frag)
        self.assertEqual(frame['data'], b'hello')
        self.assertEqual(frame['channel_id'], 11)

    def test_multi_fragment_reassembly(self):
        frame = b'\xaa' * 120
        fragments = split_tnc_frame(frame, channel_id=31)
        self.assertEqual(len(fragments), 3)
        rx = TncReassembler()
        out = None
        for i, payload in enumerate(fragments):
            self.assertEqual(payload[0] & 0x3F, i)
            self.assertEqual(bool(payload[0] & 0x80), i == 2)
            self.assertEqual(payload[-1], 31)
            out = rx.feed(decode_fragment(data_rxd(payload)))
            self.assertEqual(out is not None, i == 2)
        self.assertEqual(out['data'], frame)
        self.assertEqual(out['fragments'], 3)
        # Reassemble fresh from all fragments
        rx = TncReassembler()
        for payload in fragments:
            out = rx.feed(decode_fragment(data_rxd(payload)))
        self.assertEqual(out['data'], frame)
        self.assertEqual(out['fragments'], 3)

    def test_out_of_order_fragment_resets(self):
        rx = TncReassembler()
        self.assertIsNone(rx.feed(decode_fragment(data_rxd(encode_fragment(b'a', 0, False)))))
        self.assertIsNone(rx.feed(decode_fragment(data_rxd(encode_fragment(b'b', 2, True)))))
        self.assertEqual(rx.feed(decode_fragment(data_rxd(encode_fragment(b'c', 0, True))))['data'], b'c')

    def test_invalid_body(self):
        self.assertIsNone(decode_fragment(b'\x01\x80abc'))
        self.assertIsNone(decode_fragment(b'\x02\xc0'))
        self.assertIsNone(decode_fragment(b''))

    def test_ax25_ui_position_and_message(self):
        pos = encode_ax25_ui('BG6UAZ-10', 'APN000', '!3045.12N/11418.34E-Test beacon')
        event = frame_to_aprs_event(pos, channel_id=11)
        self.assertIsNotNone(event)
        self.assertEqual(event['kind'], 'aprs')
        self.assertEqual(event['data']['source'], 'BG6UAZ-10')
        self.assertEqual(event['data']['destination'], 'APN000')
        self.assertEqual(event['channel_id'], 11)
        self.assertEqual(event['via'], '电台内置 TNC')
        self.assertAlmostEqual(event['data']['position']['latitude'], 30 + 45.12 / 60, places=4)
        self.assertAlmostEqual(event['data']['position']['longitude'], 114 + 18.34 / 60, places=4)

        msg = encode_ax25_ui('BI4BYF', 'APRS', ':BG6UAZ   :Hello from N1{001')
        event = frame_to_aprs_event(msg)
        self.assertEqual(event['data']['kind'], 'APRS 消息')
        self.assertEqual(event['data']['message_target'], 'BG6UAZ')
        self.assertEqual(event['data']['message'], 'Hello from N1{001')

    def test_split_and_frame_to_event(self):
        frame = encode_ax25_ui('BI4BYF', 'APN000', '!3045.12N/11418.34E-' + 'A' * 120)
        rx = TncReassembler()
        out = None
        for payload in split_tnc_frame(frame, channel_id=11):
            out = rx.feed(decode_fragment(data_rxd(payload)))
        self.assertEqual(out['data'], frame)
        event = frame_to_aprs_event(out['data'], out['channel_id'])
        self.assertEqual(event['data']['source'], 'BI4BYF')
        self.assertEqual(event['data']['info'], '!3045.12N/11418.34E-' + 'A' * 120)


class RadioTncIntegrationTests(unittest.TestCase):
    def test_data_rxd_feeds_aprs_event_stream(self):
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            radio = Radio(tmp, on_event=seen.append)
            frame = encode_ax25_ui('BG6UAZ-10', 'APN000', '!3045.12N/11418.34E-From radio TNC')
            for payload in split_tnc_frame(frame, channel_id=11):
                radio._on_tnc_data(bytes([2]) + payload)
            events = radio.signal_monitor.snapshot()['events']
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]['data']['source'], 'BG6UAZ-10')
            self.assertEqual(events[0]['source_label'], '电台内置 TNC')
            self.assertEqual(events[0]['channel_id'], 11)
            self.assertEqual(len(seen), 1)
            self.assertEqual(radio.tnc_frames, 1)

    def test_send_tnc_frame_uses_ht_send_data_fragments(self):
        with tempfile.TemporaryDirectory() as tmp:
            radio = Radio(tmp)
            radio.status = {'is_in_tx': False, 'is_in_rx': False}
            calls = []

            async def fake_rpc(command, body=b''):
                calls.append((command, body))
                return b'\x00'

            radio.rpc = fake_rpc
            frame = encode_ax25_ui('BI4BYF', 'APRS', ':BG6UAZ   :Hi' + 'x' * 80)
            asyncio.run(radio.send_tnc_frame(frame, 11))
            self.assertTrue(calls)
            self.assertTrue(all(cmd == 31 for cmd, _ in calls))
            parts = []
            for i, (_, body) in enumerate(calls):
                frag = decode_fragment(bytes([2]) + body)
                self.assertEqual(frag['fragment_id'], i)
                self.assertEqual(frag['final'], i == len(calls) - 1)
                self.assertEqual(frag['channel_id'], 11)
                parts.append(frag['data'])
            self.assertEqual(b''.join(parts), frame)


class RadioAprsWatchTests(unittest.TestCase):
    def test_enable_aprs_watch_from_single_watch_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            radio = Radio(tmp)
            radio.ready = True
            radio.status = {'is_in_tx': False}
            radio.info = {'channel_count': 32}
            radio.channels = {
                4: dict(id=4, name='HOME', rx=145.325, tx=145.325, empty=False),
                2: dict(id=2, name='APRS', rx=144.64, tx=144.64, empty=False),
            }
            raw = bytearray(16)
            raw[0] = (4 << 4) | 4  # channel_a=4, channel_b=4, selected_vfo=0
            state = {'raw': bytes(raw)}

            async def fake_rpc(command, body=b''):
                if command == 10:
                    return state['raw']
                if command == 11:
                    state['raw'] = bytes(body)
                    return b'\x00'
                if command == 20:
                    return b'\x00\x00'
                raise AssertionError(command)

            radio.rpc = fake_rpc
            asyncio.run(radio.set_aprs_watch(True))
            self.assertTrue(radio.aprs_watch)
            self.assertEqual(radio.aprs_channel, 2)
            self.assertEqual(radio.settings['dual_watch'], True)
            self.assertEqual(radio.settings['channel_b'], 2)
            self.assertEqual(radio.settings['selected_vfo'], 1)
            asyncio.run(radio.set_aprs_watch(False))
            self.assertFalse(radio.aprs_watch)
            self.assertEqual(radio.settings['channel_b'], 4)


if __name__ == '__main__':
    unittest.main()
