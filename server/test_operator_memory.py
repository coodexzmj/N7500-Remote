"""设置记忆（网关重连后恢复上次操作状态）；不需要真电台。"""
import json
import tempfile
import unittest
from pathlib import Path

from app import Radio


def make_radio(directory):
    radio = Radio(directory, tx_enabled=False)
    radio.ready = True
    radio.info = {'channel_count': 10}
    radio.settings = {'squelch_level': 3, 'dual_watch': False, 'channel_a': 0,
                      'channel_b': 1, 'selected_vfo': 1, 'scan': False}
    return radio


class OperatorMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_remember_writes_state_and_survives_restart(self):
        radio = make_radio(self.dir)
        radio.settings.update(dual_watch=True, channel_a=2, channel_b=3,
                              selected_vfo=2, squelch_level=9)
        radio.remember_operator()

        path = Path(self.dir) / 'operator_state.json'
        self.assertTrue(path.exists())
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['squelch'], 9)
        self.assertEqual(saved['channel_a'], 2)
        self.assertEqual(saved['channel_b'], 3)
        self.assertEqual(saved['selected_vfo'], 2)
        self.assertTrue(saved['dual_watch'])
        self.assertTrue(saved['restore'])
        self.assertIsInstance(saved['saved'], int)

        # 服务端重启后（新实例）仍能读到同样的记忆
        again = Radio(self.dir)
        self.assertEqual(again.operator['channel_a'], 2)
        self.assertTrue(again.operator['dual_watch'])

    def test_remember_skips_when_radio_not_ready(self):
        radio = make_radio(self.dir)
        radio.ready = False
        radio.remember_operator()
        self.assertFalse((Path(self.dir) / 'operator_state.json').exists())

    def test_operator_restore_switch_is_persisted(self):
        radio = make_radio(self.dir)
        radio.remember_operator()
        radio.set_operator_restore(False)
        self.assertFalse(Radio(self.dir).operator['restore'])

    async def test_restore_replays_saved_state(self):
        radio = make_radio(self.dir)
        radio.operator = {'version': 1, 'restore': True, 'squelch': 9,
                          'dual_watch': True, 'channel_a': 2, 'channel_b': 3,
                          'selected_vfo': 2, 'single_watch_side': 'A',
                          'aprs_watch': False, 'recording': True}
        calls = []

        async def set_squelch(level):
            calls.append(('squelch', level))
            radio.settings['squelch_level'] = level

        async def set_dual_watch(enabled):
            calls.append(('dual_watch', enabled))
            radio.settings['dual_watch'] = enabled

        async def set_watch_channel(side, channel_id):
            calls.append(('watch', side, channel_id))
            radio.settings['channel_' + side.lower()] = channel_id

        async def select_tx_vfo(vfo):
            calls.append(('vfo', vfo))
            radio.settings['selected_vfo'] = 1 if vfo == 'A' else 2

        async def select_single_watch(side):
            calls.append(('single', side))
            radio.single_watch_side = side

        async def set_aprs_watch(enabled):
            calls.append(('aprs', enabled))
            radio.aprs_watch = enabled

        radio.set_squelch = set_squelch
        radio.set_dual_watch = set_dual_watch
        radio.set_watch_channel = set_watch_channel
        radio.select_tx_vfo = select_tx_vfo
        radio.select_single_watch = select_single_watch
        radio.set_aprs_watch = set_aprs_watch

        applied = await radio.restore_operator()
        self.assertEqual(calls, [('squelch', 9), ('dual_watch', True),
                                 ('watch', 'A', 2), ('watch', 'B', 3), ('vfo', 'B')])
        self.assertEqual(applied, ['禁噪', '双守候', 'A 路信道', 'B 路信道', 'PTT VFO'])
        self.assertEqual(radio.settings['channel_a'], 2)
        self.assertEqual(radio.settings['selected_vfo'], 2)

    async def test_restore_switched_off_does_nothing(self):
        radio = make_radio(self.dir)
        radio.operator = {'version': 1, 'restore': False, 'squelch': 9}
        calls = []

        async def set_squelch(level):
            calls.append(level)

        radio.set_squelch = set_squelch
        self.assertEqual(await radio.restore_operator(), [])
        self.assertEqual(calls, [])

    async def test_restore_skips_channels_the_radio_does_not_have(self):
        radio = make_radio(self.dir)
        radio.operator = {'version': 1, 'restore': True, 'dual_watch': False,
                          'channel_a': 99, 'channel_b': -1,
                          'single_watch_side': 'A', 'recording': True}
        calls = []

        async def set_watch_channel(side, channel_id):
            calls.append((side, channel_id))

        radio.set_watch_channel = set_watch_channel
        self.assertEqual(await radio.restore_operator(), [])
        self.assertEqual(calls, [])

    async def test_restore_keeps_going_when_one_step_fails(self):
        radio = make_radio(self.dir)
        radio.operator = {'version': 1, 'restore': True, 'squelch': 9,
                          'channel_a': 2, 'single_watch_side': 'A', 'recording': True}
        calls = []

        async def set_squelch(level):
            raise RuntimeError('电台未确认设置写入')

        async def set_watch_channel(side, channel_id):
            calls.append((side, channel_id))

        radio.set_squelch = set_squelch
        radio.set_watch_channel = set_watch_channel
        applied = await radio.restore_operator()
        self.assertEqual(applied, ['A 路信道'])
        self.assertEqual(calls, [('A', 2)])

    async def test_restore_brings_recording_back(self):
        radio = make_radio(self.dir)
        radio.operator = {'version': 1, 'restore': True, 'recording': False}
        await radio.restore_operator()
        self.assertFalse(radio.recording)


class OperatorSummaryTests(unittest.TestCase):
    def test_summary_reads_like_a_sentence(self):
        with tempfile.TemporaryDirectory() as tmp:
            radio = make_radio(tmp)
            radio.operator = {'version': 1, 'restore': True, 'dual_watch': True,
                              'channel_a': 0, 'channel_b': 1, 'squelch': 9,
                              'selected_vfo': 2, 'aprs_watch': False, 'recording': True}
            self.assertEqual(radio.operator_summary(), '双守候 · A1/B2 · 禁噪9 · PTT VFO B')

    def test_summary_empty_without_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(make_radio(tmp).operator_summary(), '')


if __name__ == '__main__':
    unittest.main()
