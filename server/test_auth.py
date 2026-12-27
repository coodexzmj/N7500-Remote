"""账号、密码与权限测试；不需要真电台，也不会发射。"""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp import ClientSession, CookieJar, WSMsgType
from aiohttp.test_utils import TestServer

from app import create_app
from auth import (UserStore, Sessions, hash_password, check_password, valid_name,
                  valid_password, permissions_of, MAX_SESSIONS_PER_USER, SessionLimitReached,
                  SESSION_TTL, session_ttl_options)


class FakeTailscale:
    def __init__(self):
        self.online = True

    async def status(self, force=False):
        return {'installed': True, 'running': True, 'online': self.online,
                'backend_state': 'Running', 'state_label': '运行中',
                'login_url': '', 'serve_enabled': True, 'login_pending': False}

    async def start_login(self):
        return await self.status()

    async def ensure_serve(self, force=False):
        return await self.status()

    async def close(self):
        pass


class PasswordTests(unittest.TestCase):
    def test_hash_roundtrip_and_rejection(self):
        record = hash_password('opensesame')
        self.assertNotIn('opensesame', json.dumps(record))
        self.assertTrue(check_password('opensesame', record))
        self.assertFalse(check_password('opensesamf', record))
        self.assertFalse(check_password('opensesame', {'salt': 'zz', 'hash': 'zz', 'iterations': 1}))

    def test_name_and_password_rules(self):
        self.assertTrue(valid_name('张三的电台'))
        self.assertTrue(valid_name('guest_01'))
        self.assertFalse(valid_name('a'))
        self.assertFalse(valid_name('has space'))
        self.assertTrue(valid_password('123456'))
        self.assertFalse(valid_password('12345'))
        self.assertFalse(valid_password(' 123456 '))
        self.assertFalse(valid_password('x' * 65))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_owner_bootstrap_is_idempotent(self):
        store = UserStore(self.tmp.name)
        self.assertTrue(store.ensure_owner('admin', 'c' * 32))
        self.assertFalse(store.ensure_owner('admin', 'another'))
        reopened = UserStore(self.tmp.name)
        self.assertEqual(reopened.owner()['name'], 'admin')
        self.assertTrue(reopened.check('admin', 'c' * 32))

    def test_permissions_and_owner_protection(self):
        store = UserStore(self.tmp.name)
        store.ensure_owner('admin', 'c' * 32)
        store.create('guest', 'guest123', ptt=False, settings=False)
        self.assertEqual(store.authenticate('guest', 'guest123')['name'], 'guest')
        self.assertIsNone(store.authenticate('guest', 'wrong-pass'))
        updated = store.update('guest', ptt=True)
        self.assertEqual(updated['perms'], {'ptt': True, 'settings': False})
        with self.assertRaises(ValueError):
            store.update('admin', ptt=False)
        with self.assertRaises(ValueError):
            store.delete('admin')
        with self.assertRaises(ValueError):
            store.create('guest', 'another1', ptt=True, settings=True)

    def test_password_change_invalidates_old_password(self):
        store = UserStore(self.tmp.name)
        store.ensure_owner('admin', 'c' * 32)
        store.create('guest', 'guest123', ptt=True, settings=False)
        store.update('guest', password='newsecret')
        self.assertIsNone(store.authenticate('guest', 'guest123'))
        self.assertIsNotNone(store.authenticate('guest', 'newsecret'))
        self.assertNotIn('newsecret', (Path(self.tmp.name) / 'users.json').read_text(encoding='utf-8'))

    def test_disabled_user_cannot_authenticate(self):
        store = UserStore(self.tmp.name)
        store.ensure_owner('admin', 'c' * 32)
        store.create('guest', 'guest123', ptt=True, settings=True)
        store.update('guest', disabled=True)
        self.assertIsNone(store.authenticate('guest', 'guest123'))
        self.assertEqual(store.listing()[1]['disabled'], True)

    def test_session_timeout_options_and_validation(self):
        self.assertEqual(session_ttl_options(), [300] + [12 * 3600 * n for n in range(1, 15)])
        store = UserStore(self.tmp.name)
        store.ensure_owner('admin', 'c' * 32)
        created = store.create('guest', 'guest123', ptt=True, settings=False)
        self.assertEqual(created['session_timeout'], SESSION_TTL)
        self.assertEqual(store.update('guest', session_timeout=300)['session_timeout'], 300)
        self.assertEqual(store.update('guest', session_timeout=86400)['session_timeout'], 86400)
        for bad in (0, 299, 301, 10 * 3600, 8 * 24 * 3600, -300, '300', True):
            with self.assertRaises(ValueError):
                store.update('guest', session_timeout=bad)
        with self.assertRaises(ValueError):
            store.create('other', 'guest123', ptt=True, settings=False, session_timeout=3600)
        listed = {user['name']: user for user in store.listing()}
        self.assertEqual(listed['guest']['session_timeout'], 86400)
        self.assertEqual(listed['admin']['session_timeout'], SESSION_TTL)


class SessionTests(unittest.TestCase):
    def test_sessions_expire_and_close_per_user(self):
        sessions = Sessions()
        alice = {'name': 'alice', 'role': 'user', 'ptt': True, 'settings': False}
        bob = {'name': 'bob', 'role': 'owner', 'ptt': False, 'settings': False}
        first = sessions.open(alice)
        second = sessions.open(alice)
        other = sessions.open(bob)
        self.assertEqual(sessions.get(first)['user'], 'alice')
        self.assertEqual(permissions_of(sessions.get(other)), {'ptt': True, 'settings': True})
        sessions.close_user('alice')
        self.assertIsNone(sessions.get(first))
        self.assertIsNone(sessions.get(second))
        self.assertIsNotNone(sessions.get(other))
        sessions.close_others(other)
        self.assertIsNotNone(sessions.get(other))
        sessions.records[other]['expires'] = 0
        self.assertIsNone(sessions.get(other))

    def test_sessions_are_capped_per_user(self):
        sessions = Sessions()
        alice = {'name': 'alice', 'role': 'user', 'ptt': True, 'settings': False}
        bob = {'name': 'bob', 'role': 'user', 'ptt': False, 'settings': False}
        tokens = [sessions.open(alice) for _ in range(MAX_SESSIONS_PER_USER)]
        self.assertEqual(MAX_SESSIONS_PER_USER, 5)
        self.assertEqual(sessions.count_user('alice'), 5)
        self.assertFalse(sessions.has_room('alice'))
        self.assertIsNone(sessions.evict_oldest('bob'))
        # 名额已满时挤出最早登录的会话，新登录总能成功
        evicted = sessions.evict_oldest('alice')
        self.assertEqual(evicted['user'], 'alice')
        self.assertIsNone(sessions.get(tokens[0]))
        self.assertTrue(sessions.has_room('alice'))
        self.assertIsNotNone(sessions.open(alice))
        # 再次回到 5 台满员状态
        self.assertEqual(sessions.count_user('alice'), MAX_SESSIONS_PER_USER)
        # 其他账号不受影响
        self.assertIsNotNone(sessions.open(bob))
        # 过期会话不占名额
        for record in sessions.records.values():
            if record['user'] == 'alice':
                record['expires'] = 0
        self.assertTrue(sessions.has_room('alice'))
        self.assertIsNotNone(sessions.open(alice))

    def test_apply_ttl_shortens_active_sessions_only(self):
        sessions = Sessions()
        alice = {'name': 'alice', 'role': 'user', 'ptt': True, 'settings': False}
        bob = {'name': 'bob', 'role': 'user', 'ptt': False, 'settings': False}
        short = sessions.open(alice, ttl=300)
        long = sessions.open(alice, ttl=SESSION_TTL)
        other = sessions.open(bob, ttl=SESSION_TTL)
        now = time.monotonic()
        self.assertEqual(sessions.apply_ttl('alice', 300), 1)
        now = time.monotonic()
        self.assertLessEqual(sessions.records[long]['expires'], now + 300)
        self.assertLessEqual(sessions.records[short]['expires'], now + 300)
        self.assertGreater(sessions.records[other]['expires'], now + 3600)
        # 延长设置不会延长已经登录的会话
        self.assertEqual(sessions.apply_ttl('alice', 86400), 0)
        self.assertLessEqual(sessions.records[long]['expires'], now + 300)


class AuthHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env_path = Path(self.tmp.name) / '.env'
        self.env_path.write_text(
            'PORT=8081\n'
            'GATEWAY_TOKEN=' + 'g' * 32 + '\n'
            'CONTROL_TOKEN=' + 'c' * 32 + '\n'
            'TX_ENABLED=false\n'
            'SECURE_COOKIE=false\n'
            'DATA_DIR=' + self.tmp.name + '\n', encoding='utf-8', newline='\n')
        self.app = create_app(self.tmp.name, 'g' * 32, 'c' * 32, True, False,
                              env_file=self.env_path, tailscale_manager=FakeTailscale(),
                              lan_url='http://127.0.0.1:8081')
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.client = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.origin = str(self.server.make_url('/')).rstrip('/')
        self.headers = {'Origin': self.origin}

    async def asyncTearDown(self):
        await self.client.close()
        await self.server.close()

    async def url(self, path):
        return self.server.make_url(path)

    async def login(self, username='admin', password='c' * 32):
        return await self.client.post(await self.url('/login'), headers=self.headers,
                                      json={'username': username, 'password': password})

    async def owner(self):
        response = await self.login()
        self.assertEqual(response.status, 200)

    async def add_user(self, name, password, ptt, settings):
        response = await self.client.post(await self.url('/api/users'), headers=self.headers,
                                          json={'username': name, 'password': password,
                                                'ptt': ptt, 'settings': settings})
        self.assertEqual(response.status, 200, await response.text())
        return (await response.json())['user']

    async def test_owner_bootstrap_uses_control_token(self):
        response = await self.client.get(await self.url('/api/me'))
        self.assertEqual(response.status, 401)
        self.assertEqual((await self.login('admin', 'wrong-key')).status, 401)
        await self.owner()
        me = await (await self.client.get(await self.url('/api/me'))).json()
        self.assertEqual(me['role'], 'owner')
        self.assertEqual(me['perms'], {'ptt': True, 'settings': True})

    async def test_legacy_token_login_still_opens_owner(self):
        response = await self.client.post(await self.url('/login'), headers=self.headers,
                                          json={'token': 'c' * 32})
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['role'], 'owner')

    async def test_user_lists_with_flags_and_login_returns_permissions(self):
        await self.owner()
        await self.add_user('guest', 'guest123', ptt=False, settings=True)
        listing = await (await self.client.get(await self.url('/api/users'))).json()
        names = {u['name']: u for u in listing['users']}
        self.assertEqual(names['guest']['perms'], {'ptt': False, 'settings': True})
        await self.client.post(await self.url('/logout'), headers=self.headers)
        response = await self.login('guest', 'guest123')
        self.assertEqual(response.status, 200)
        body = await response.json()
        self.assertEqual(body['username'], 'guest')
        self.assertEqual(body['perms'], {'ptt': False, 'settings': True})

    async def test_guest_cannot_manage_users(self):
        await self.owner()
        await self.add_user('guest', 'guest123', ptt=True, settings=True)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        self.assertEqual((await self.login('guest', 'guest123')).status, 200)
        self.assertEqual((await self.client.get(await self.url('/api/users'))).status, 403)
        response = await self.client.post(await self.url('/api/users'), headers=self.headers,
                                          json={'username': 'sneaky', 'password': 'sneaky1', 'ptt': True})
        self.assertEqual(response.status, 403)

    async def test_owner_account_cannot_be_deleted_or_demoted(self):
        await self.owner()
        response = await self.client.delete(await self.url('/api/users/admin'), headers=self.headers)
        self.assertEqual(response.status, 400)
        response = await self.client.patch(await self.url('/api/users/admin'), headers=self.headers,
                                           json={'ptt': False})
        self.assertEqual(response.status, 400)

    async def test_disabled_user_loses_session(self):
        await self.owner()
        await self.add_user('guest', 'guest123', ptt=True, settings=True)
        guest = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.addCleanup(guest.close)
        await guest.post(await self.url('/login'), headers=self.headers,
                         json={'username': 'guest', 'password': 'guest123'})
        self.assertEqual((await guest.get(await self.url('/api/me'))).status, 200)
        response = await self.client.patch(await self.url('/api/users/guest'), headers=self.headers,
                                           json={'disabled': True})
        self.assertEqual(response.status, 200)
        self.assertEqual((await guest.get(await self.url('/api/me'))).status, 401)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        self.assertEqual((await self.login('guest', 'guest123')).status, 401)

    async def test_password_change_needs_current_password(self):
        await self.owner()
        await self.add_user('guest', 'guest123', ptt=True, settings=True)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        await self.login('guest', 'guest123')
        wrong = await self.client.post(await self.url('/api/password'), headers=self.headers,
                                       json={'current': 'nope-nope', 'password': 'brandnew1'})
        self.assertEqual(wrong.status, 401)
        ok = await self.client.post(await self.url('/api/password'), headers=self.headers,
                                    json={'current': 'guest123', 'password': 'brandnew1'})
        self.assertEqual(ok.status, 200)
        self.assertEqual((await self.client.get(await self.url('/api/me'))).status, 200)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        self.assertEqual((await self.login('guest', 'guest123')).status, 401)
        self.assertEqual((await self.login('guest', 'brandnew1')).status, 200)

    async def test_ptt_and_settings_are_enforced_on_the_control_socket(self):
        await self.owner()
        await self.add_user('listen', 'listen-1', ptt=False, settings=False)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        self.assertEqual((await self.login('listen', 'listen-1')).status, 200)

        ws = await self.client.ws_connect(await self.url('/control'), headers=self.headers)
        self.addCleanup(lambda: asyncio.ensure_future(ws.close()))
        await ws.send_json({'type': 'ptt_start'})
        error = await self.receive(ws, 'error')
        self.assertIn('发射权限', error['message'])
        await ws.send_json({'type': 'dual_watch', 'enabled': True})
        error = await self.receive(ws, 'error')
        self.assertIn('电台设置权限', error['message'])
        await ws.close()

        await self.client.post(await self.url('/logout'), headers=self.headers)
        await self.owner()
        await self.add_user('operator', 'oper123', ptt=True, settings=False)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        self.assertEqual((await self.login('operator', 'oper123')).status, 200)
        ws = await self.client.ws_connect(await self.url('/control'), headers=self.headers)
        await ws.send_json({'type': 'squelch', 'level': 3})
        error = await self.receive(ws, 'error')
        self.assertIn('电台设置权限', error['message'])
        await ws.close()

    async def test_real_tx_switch_is_owner_only(self):
        await self.owner()
        await self.add_user('operator', 'oper123', ptt=True, settings=True)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        await self.login('operator', 'oper123')
        response = await self.client.post(await self.url('/api/settings/tx'), headers=self.headers,
                                          json={'enabled': False})
        self.assertEqual(response.status, 403)

    async def new_device(self):
        device = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.addCleanup(device.close)
        return device

    async def test_sixth_device_kicks_oldest_session(self):
        await self.owner()
        await self.add_user('guest', 'guest123', ptt=True, settings=True)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        devices = []
        for _ in range(MAX_SESSIONS_PER_USER):
            device = await self.new_device()
            response = await device.post(await self.url('/login'), headers=self.headers,
                                         json={'username': 'guest', 'password': 'guest123'})
            self.assertEqual(response.status, 200)
            self.assertEqual((await device.get(await self.url('/api/me'))).status, 200)
            devices.append(device)
        # 第 6 台设备登录成功，最早登录的第 1 台被挤下线
        extra = await self.new_device()
        ok = await extra.post(await self.url('/login'), headers=self.headers,
                              json={'username': 'guest', 'password': 'guest123'})
        self.assertEqual(ok.status, 200, await ok.text())
        self.assertEqual((await extra.get(await self.url('/api/me'))).status, 200)
        self.assertEqual((await devices[0].get(await self.url('/api/me'))).status, 401)
        self.assertEqual((await devices[1].get(await self.url('/api/me'))).status, 200)
        # 仍然最多 5 台在线
        self.assertEqual((await devices[2].get(await self.url('/api/me'))).status, 200)

    async def test_relogin_and_logout_release_session_slot(self):
        await self.owner()
        await self.add_user('guest', 'guest123', ptt=True, settings=True)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        devices = []
        for _ in range(MAX_SESSIONS_PER_USER):
            device = await self.new_device()
            response = await device.post(await self.url('/login'), headers=self.headers,
                                         json={'username': 'guest', 'password': 'guest123'})
            self.assertEqual(response.status, 200)
            devices.append(device)
        # 同一浏览器重新登录会替换旧会话，不消耗额外名额
        again = await devices[0].post(await self.url('/login'), headers=self.headers,
                                      json={'username': 'guest', 'password': 'guest123'})
        self.assertEqual(again.status, 200)
        self.assertEqual((await devices[0].get(await self.url('/api/me'))).status, 200)
        # 一台设备退出后，新设备可以补位登录
        await devices[1].post(await self.url('/logout'), headers=self.headers)
        fresh = await self.new_device()
        ok = await fresh.post(await self.url('/login'), headers=self.headers,
                              json={'username': 'guest', 'password': 'guest123'})
        self.assertEqual(ok.status, 200, await ok.text())
        self.assertEqual((await fresh.get(await self.url('/api/me'))).status, 200)

    async def test_session_timeout_per_account(self):
        await self.owner()
        response = await self.client.post(await self.url('/api/users'), headers=self.headers,
                                          json={'username': 'guest', 'password': 'guest123',
                                                'ptt': True, 'settings': False, 'session_timeout': 300})
        self.assertEqual(response.status, 200, await response.text())
        self.assertEqual((await response.json())['user']['session_timeout'], 300)
        bad = await self.client.post(await self.url('/api/users'), headers=self.headers,
                                     json={'username': 'bad', 'password': 'guest123', 'session_timeout': 3600})
        self.assertEqual(bad.status, 400)
        listing = await (await self.client.get(await self.url('/api/users'))).json()
        self.assertEqual(listing['session_options'], session_ttl_options())
        patched = await self.client.patch(await self.url('/api/users/guest'), headers=self.headers,
                                          json={'session_timeout': 86400})
        self.assertEqual(patched.status, 200)
        self.assertEqual((await patched.json())['user']['session_timeout'], 86400)
        rejected = await self.client.patch(await self.url('/api/users/guest'), headers=self.headers,
                                           json={'session_timeout': 301})
        self.assertEqual(rejected.status, 400)
        await self.client.post(await self.url('/logout'), headers=self.headers)
        login = await self.login('guest', 'guest123')
        self.assertEqual(login.status, 200)
        self.assertEqual((await login.json())['session_timeout'], 86400)
        self.assertIn('Max-Age=86400', '; '.join(login.headers.getall('Set-Cookie', [])))
        self.assertEqual((await self.client.get(await self.url('/api/me'))).status, 200)

    async def receive(self, ws, kind, limit=20):
        for _ in range(limit):
            message = await asyncio.wait_for(ws.receive(), 3)
            if message.type == WSMsgType.TEXT:
                data = json.loads(message.data)
                if data.get('type') == kind:
                    return data
        self.fail(f'没有收到 {kind} 消息')


if __name__ == '__main__':
    unittest.main()
