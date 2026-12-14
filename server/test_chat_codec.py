import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import htcloud


class ChatCodecTests(unittest.TestCase):
    def test_roundtrip_keeps_callsign_and_chinese_text(self):
        raw = htcloud.encode_bss('BI4BYF', '你好，房间！73')
        self.assertEqual(raw[0], 0x01)
        decoded = htcloud.decode_bss(raw)
        self.assertEqual(decoded['callsign'], 'BI4BYF')
        self.assertEqual(decoded['text'], '你好，房间！73')

    def test_matches_official_field_layout(self):
        raw = htcloud.encode_bss('BG1ABC', 'hi')
        self.assertEqual(raw[1], 7)      # len('BG1ABC') + 1
        self.assertEqual(raw[2], 0x20)   # 呼号字段
        self.assertEqual(raw[9], 3)      # len('hi') + 1
        self.assertEqual(raw[10], 0x24)  # 正文字段
        self.assertEqual(raw[11:], b'hi')

    def test_long_text_is_trimmed_to_field_limit(self):
        raw = htcloud.encode_bss('BG1ABC', '中' * 200)
        decoded = htcloud.decode_bss(raw)
        self.assertLessEqual(len(decoded['text'].encode('utf-8')), 254)
        self.assertTrue(decoded['text'].startswith('中中中'))
        # 不能切出半个 UTF-8 字符
        decoded['text'].encode('utf-8')

    def test_garbage_returns_empty(self):
        self.assertEqual(htcloud.decode_bss(b''), {})
        self.assertEqual(htcloud.decode_bss(b'\x00\x01'), {})
        partial = htcloud.decode_bss(b'\x01\xff\x01\x02\x00')
        self.assertEqual((partial.get('callsign'), partial.get('text')), ('', ''))

    def test_empty_text_packet_has_only_callsign(self):
        raw = htcloud.encode_bss('BG1ABC', '')
        decoded = htcloud.decode_bss(raw)
        self.assertEqual(decoded['callsign'], 'BG1ABC')
        self.assertEqual(decoded['text'], '')

    def test_consume_echo_is_single_shot(self):
        account = htcloud.HtAccount('tester')
        account._recent_text['hi'] = __import__('time').time()
        self.assertTrue(account.consume_echo('hi'))
        self.assertFalse(account.consume_echo('hi'))

    def test_consume_echo_expires(self):
        account = htcloud.HtAccount('tester')
        account._recent_text['old'] = __import__('time').time() - 30
        self.assertFalse(account.consume_echo('old'))


if __name__ == '__main__':
    unittest.main()
