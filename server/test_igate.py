"""IGATE tests: TNC2 framing, config safety, de-dup and throttling."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from igate import IgateClient, tnc2_frame, DEFAULT_SERVER, DEFAULT_PORT


PACKET = dict(source='N1ABC-9', destination='APRS', path=['WIDE1-1'],
              info='!3150.00N/12130.00E>N7500 test',
              raw='deadbeef', kind='APRS')


class IgateTests(unittest.TestCase):
    def test_tnc2_frame_rebuilds_header_path_and_qar(self):
        frame = tnc2_frame(PACKET, via='N1IG-10')
        self.assertEqual(frame, 'N1ABC-9>APRS,WIDE1-1,qAR,N1IG-10:!3150.00N/12130.00E>N7500 test')

    def test_tnc2_frame_without_via_keeps_original_path(self):
        frame = tnc2_frame(PACKET)
        self.assertEqual(frame, 'N1ABC-9>APRS,WIDE1-1:!3150.00N/12130.00E>N7500 test')

    def test_tnc2_frame_rejects_incomplete_packet(self):
        self.assertEqual(tnc2_frame({}), '')
        self.assertEqual(tnc2_frame(dict(source='A', destination='B')), '')

    def test_default_config_is_disabled_and_unconfigured(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = IgateClient(tmp)
            status = client.status()
            self.assertFalse(status['enabled'])
            self.assertFalse(status['configured'])
            self.assertEqual(status['server'], DEFAULT_SERVER)
            self.assertEqual(status['port'], DEFAULT_PORT)
            self.assertNotIn('passcode', status)

    def test_configure_persists_and_masks_passcode(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = IgateClient(tmp)
            status = client.configure(dict(enabled=True, callsign='n1ig-10',
                                           passcode='12345', server='aprs.example.org',
                                           port=14580, filter='m/50'))
            self.assertTrue(status['enabled'])
            self.assertTrue(status['configured'])
            self.assertEqual(status['callsign'], 'N1IG-10')
            self.assertNotIn('passcode', status)
            reloaded = IgateClient(tmp)
            self.assertEqual(reloaded.config['callsign'], 'N1IG-10')
            self.assertEqual(reloaded.config['passcode'], '12345')
            self.assertTrue(reloaded.config['enabled'])

    def test_config_rejects_bad_passcode_and_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = IgateClient(tmp)
            with self.assertRaises(ValueError):
                client.configure(dict(passcode='abc'))
            with self.assertRaises(ValueError):
                client.configure(dict(port=70000))
            with self.assertRaises(ValueError):
                client.configure(dict(enabled='yes'))

    def test_submit_ignored_when_disabled_or_unconfigured(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = IgateClient(tmp)
            self.assertFalse(client.submit(dict(kind='aprs', data=PACKET)))
            client.configure(dict(callsign='N1IG-10'))
            self.assertFalse(client.submit(dict(kind='aprs', data=PACKET)))

    def test_submit_dedups_and_queues(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = IgateClient(tmp)
            client.configure(dict(enabled=True, callsign='N1IG-10', passcode='12345'))
            event = dict(kind='aprs', data=PACKET)
            self.assertTrue(client.submit(event))
            self.assertFalse(client.submit(event))
            self.assertEqual(client.status()['queued'], 1)

    def test_submit_rate_limits_distinct_packets(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = IgateClient(tmp)
            client.configure(dict(enabled=True, callsign='N1IG-10', passcode='12345'))
            base = dict(PACKET)
            base['raw'] = 'aa'
            self.assertTrue(client.submit(dict(kind='aprs', data=base)))
            base = dict(PACKET)
            base['raw'] = 'bb'
            self.assertTrue(client.submit(dict(kind='aprs', data=base)))
            self.assertEqual(client.status()['queued'], 2)

    def test_signal_monitor_forwards_only_aprs_events_to_hook(self):
        from signal_monitor import SignalMonitor
        seen = []
        events = [dict(kind='aprs', data=PACKET), dict(kind='dtmf', data={})]
        monitor = SignalMonitor(analyzer=lambda pcm, src, rate: events,
                                on_event=lambda event: seen.append(event))
        monitor.feed(b'\x00' * 64, 'rx')
        monitor.finish()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with monitor._lock:
                if monitor._events:
                    break
            time.sleep(0.01)
        time.sleep(0.05)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]['kind'], 'aprs')


if __name__ == '__main__':
    unittest.main()
