"""公网隧道边缘密钥、按 IP 限流与 Funnel 开关测试。"""
import tempfile
import unittest
from pathlib import Path

from aiohttp import ClientSession, CookieJar
from aiohttp.test_utils import TestServer

from app import create_app

TUNNEL_KEY = 'edge-secret-1234567890'
# Funnel 转发的真实头：X-Forwarded-For 是 tailnet 映射地址，必须靠 XFP/XFH 判定代理入口
PUBLIC_HEADERS = {
    'X-Forwarded-For': '100.94.45.74',
    'X-Forwarded-Proto': 'https',
    'X-Forwarded-Host': 'n7500-n1.tail7f8d52.ts.net',
}


class FakeTailscale:
    def __init__(self):
        self.online = True
        self.funnel_calls = []

    async def status(self, force=False):
        return {
            'installed': True, 'running': True, 'online': self.online,
            'hostname': 'n7500-n1', 'dns_name': 'n7500-n1.tail7f8d52.ts.net',
            'ips': ['100.95.34.43'], 'login_url': '', 'serve_enabled': True,
            'serve_url': 'https://n7500-n1.tail7f8d52.ts.net',
            'funnel_enabled': False, 'funnel_url': '', 'error': '',
            'login_pending': False,
        }

    async def set_funnel(self, enabled):
        self.funnel_calls.append(enabled)
        state = await self.status()
        state['funnel_enabled'] = enabled
        state['funnel_url'] = state['serve_url'] if enabled else ''
        return state

    async def close(self):
        pass


class TunnelGuardTests(unittest.IsolatedAsyncioTestCase):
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
        self.tailscale = FakeTailscale()
        self.app = create_app(self.tmp.name, 'g' * 32, 'c' * 32, False, False,
                              env_file=self.env_path, tailscale_manager=self.tailscale,
                              lan_url='http://127.0.0.1:8081', tunnel_key=TUNNEL_KEY)
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.client = ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.origin = str(self.server.make_url('/')).rstrip('/')
        self.headers = {'Origin': self.origin}

    async def asyncTearDown(self):
        await self.client.close()
        await self.server.close()

    async def login(self, extra_headers=None):
        headers = dict(self.headers)
        headers.update(extra_headers or {})
        return await self.client.post(self.server.make_url('/login'), headers=headers,
                                      json={'token': 'c' * 32})

    async def test_tailnet_login_needs_no_edge_key(self):
        response = await self.login({'X-Forwarded-For': '100.95.34.43'})
        self.assertEqual(response.status, 200)

    async def test_public_login_without_edge_key_is_rejected(self):
        response = await self.login(PUBLIC_HEADERS)
        self.assertEqual(response.status, 401)

    async def test_public_login_with_wrong_edge_key_is_rejected(self):
        response = await self.login({**PUBLIC_HEADERS, 'X-Tunnel-Key': 'wrong'})
        self.assertEqual(response.status, 401)

    async def test_public_login_with_edge_key_sets_secure_cookie_under_https(self):
        response = await self.login({**PUBLIC_HEADERS, 'X-Tunnel-Key': TUNNEL_KEY})
        self.assertEqual(response.status, 200)
        self.assertIn('Secure', response.headers.get('Set-Cookie', ''))

    async def test_public_login_rate_limited_per_ip(self):
        headers = {**PUBLIC_HEADERS, 'X-Forwarded-For': '100.94.45.9',
                   'X-Tunnel-Key': TUNNEL_KEY}
        for _ in range(8):
            self.assertEqual((await self.login(headers)).status, 200)
        self.assertEqual((await self.login(headers)).status, 429)
        # 另一个公网来源不受影响
        other = {**PUBLIC_HEADERS, 'X-Forwarded-For': '100.94.45.10',
                 'X-Tunnel-Key': TUNNEL_KEY}
        self.assertEqual((await self.login(other)).status, 200)

    async def test_funnel_endpoint_is_owner_only_and_toggles(self):
        url = self.server.make_url('/api/tailscale/funnel')
        self.assertEqual((await self.client.post(url, headers=self.headers,
                                                 json={'enabled': True})).status, 401)
        self.assertEqual((await self.login()).status, 200)
        self.assertEqual((await self.client.post(url, headers=self.headers,
                                                 json={'enabled': 'yes'})).status, 400)
        response = await self.client.post(url, headers=self.headers, json={'enabled': True})
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.json())['tailscale']['funnel_enabled'])
        response = await self.client.post(url, headers=self.headers, json={'enabled': False})
        self.assertEqual(response.status, 200)
        self.assertFalse((await response.json())['tailscale']['funnel_enabled'])
        self.assertEqual(self.tailscale.funnel_calls, [True, False])


if __name__ == '__main__':
    unittest.main()
