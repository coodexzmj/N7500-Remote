"""HT 云端房间：协议工具与接口测试（不连接官方服务器）。"""
import asyncio
import contextlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import ClientSession, CookieJar, WSMsgType
from aiohttp.test_utils import TestServer

import htcloud
from app import create_app


class FakeTailscale:
    async def status(self, force=False):
        return {'installed': False, 'running': False, 'online': False, 'hostname': 'n1',
                'ips': [], 'serve_enabled': False, 'backend_state': 'Stopped',
                'state_label': '未安装', 'login_pending': False}

    async def start_login(self):
        return await self.status()

    async def ensure_serve(self, force=False):
        return await self.status()

    async def close(self):
        pass


class FakeChat:
    error = ''

    def __init__(self, on_message=None, channel_id=0):
        self.on_message = on_message
        self.channel_id = channel_id
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeAccount:
    """替代真实的 HT 账号：只验证接口编排，不访问 rpc.benshikj.com。"""

    instances = []
    # 类体在导入时求值，此时 htcloud.HtAccount 还是真类；测试里它会被替换成 FakeAccount
    _real_remember_text = staticmethod(htcloud.HtAccount.remember_text)
    _real_store_voice_clip = staticmethod(htcloud.HtAccount.store_voice_clip)
    _real_voice_clip = staticmethod(htcloud.HtAccount.voice_clip)

    def __init__(self, username):
        self.username = username
        self.uid = 0
        self.display_name = username
        self.rooms = {}
        self.active = 0
        self.channel = None
        self.chat = None
        self.sent_chat = []
        self.logged_in = False
        self.channel_names = {100234: '演示房间', 200345: '第二个房间'}
        self.text_history = {}
        self.voice_clips = {}
        self.voice_clip_bytes = 0
        self._clip_lock = threading.Lock()
        FakeAccount.instances.append(self)

    def remember_text(self, channel_id, row):
        return self._real_remember_text(self, channel_id, row)

    def store_voice_clip(self, channel_id, wav):
        return self._real_store_voice_clip(self, channel_id, wav)

    def voice_clip(self, vid):
        return self._real_voice_clip(self, vid)

    async def login(self, password):
        if password != 'secret':
            raise htcloud.HtCloudError('账号或密码不正确')
        self.uid = 12345
        self.display_name = '测试台'
        self.logged_in = True
        return self.uid, self.display_name

    async def channels(self, query=None):
        return [{'id': 100234, 'name': '演示房间', 'mine': True, 'passcode': False, 'users': 3}]

    def open_chat(self, on_message, channel_id=0):
        self.close_chat()
        self.chat = FakeChat(on_message, channel_id)
        return self.chat

    def close_chat(self):
        if self.chat is not None:
            self.chat.stop()
            self.chat = None

    def send_chat(self, text, channel_id):
        self.sent_chat.append((text, channel_id))

    def close(self):
        self.close_chat()
        self.rooms.clear()
        self.logged_in = False


class FakeRoom:
    def __init__(self, account, channel_id, channel_name, passcode=0, on_audio=None, on_level=None):
        self.account = account
        self.channel_id = int(channel_id)
        self.channel_name = channel_name
        self.passcode = passcode
        self.is_owner = True
        self.bit_rates = 32000
        self.members = [{'uid': 12345, 'name': '测试台', 'owner': True, 'admin': False, 'self': True}]
        self.uplink = []
        self.muted = False
        self.unread = 0
        self.messages = []
        self.last_at = 0.0
        self.last_text = ''
        self.last_from = ''
        self.active = False
        self.closed = False

    def set_active(self, value):
        self.active = bool(value)

    def touch(self, row):
        self.last_at = float(row.get('at') or 0)
        self.last_text = str(row.get('text') or '')
        self.last_from = str(row.get('name') or '')
        self.messages.append(row)
        del self.messages[:-120]

    async def join(self):
        return {'id': self.channel_id, 'name': self.channel_name, 'members': self.members,
                'owner': True, 'bit_rates': self.bit_rates}

    async def refresh_members(self):
        return self.members

    def push_uplink(self, pcm):
        self.uplink.append(pcm)

    def _stop_transmission(self):
        pass

    async def close(self):
        self.closed = True


class ProtocolTests(unittest.TestCase):
    def test_rtp_roundtrip_keeps_nbss(self):
        extension = htcloud.nbss_extension({'Uid': 42, 'From': 'BR4AA'})
        packet = htcloud.rtp_packet(7, 160, 99, b'\x01\x02\x03', extension)
        self.assertEqual(htcloud.rtp_payload(packet), b'\x01\x02\x03')
        self.assertEqual(htcloud.nbss_from_packet(packet), {'Uid': 42, 'From': 'BR4AA'})
        self.assertEqual(packet[1] & 0x7F, 96)

    def test_heartbeat_matches_official_shape(self):
        packet = htcloud.heartbeat_packet(9)
        self.assertEqual(packet[0], 0)
        import msgpack
        self.assertEqual(msgpack.unpackb(packet[1:], raw=False), {'I': 58, 'U': 9, 'V': 0})

    def test_control_extension_is_type_three(self):
        self.assertEqual(htcloud.control_extension(1).hex(), '0003000100000001')

    def test_uid_from_jwt_reads_uid_claim(self):
        import base64
        payload = base64.urlsafe_b64encode(json.dumps({'uid': 777}).encode()).decode().rstrip('=')
        self.assertEqual(htcloud.uid_from_jwt('x.' + payload + '.y'), 777)
        self.assertEqual(htcloud.uid_from_jwt('not-a-token'), 0)


class RoomApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = Path(self.tmp.name) / '.env'
        env.write_text(
            'PORT=8081\nGATEWAY_TOKEN=' + 'g' * 32 + '\nCONTROL_TOKEN=' + 'c' * 32 + '\n'
            'TX_ENABLED=false\nSECURE_COOKIE=false\nLAN_URL=http://127.0.0.1:8081\n'
            'DATA_DIR=' + self.tmp.name + '\n', encoding='utf-8', newline='\n')
        self.app = create_app(self.tmp.name, 'g' * 32, 'c' * 32, True, False,
                              env_file=env, tailscale_manager=FakeTailscale(),
                              lan_url='http://127.0.0.1:8081')
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.client = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.origin = str(self.server.make_url('/')).rstrip('/')
        self.headers = {'Origin': self.origin}
        self._real_account, self._real_room = htcloud.HtAccount, htcloud.HtRoom
        htcloud.HtAccount, htcloud.HtRoom = FakeAccount, FakeRoom
        FakeAccount.instances = []

    async def asyncTearDown(self):
        htcloud.HtAccount, htcloud.HtRoom = self._real_account, self._real_room
        await self.client.close()
        await self.server.close()
        self.tmp.cleanup()

    async def login(self):
        response = await self.client.post(self.server.make_url('/login'), headers=self.headers,
                                          json={'token': 'c' * 32})
        self.assertEqual(response.status, 200)

    async def ht_login(self):
        await self.login()
        response = await self.client.post(self.server.make_url('/api/htroom/login'),
                                          headers=self.headers,
                                          json={'username': 'BI4BYF', 'password': 'secret',
                                                'remember': True})
        self.assertEqual(response.status, 200)
        return await response.json()

    async def join(self, channel_id, name=''):
        return await self.client.post(self.server.make_url('/api/htroom/join'), headers=self.headers,
                                      json={'channel_id': channel_id, 'passcode': 0,
                                            'channel_name': name})

    async def state(self):
        return await (await self.client.get(self.server.make_url('/api/htroom/state'))).json()

    @property
    def account(self):
        return FakeAccount.instances[-1]

    async def incoming(self, target, text, uid=777, name='BG1ABC', at=None):
        """模拟服务器推来一条房间文本。"""
        self.account.chat.on_message({'uid': uid, 'name': name, 'text': text, 'target': target,
                                      'at': at or 1700000000.0, 'self': False})
        await asyncio.sleep(0.05)

    # ---- 基础 -----------------------------------------------------------
    async def test_state_requires_login(self):
        response = await self.client.get(self.server.make_url('/api/htroom/state'))
        self.assertEqual(response.status, 401)

    async def test_state_before_ht_login(self):
        await self.login()
        data = await self.state()
        self.assertTrue(data['available'])
        self.assertFalse(data['login']['logged_in'])
        self.assertFalse(data['room']['joined'])
        self.assertEqual(data['rooms'], [])

    async def test_join_without_ht_login_is_rejected(self):
        await self.login()
        response = await self.join(100234)
        self.assertEqual(response.status, 401)

    async def test_bad_password_is_reported(self):
        await self.login()
        response = await self.client.post(self.server.make_url('/api/htroom/login'),
                                          headers=self.headers,
                                          json={'username': 'BI4BYF', 'password': 'wrong'})
        self.assertEqual(response.status, 401)
        self.assertIn('密码', await response.text())

    async def test_login_lists_rooms_and_remembers_username(self):
        data = await self.ht_login()
        self.assertTrue(data['login']['logged_in'])
        self.assertEqual(data['login']['uid'], 12345)
        self.assertEqual(data['channels'][0]['id'], 100234)
        remembered = json.loads((Path(self.tmp.name) / 'htroom.json').read_text(encoding='utf-8'))
        self.assertEqual(remembered['username'], 'BI4BYF')
        self.assertNotIn('secret', json.dumps(remembered))
        self.assertIsNotNone(self.account.chat, '登录后应立刻订阅文本流（多房间共用）')

    # ---- 多房间 ---------------------------------------------------------
    async def test_join_two_rooms_keeps_both(self):
        await self.ht_login()
        first = await (await self.join(100234, '演示房间')).json()
        self.assertEqual([r['id'] for r in first['rooms']], [100234])
        self.assertEqual(first['active'], 100234)
        self.assertTrue(first['room']['joined'])

        second = await (await self.join(200345, '第二个房间')).json()
        self.assertEqual(sorted(r['id'] for r in second['rooms']), [100234, 200345])
        self.assertEqual(second['active'], 200345)
        self.assertTrue(next(r for r in second['rooms'] if r['id'] == 200345)['active'])
        self.assertIn(100234, self.account.rooms, '进新房间不应退出旧房间')
        self.assertEqual(len(self.account.rooms), 2)

        # 再次 join 已加入的房间 = 切过去，不重复建连
        again = await (await self.join(100234)).json()
        self.assertEqual(again['active'], 100234)
        self.assertEqual(len(self.account.rooms), 2)
        self.assertEqual(len(FakeAccount.instances), 1)

    async def test_unread_counts_only_for_background_rooms(self):
        await self.ht_login()
        await self.join(100234)
        await self.join(200345)
        await self.incoming(200345, '当前房间的消息')
        rows = {r['id']: r for r in (await self.state())['rooms']}
        self.assertEqual(rows[200345]['unread'], 0, '正在看的房间不计未读')

        await self.incoming(100234, '后台房间的消息')
        await self.incoming(100234, '后台第二条')
        rows = {r['id']: r for r in (await self.state())['rooms']}
        self.assertEqual(rows[100234]['unread'], 2)
        self.assertEqual(rows[100234]['last_text'], '后台第二条')
        self.assertEqual(rows[100234]['last_from'], 'BG1ABC')

        # 切过去：未读清零、消息带回来
        data = await (await self.client.post(self.server.make_url('/api/htroom/active'),
                                             headers=self.headers,
                                             json={'channel_id': 100234})).json()
        self.assertEqual(data['active'], 100234)
        self.assertEqual([m['text'] for m in data['chat']['messages']],
                         ['后台房间的消息', '后台第二条'])
        self.assertEqual(next(r for r in data['rooms'] if r['id'] == 100234)['unread'], 0)

        # 回到列表（active=0）：之后消息重新计未读
        data = await (await self.client.post(self.server.make_url('/api/htroom/active'),
                                             headers=self.headers, json={'channel_id': 0})).json()
        self.assertEqual(data['active'], 0)
        await self.incoming(100234, '回到列表后')
        rows = {r['id']: r for r in (await self.state())['rooms']}
        self.assertEqual(rows[100234]['unread'], 1)

    async def test_muted_room_does_not_accumulate_unread(self):
        await self.ht_login()
        await self.join(100234)
        await self.join(200345)
        data = await (await self.client.post(self.server.make_url('/api/htroom/mute'),
                                             headers=self.headers,
                                             json={'channel_id': 100234, 'muted': True})).json()
        self.assertTrue(next(r for r in data['rooms'] if r['id'] == 100234)['muted'])
        await self.incoming(100234, '静音房间里的消息')
        rows = {r['id']: r for r in (await self.state())['rooms']}
        self.assertEqual(rows[100234]['unread'], 0)
        self.assertEqual(rows[100234]['last_text'], '静音房间里的消息', '静音也要更新预览')

        remembered = json.loads((Path(self.tmp.name) / 'htroom.json').read_text(encoding='utf-8'))
        self.assertEqual(remembered['muted'], [100234])

        # 重新进同一个房间时静音状态保持
        await self.client.post(self.server.make_url('/api/htroom/leave'), headers=self.headers,
                               json={'channel_id': 100234})
        again = await (await self.join(100234)).json()
        self.assertTrue(next(r for r in again['rooms'] if r['id'] == 100234)['muted'])

        data = await (await self.client.post(self.server.make_url('/api/htroom/mute'),
                                             headers=self.headers,
                                             json={'channel_id': 100234})).json()
        self.assertFalse(next(r for r in data['rooms'] if r['id'] == 100234)['muted'])

    async def test_leave_one_room_keeps_others(self):
        await self.ht_login()
        await self.join(100234)
        await self.join(200345)
        response = await self.client.post(self.server.make_url('/api/htroom/leave'),
                                          headers=self.headers, json={'channel_id': 200345})
        data = await response.json()
        self.assertEqual([r['id'] for r in data['rooms']], [100234])
        self.assertEqual(data['active'], 0, '退出当前房间后回到列表')
        self.assertEqual(list(self.account.rooms), [100234])

        data = await (await self.client.post(self.server.make_url('/api/htroom/leave'),
                                             headers=self.headers,
                                             json={'channel_id': 100234})).json()
        self.assertEqual(data['rooms'], [])
        self.assertIsNotNone(self.account.chat, '全部退房后文本流仍保留，便于再进房')

    async def test_members_and_chat_target_background_room(self):
        await self.ht_login()
        await self.join(100234)
        await self.join(200345)
        response = await self.client.get(self.server.make_url('/api/htroom/members?channel_id=100234'))
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['channel_id'], 100234)

        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'channel_id': 100234, 'text': '发到一号房间'})
        self.assertEqual(response.status, 200)
        self.assertEqual(self.account.sent_chat[-1], ('发到一号房间', 100234))
        room = self.account.rooms[100234]
        self.assertEqual(room.messages[-1]['text'], '发到一号房间')
        self.assertEqual(room.unread, 0, '自己发的不计未读')

        # 默认发到当前房间
        await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                               json={'text': '默认房间'})
        self.assertEqual(self.account.sent_chat[-1], ('默认房间', 200345))

    async def test_chat_history_is_per_room(self):
        await self.ht_login()
        await self.join(100234)
        await self.incoming(100234, '一号消息')
        await self.join(200345)
        data = await (await self.client.post(self.server.make_url('/api/htroom/active'),
                                             headers=self.headers,
                                             json={'channel_id': 100234})).json()
        self.assertEqual([m['text'] for m in data['chat']['messages']], ['一号消息'])
        data = await (await self.client.post(self.server.make_url('/api/htroom/active'),
                                             headers=self.headers,
                                             json={'channel_id': 200345})).json()
        self.assertEqual(data['chat']['messages'], [])

        # 未加入的房间不能发，也不能激活
        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'channel_id': 999, 'text': 'x'})
        self.assertEqual(response.status, 400)
        response = await self.client.post(self.server.make_url('/api/htroom/active'), headers=self.headers,
                                          json={'channel_id': 999})
        self.assertEqual(response.status, 400)

    async def test_chat_posts_message_and_keeps_history(self):
        await self.ht_login()
        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'text': '还没进房间'})
        self.assertEqual(response.status, 400)

        await self.join(100234)
        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'text': '  你好，房间  '})
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertEqual(data['message']['text'], '你好，房间')
        self.assertTrue(data['message']['self'])
        self.assertEqual(self.account.sent_chat, [('你好，房间', 100234)])

        state = await self.state()
        self.assertEqual([m['text'] for m in state['chat']['messages']], ['你好，房间'])
        self.assertTrue(state['chat']['ready'])

        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'text': '   '})
        self.assertEqual(response.status, 400)

    async def test_room_socket_pushes_to_active_room(self):
        await self.ht_login()
        await self.join(100234)
        await self.join(200345)
        ws = await self.client.ws_connect(self.server.make_url('/htroom'), headers=self.headers)
        try:
            message = await asyncio.wait_for(ws.receive(), 5)
            self.assertEqual(message.type, WSMsgType.TEXT)
            data = json.loads(message.data)
            self.assertEqual(data['type'], 'room_ready')
            self.assertTrue(data['room']['joined'])
            self.assertTrue(data['ptt'])
            await ws.send_bytes(bytes(320))
            await asyncio.sleep(0.05)
            self.assertTrue(self.account.rooms[200345].uplink, '上行帧应交给当前房间')
            self.assertFalse(self.account.rooms[100234].uplink, '后台房间不应收到上行')

            await ws.send_str(json.dumps({'type': 'chat', 'channel_id': 100234, 'text': 'WS 发到后台房'}))
            await asyncio.sleep(0.1)
            self.assertEqual(self.account.sent_chat[-1], ('WS 发到后台房', 100234))
        finally:
            await ws.close()


    async def test_summary_exposes_voice_packet_counters(self):
        """现场排障：房间摘要要带收/发/解码计数，才能区分「没人讲话」和「链路没通」。"""
        await self.ht_login()
        await self.join(100234)
        for name in ('rx_packets', 'rx_bytes', 'tx_packets', 'decoded_frames'):
            self.assertIn('self.' + name, Path(htcloud.__file__).read_text(encoding='utf-8'), name)
        rows = {r['id']: r for r in (await self.state())['rooms']}
        self.assertEqual(rows[100234]['rx_packets'], 0)
        self.assertEqual(rows[100234]['tx_packets'], 0)
        data = await (await self.client.get(self.server.make_url('/api/htroom/state'),
                                           headers=self.headers)).json()
        self.assertEqual(data['room']['decoded_frames'], 0)

    # ---- 文本缓存：没加入房间也要留住消息 ---------------------------------
    async def test_text_for_unjoined_room_is_backfilled_on_join(self):
        """现场问题：IM 流是账号级的，未加入房间的正文会被丢掉，进房后聊天窗口一片空白。"""
        await self.ht_login()
        await self.incoming(300456, '路人甲的消息')
        self.assertEqual((await self.state())['rooms'], [], '还没加入就不该出现在房间列表')
        self.assertEqual([r['text'] for r in self.account.text_history[300456]], ['路人甲的消息'])

        data = await (await self.join(300456)).json()
        self.assertEqual([m['text'] for m in data['chat']['messages']], ['路人甲的消息'],
                         '进房应把之前收到的历史补回来')
        self.assertEqual(data['room']['last_text'], '路人甲的消息')
        self.assertEqual(data['room']['unread'], 0, '刚进房不应显示未读')

    async def test_text_history_caps_per_room(self):
        await self.ht_login()
        for index in range(70):
            await self.incoming(100234, '第 %d 条' % index, at=1700000000.0 + index)
        self.assertEqual(len(self.account.text_history[100234]), 60)
        self.assertEqual(self.account.text_history[100234][-1]['text'], '第 69 条')

    async def test_join_seeds_history_even_when_room_created_later(self):
        """先收消息、后进房（房间对象还不存在）也要能补；重复进房不重复补。"""
        await self.ht_login()
        await self.incoming(100234, 'A')
        await self.incoming(100234, 'B')
        first = await (await self.join(100234)).json()
        self.assertEqual([m['text'] for m in first['chat']['messages']], ['A', 'B'])
        second = await (await self.join(100234)).json()   # 已在房间里：只切换
        self.assertEqual([m['text'] for m in second['chat']['messages']], ['A', 'B'])

    # ---- 语音气泡回放 ---------------------------------------------------
    async def test_voice_clip_endpoint_serves_wav(self):
        await self.ht_login()
        await self.join(100234)
        wav = htcloud.wav_bytes(b'\x01\x00' * 1600)
        vid = self.account.store_voice_clip(100234, wav)
        self.assertTrue(vid)
        response = await self.client.get(self.server.make_url('/api/htroom/voice/' + vid))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Content-Type'], 'audio/wav')
        self.assertEqual(await response.read(), wav)
        missing = await self.client.get(self.server.make_url('/api/htroom/voice/nope'))
        self.assertEqual(missing.status, 404)

    async def test_voice_clip_requires_login(self):
        await self.ht_login()
        vid = self.account.store_voice_clip(100234, htcloud.wav_bytes(b'\x00\x00' * 3200))
        self.client.cookie_jar.clear()
        response = await self.client.get(self.server.make_url('/api/htroom/voice/' + vid))
        self.assertEqual(response.status, 401)



class RoomTailTests(unittest.TestCase):
    """松开 PTT 的收尾：不能直接断流，否则对端用 PLC 把最后一句拖成尾音。"""

    def make_room(self, last_sample=8000):
        import types
        account = types.SimpleNamespace(uid=42, display_name='BR4AA')
        room = htcloud.HtRoom(account, 100234, '演示房间')
        room._last_sample = last_sample
        return room

    def test_tail_pcm_fades_out_then_silence(self):
        room = self.make_room(8000)
        pcm = room._tail_pcm()
        frames = len(pcm) // (htcloud.TAIL_FADE_SAMPLES * 2)
        self.assertEqual(frames, 1 + htcloud.TAIL_SILENCE_FRAMES)
        first = int.from_bytes(pcm[:2], 'little', signed=True)
        self.assertEqual(first, 8000, '淡出起点应是最后发送的样本，避免爆音')
        fade_end = int.from_bytes(pcm[htcloud.TAIL_FADE_SAMPLES * 2 - 2:
                                      htcloud.TAIL_FADE_SAMPLES * 2], 'little', signed=True)
        self.assertEqual(fade_end, 0, '淡出结束应到 0')
        self.assertEqual(set(pcm[htcloud.TAIL_FADE_SAMPLES * 2:]), {0}, '后面全是真静音')

    def test_tail_pcm_is_all_zero_when_user_stopped_at_silence(self):
        room = self.make_room(0)
        self.assertEqual(set(room._tail_pcm()), {0})

    def test_stop_transmission_flushes_fade_before_control_packet(self):
        room = self.make_room()
        sent = []
        room._send_packet = lambda payload, extension=None: sent.append((payload, extension))
        room._encode = lambda pcm: [b'dummy']
        room.tx_active = True
        room._stop_transmission()
        self.assertTrue(room._stop_flush, '应收起尾而不是立刻断流')
        self.assertEqual(sent, [], '控制包必须等收尾帧发完再发')

        room._finish_transmission()
        self.assertFalse(room._stop_flush)
        self.assertFalse(room.tx_active)
        self.assertEqual(len(sent), 1 + htcloud.TAIL_SILENCE_FRAMES + 1)   # 4 帧收尾 + 控制包
        self.assertTrue(all(payload == b'dummy' for payload, _ in sent[:-1]))
        self.assertEqual(sent[-1][0], b'', '最后才是控制包')
        self.assertEqual(sent[-1][1], htcloud.control_extension(1))

    def test_stop_without_transmission_sends_nothing(self):
        room = self.make_room()
        sent = []
        room._send_packet = lambda payload, extension=None: sent.append(payload)
        room._stop_transmission()
        self.assertFalse(room._stop_flush)
        self.assertEqual(sent, [], '没在发射就不要补尾音')


class RoomVoiceBubbleTests(unittest.TestCase):
    """房间语音没有消息帧：按静默切段，聚合成一条语音气泡才留得下来。"""

    def make_room(self, uid=42):
        import types
        account = types.SimpleNamespace(uid=uid, display_name='BR4AA')
        return htcloud.HtRoom(account, 100234, '演示房间')

    def make_replay_room(self, uid=42):
        account = htcloud.HtAccount('BR4AA')
        account.uid = uid
        account.display_name = 'BR4AA'
        return htcloud.HtRoom(account, 100234, '演示房间'), account

    def test_wav_header_matches_pcm(self):
        pcm = b'\x01\x00' * 640                  # 20 ms @ 32 kHz
        wav = htcloud.wav_bytes(pcm)
        self.assertEqual(len(wav), 44 + len(pcm))
        self.assertEqual(wav[:4], b'RIFF')
        self.assertEqual(wav[8:12], b'WAVE')
        import struct
        channels, rate, byte_rate, align, bits = struct.unpack('<HIIHH', wav[22:36])
        self.assertEqual((channels, rate, byte_rate, align, bits), (1, 32000, 64000, 2, 16))
        self.assertEqual(struct.unpack('<I', wav[40:44])[0], len(pcm))
        self.assertEqual(wav[44:], pcm)

    def test_voice_bubble_carries_replayable_wav(self):
        room, account = self.make_replay_room()
        pcm = b'\x10\x00' * 640                  # 20 ms @ 32 kHz
        for _ in range(5):
            room._track_voice('BG5XYZ', 9, 120)
            room._append_voice_pcm(pcm)
        row = room._close_voice()
        self.assertIn('voice_id', row)
        clip = account.voice_clip(row['voice_id'])
        self.assertIsNotNone(clip)
        self.assertEqual(clip['channel_id'], 100234)
        self.assertEqual(clip['wav'][:4], b'RIFF')
        self.assertEqual(len(clip['wav']), 44 + len(pcm) * 5)

    def test_voice_bubble_without_audio_has_no_voice_id(self):
        room, account = self.make_replay_room()
        for _ in range(5):
            room._track_voice('BG5XYZ', 9, 120)   # 后台房间不解码，没有 PCM
        row = room._close_voice()
        self.assertNotIn('voice_id', row, '没录到音频的气泡不该伪装成可回放')
        self.assertEqual(account.voice_clips, {})

    def test_own_uplink_bubble_is_replayable(self):
        room, account = self.make_replay_room()
        room.push_uplink(b'\x01\x00' * 16000)     # 0.5 s @ 32 kHz
        row = room._flush_own_voice()
        self.assertTrue(row['self'])
        self.assertIn('voice_id', row)
        clip = account.voice_clip(row['voice_id'])
        self.assertIsNotNone(clip)
        self.assertEqual(len(clip['wav']) - 44, 32000)

    def test_trimming_clips_removes_stale_bubble_links(self):
        account = htcloud.HtAccount('BR4AA')
        account.uid = 42
        old = account.store_voice_clip(100234, htcloud.wav_bytes(b'\x00\x00' * 100))
        account.remember_text(100234, {'kind': 'voice', 'voice_id': old, 'seconds': 1.0, 'at': 1})
        with mock.patch.object(htcloud, 'VOICE_CLIP_MAX_COUNT', 1):
            new = account.store_voice_clip(100234, htcloud.wav_bytes(b'\x00\x00' * 100))
        self.assertIsNone(account.voice_clip(old))
        self.assertIsNotNone(account.voice_clip(new))
        self.assertNotIn('voice_id', account.text_history[100234][0])

    def test_segment_becomes_voice_bubble(self):
        room = self.make_room()
        for _ in range(50):                      # 50 包 × 20 ms = 1 s
            room._track_voice('BR4AA', 7, 120)
        row = room._close_voice()
        self.assertEqual(row['kind'], 'voice')
        self.assertAlmostEqual(row['seconds'], 1.0, places=1)
        self.assertEqual(row['name'], 'BR4AA')
        self.assertEqual(row['channel_id'], 100234)
        self.assertFalse(row['self'], '别人说话不该标成自己')

    def test_short_noise_is_not_a_bubble(self):
        room = self.make_room()
        for _ in range(htcloud.VOICE_MIN_PACKETS - 1):
            room._track_voice('BR4AA', 7, 120)
        self.assertIsNone(room._close_voice(), '按键咔嗒声不该留成气泡')
        self.assertEqual(room.voice_packets, 0)

    def test_changing_speaker_closes_previous_segment(self):
        room = self.make_room()
        for _ in range(40):
            room._track_voice('BR4AA', 7, 120)
        room._track_voice('BG5XYZ', 9, 120)      # 换人：上一段当场结算
        self.assertEqual(room.voice_sender, 'BG5XYZ')
        self.assertEqual(room.voice_packets, 1)
        self.assertEqual(room.voice_uid, 9)

    def test_own_uplink_makes_self_bubble(self):
        room = self.make_room(uid=42)
        room.tx_voice_bytes = htcloud.UPLINK_BYTES_PER_SECOND * 2   # 按住 2 秒
        row = room._flush_own_voice()
        self.assertTrue(row['self'])
        self.assertAlmostEqual(row['seconds'], 2.0, places=1)
        self.assertEqual(room.tx_voice_bytes, 0, '结算后要清零，下一轮重新累计')

    def test_too_short_uplink_is_ignored(self):
        room = self.make_room()
        room.tx_voice_bytes = htcloud.UPLINK_BYTES_PER_SECOND // 10   # 0.1 s
        self.assertIsNone(room._flush_own_voice(), '轻碰一下麦克风不该生成气泡')

    def test_echo_of_own_voice_is_not_duplicated(self):
        room = self.make_room(uid=42)
        room.tx_voice_bytes = htcloud.UPLINK_BYTES_PER_SECOND * 2
        self.assertIsNotNone(room._flush_own_voice())
        for _ in range(100):                     # 服务端把我们自己的音频回灌回来
            room._track_voice('BR4AA', 42, 120)
        self.assertIsNone(room._close_voice(), '自己的上行不能变成第二条气泡')

    def test_voice_preview_in_room_list(self):
        room = self.make_room()
        room.touch({'kind': 'voice', 'seconds': 2.5, 'name': 'BR4AA', 'at': 100})
        self.assertEqual(room.last_text, '[语音] 2.5″')
        room.touch({'text': '收到', 'name': 'BR4AA', 'at': 101})
        self.assertEqual(room.last_text, '收到')


if __name__ == '__main__':
    unittest.main()
