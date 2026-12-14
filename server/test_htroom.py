"""HT 云端房间：协议工具与接口测试（不连接官方服务器）。"""
import asyncio
import contextlib
import json
import tempfile
import unittest
from pathlib import Path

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

    def __init__(self, username):
        self.username = username
        self.uid = 0
        self.display_name = username
        self.room = None
        self.channel = None
        self.chat = None
        self.chat_log = []
        self.sent_chat = []
        self.logged_in = False
        FakeAccount.instances.append(self)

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

    async def test_state_requires_login(self):
        response = await self.client.get(self.server.make_url('/api/htroom/state'))
        self.assertEqual(response.status, 401)

    async def test_state_before_ht_login(self):
        await self.login()
        response = await self.client.get(self.server.make_url('/api/htroom/state'))
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['available'])
        self.assertFalse(data['login']['logged_in'])
        self.assertFalse(data['room']['joined'])

    async def test_join_without_ht_login_is_rejected(self):
        await self.login()
        response = await self.client.post(self.server.make_url('/api/htroom/join'),
                                          headers=self.headers, json={'channel_id': 100234})
        self.assertEqual(response.status, 401)

    async def test_bad_password_is_reported(self):
        await self.login()
        response = await self.client.post(self.server.make_url('/api/htroom/login'),
                                          headers=self.headers,
                                          json={'username': 'BI4BYF', 'password': 'wrong'})
        self.assertEqual(response.status, 401)
        self.assertIn('密码', await response.text())

    async def test_login_lists_rooms_and_remembers_username(self):
        await self.login()
        response = await self.client.post(self.server.make_url('/api/htroom/login'),
                                          headers=self.headers,
                                          json={'username': 'BI4BYF', 'password': 'secret', 'remember': True})
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['login']['logged_in'])
        self.assertEqual(data['login']['uid'], 12345)
        self.assertEqual(data['channels'][0]['id'], 100234)
        remembered = json.loads((Path(self.tmp.name) / 'htroom.json').read_text(encoding='utf-8'))
        self.assertEqual(remembered['username'], 'BI4BYF')
        self.assertNotIn('secret', json.dumps(remembered))

    async def test_join_and_leave_room(self):
        await self.login()
        await self.client.post(self.server.make_url('/api/htroom/login'), headers=self.headers,
                               json={'username': 'BI4BYF', 'password': 'secret'})
        response = await self.client.post(self.server.make_url('/api/htroom/join'), headers=self.headers,
                                          json={'channel_id': 100234, 'passcode': 0, 'channel_name': '演示房间'})
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['room']['joined'])
        self.assertEqual(data['room']['members'][0]['name'], '测试台')
        remembered = json.loads((Path(self.tmp.name) / 'htroom.json').read_text(encoding='utf-8'))
        self.assertEqual(remembered['channel_id'], 100234)
        self.assertEqual(remembered['channel_name'], '演示房间')

        response = await self.client.post(self.server.make_url('/api/htroom/leave'), headers=self.headers, json={})
        self.assertEqual(response.status, 200)
        self.assertFalse((await response.json())['room']['joined'])

    async def test_chat_posts_message_and_keeps_history(self):
        await self.login()
        await self.client.post(self.server.make_url('/api/htroom/login'), headers=self.headers,
                               json={'username': 'BI4BYF', 'password': 'secret'})
        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'text': '还没进房间'})
        self.assertEqual(response.status, 400)

        await self.client.post(self.server.make_url('/api/htroom/join'), headers=self.headers,
                               json={'channel_id': 100234, 'passcode': 0, 'channel_name': '演示房间'})
        account = htcloud.HtAccount.instances[-1]
        self.assertIsNotNone(account.chat, '进房后应订阅房间文本')

        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'text': '  你好，房间  '})
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertEqual(data['message']['text'], '你好，房间')
        self.assertTrue(data['message']['self'])
        self.assertEqual(account.sent_chat, [('你好，房间', 100234)])

        state = await (await self.client.get(self.server.make_url('/api/htroom/state'))).json()
        self.assertEqual([m['text'] for m in state['chat']['messages']], ['你好，房间'])
        self.assertTrue(state['chat']['ready'])

        response = await self.client.post(self.server.make_url('/api/htroom/chat'), headers=self.headers,
                                          json={'text': '   '})
        self.assertEqual(response.status, 400)

        await self.client.post(self.server.make_url('/api/htroom/leave'), headers=self.headers, json={})
        self.assertIsNone(account.chat, '退出房间应停止文本订阅')

    async def test_room_socket_reports_ready(self):
        await self.login()
        await self.client.post(self.server.make_url('/api/htroom/login'), headers=self.headers,
                               json={'username': 'BI4BYF', 'password': 'secret'})
        await self.client.post(self.server.make_url('/api/htroom/join'), headers=self.headers,
                               json={'channel_id': 100234, 'passcode': 0, 'channel_name': '演示房间'})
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
            room = htcloud.HtAccount.instances[-1].room
            self.assertTrue(room.uplink, '上行 μ-law 帧应转成 32 kHz PCM 交给房间')
        finally:
            await ws.close()


if __name__ == '__main__':
    unittest.main()
