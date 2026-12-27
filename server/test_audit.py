"""账号访问记录（IP / 登录时长 / 操作内容）测试；不需要真电台，也不会发射。"""
import json
import tempfile
import unittest
from pathlib import Path

from aiohttp import ClientSession, CookieJar, WSMsgType
from aiohttp.test_utils import TestServer

from app import create_app
from audit import AuditLog, clean_ip, short_ua


class AuditLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_clean_ip_and_user_agent(self):
        self.assertEqual(clean_ip('::ffff:223.166.107.126'), '223.166.107.126')
        self.assertEqual(clean_ip('2408:820c:8fad::1, 100.64.0.1'), '2408:820c:8fad::1')
        self.assertIn('Chrome', short_ua('Mozilla/5.0 (Windows NT 10.0) Chrome/120.0 Safari/537.36'))
        self.assertIn('Windows', short_ua('Mozilla/5.0 (Windows NT 10.0) Chrome/120.0 Safari/537.36'))
        self.assertIn('微信', short_ua('Mozilla/5.0 (iPhone) MicroMessenger/8.0'))
        self.assertEqual(short_ua(''), '未知设备')

    def test_session_events_duration_and_reload(self):
        audit = AuditLog(self.tmp.name)
        sid = audit.open_session('laocunzhang', '223.166.107.126',
                                 'Mozilla/5.0 (iPhone) Version/17 Safari/604.1')
        audit.log('laocunzhang', 'login', '用户名密码登录', sid=sid)
        audit.log('laocunzhang', 'ptt_start', '开始发射（第 5 信道）', sid=sid)
        audit.log('laocunzhang', 'ptt_stop', '结束发射，时长 8 秒', sid=sid)
        audit.close_session(sid, 'logout')

        record = audit.user_record('laocunzhang')
        self.assertEqual(len(record['sessions']), 1)
        session = record['sessions'][0]
        self.assertEqual(session['ip'], '223.166.107.126')
        self.assertIn('Safari', session['ua'])
        self.assertIn('iPhone', session['ua'])
        self.assertFalse(session['online'])
        self.assertEqual(session['reason'], 'logout')
        self.assertEqual(session['event_count'], 3)
        self.assertEqual([event['a'] for event in session['events']],
                         ['login', 'ptt_start', 'ptt_stop'])
        self.assertGreaterEqual(session['duration'], 0)

        reopened = AuditLog(self.tmp.name)
        again = reopened.user_record('laocunzhang')['sessions'][0]
        self.assertEqual(again['id'], sid)
        self.assertEqual(again['logout_at'], session['logout_at'])
        self.assertEqual(again['event_count'], 3)

    def test_online_duration_failed_attempts_and_compaction(self):
        audit = AuditLog(self.tmp.name)
        sid = audit.open_session('laocunzhang', '2408:820c:8fad::1', 'iPhone Safari')
        login_at = audit.sessions[sid]['login_at']
        active = audit.user_record('laocunzhang', active_sids=[sid], now=login_at + 125)
        online = active['sessions'][0]
        self.assertTrue(online['online'])
        self.assertEqual(online['duration'], 125)
        self.assertIsNone(online['logout_at'])

        audit.log('laocunzhang', 'login_fail', '用户名或密码不正确，或账号已停用', ip='203.0.113.9')
        record = audit.user_record('laocunzhang', active_sids=[sid], now=login_at + 125)
        self.assertEqual(record['failed'][0]['ip'], '203.0.113.9')

        audit._compact()
        reopened = AuditLog(self.tmp.name)
        self.assertEqual(reopened.sessions[sid]['ip'], '2408:820c:8fad::1')
        self.assertEqual(len(reopened.user_record('laocunzhang')['failed']), 1)

    def test_stale_session_closes_at_last_activity(self):
        audit = AuditLog(self.tmp.name)
        sid = audit.open_session('guest', '198.51.100.7', 'Android Chrome')
        audit.sessions[sid]['login_at'] -= 3600
        audit.sessions[sid]['last_at'] = audit.sessions[sid]['login_at'] + 90
        record = audit.user_record('guest', active_sids=(), now=audit.sessions[sid]['login_at'] + 7200)
        session = record['sessions'][0]
        self.assertFalse(session['online'])
        self.assertEqual(session['duration'], 90)
        self.assertEqual(session['reason'], 'interrupted')

    def test_trim_limits_sessions_and_events(self):
        audit = AuditLog(self.tmp.name, max_sessions=2, max_events=3)
        for index in range(3):
            sid = audit.open_session(f'u{index}', '198.51.100.1', '')
            for number in range(2):
                audit.log(f'u{index}', 'select', f'第 {number+1} 次操作', sid=sid)
        self.assertEqual(len(audit.sessions), 2)
        self.assertLessEqual(len(audit.events), 3)
        self.assertEqual(set(audit.user_record('u0')['sessions']), set())


class FakeTailscale:
    async def status(self, force=False):
        return {'installed': True, 'running': True, 'online': True, 'hostname': 'n7500-n1',
                'ips': ['100.95.34.43'], 'login_url': '', 'serve_enabled': True,
                'backend_state': 'Running', 'state_label': '运行中', 'login_pending': False}

    async def start_login(self):
        return await self.status()

    async def ensure_serve(self, force=False):
        return await self.status()

    async def close(self):
        pass


class AuditHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env_path = Path(self.tmp.name) / '.env'
        self.env_path.write_text(
            'PORT=8081\n' + 'GATEWAY_TOKEN=' + 'g' * 32 + '\n' + 'CONTROL_TOKEN=' + 'c' * 32 + '\n'
            'TX_ENABLED=false\nSECURE_COOKIE=false\nDATA_DIR=' + self.tmp.name + '\n',
            encoding='utf-8', newline='\n')
        self.app = create_app(self.tmp.name, 'g' * 32, 'c' * 32, False, False,
                              env_file=self.env_path, tailscale_manager=FakeTailscale(),
                              lan_url='http://127.0.0.1:8081')
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.origin = str(self.server.make_url('/')).rstrip('/')
        self.headers = {'Origin': self.origin}
        self.owner = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.addCleanup(self.owner.close)

    async def asyncTearDown(self):
        await self.server.close()

    async def url(self, path):
        return self.server.make_url(path)

    async def test_admin_sees_ip_duration_and_operations(self):
        login = await self.owner.post(await self.url('/login'),
                                      headers={**self.headers, 'X-Forwarded-For': '223.166.107.126',
                                               'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36'},
                                      json={'token': 'c' * 32})
        self.assertEqual(login.status, 200)
        created = await self.owner.post(await self.url('/api/users'), headers=self.headers,
                                        json={'username': 'laocunzhang', 'password': 'guest123',
                                              'ptt': True, 'settings': True})
        self.assertEqual(created.status, 200)

        guest = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.addCleanup(guest.close)
        await guest.post(await self.url('/login'),
                         headers={**self.headers, 'X-Forwarded-For': '2408:820c:8fad:9401::1',
                                  'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Version/17 Safari/604.1'},
                         json={'username': 'laocunzhang', 'password': 'guest123'})
        ws = await guest.ws_connect(await self.url('/control'),
                                    headers={**self.headers, 'X-Forwarded-For': '2408:820c:8fad:9401::1'})
        await ws.send_json({'type': 'record', 'enabled': False})
        for _ in range(4):
            message = await ws.receive(timeout=3)
            if (message.type == WSMsgType.TEXT
                    and json.loads(message.data).get('type') == 'status'
                    and json.loads(message.data).get('recording') is False):
                break

        # 普通账号、未登录账号都看不到访问记录
        response = await guest.get(await self.url('/api/users/laocunzhang/audit'), headers=self.headers)
        self.assertEqual(response.status, 403)
        anonymous = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.addCleanup(anonymous.close)
        response = await anonymous.get(await self.url('/api/users/laocunzhang/audit'), headers=self.headers)
        self.assertEqual(response.status, 401)

        # 一次失败登录也要留下来源 IP
        await anonymous.post(await self.url('/login'),
                             headers={**self.headers, 'X-Forwarded-For': '203.0.113.50'},
                             json={'username': 'laocunzhang', 'password': 'wrong-pass'})
        await ws.close()
        await guest.post(await self.url('/logout'), headers=self.headers)

        response = await self.owner.get(await self.url('/api/users/laocunzhang/audit'), headers=self.headers)
        self.assertEqual(response.status, 200)
        record = await response.json()
        session = record['sessions'][0]
        self.assertEqual(session['ip'], '2408:820c:8fad:9401::1')
        self.assertIn('Safari', session['ua'])
        self.assertFalse(session['online'])
        self.assertEqual(session['reason'], 'logout')
        self.assertGreaterEqual(session['duration'], 0)
        details = [event['d'] for event in session['events']]
        self.assertTrue(any('用户名密码登录' in detail for detail in details), details)
        self.assertTrue(any(detail == '关闭录音' for detail in details), details)
        self.assertEqual(record['failed'][0]['ip'], '203.0.113.50')

        response = await self.owner.get(await self.url('/api/users/nobody/audit'), headers=self.headers)
        self.assertEqual(response.status, 404)

        # 管理员自己的会话也记录了登录方式与 IP
        owner_record = await (await self.owner.get(await self.url('/api/users/admin/audit'),
                                                   headers=self.headers)).json()
        self.assertEqual(owner_record['sessions'][0]['ip'], '223.166.107.126')
        self.assertTrue(owner_record['sessions'][0]['online'])
        self.assertIn('控制密钥登录', owner_record['sessions'][0]['events'][0]['d'])


if __name__ == '__main__':
    unittest.main()
