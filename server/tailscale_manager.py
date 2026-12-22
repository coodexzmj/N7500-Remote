"""Small, fixed-command Tailscale controller used by the N7500 server.

The manager never accepts arbitrary commands. It only invokes the Tailscale CLI
with a fixed socket path and a small set of pre-defined operations.
"""

import asyncio
import contextlib
import json
import logging
import re
import time
from pathlib import Path

LOG = logging.getLogger('n7500.tailscale')


class TailscaleManager:
    def __init__(self, binary, socket, hostname='n7500-n1', serve_target='http://127.0.0.1:8081',
                 cache_seconds=2.0):
        self.binary = Path(binary)
        self.daemon = self.binary.with_name('tailscaled')
        self.socket = str(socket)
        self.hostname = hostname
        self.serve_target = serve_target
        self.cache_seconds = cache_seconds
        self._status_lock = asyncio.Lock()
        self._login_lock = asyncio.Lock()
        self._serve_lock = asyncio.Lock()
        self._funnel_lock = asyncio.Lock()
        self._cached_status = None
        self._cached_at = 0.0
        self._login_task = None
        self._closed = False

    @property
    def login_pending(self):
        return self._login_task is not None and not self._login_task.done()

    async def _run(self, *args, timeout=8):
        if not self.binary.is_file():
            raise FileNotFoundError('Tailscale CLI 未安装')
        process = await asyncio.create_subprocess_exec(
            str(self.binary), f'--socket={self.socket}', *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=128000,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(Exception):
                await process.wait()
            raise
        return (process.returncode,
                stdout.decode('utf-8', 'replace'),
                stderr.decode('utf-8', 'replace'))

    @staticmethod
    def _safe_error(text):
        # A login URL is a one-time credential. Never echo it in an error field
        # or a log message; the authenticated settings page uses AuthURL directly.
        text = re.sub(r'https?://[^\s]+', '[链接已隐藏]', str(text or ''))
        text = re.sub(r'\s+', ' ', text).strip()
        return text[:160]

    @staticmethod
    def _json_object(text):
        for value in (text,):
            try:
                data = json.loads(value)
                if isinstance(data, dict):
                    return data
            except (TypeError, ValueError):
                pass
        start, end = text.find('{'), text.rfind('}')
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start:end + 1])
                if isinstance(data, dict):
                    return data
            except (TypeError, ValueError):
                pass
        return {}

    @staticmethod
    def _serve_configured(config):
        return bool(config) and config != {'AllowFunnel': {}}

    async def _read_status_uncached(self):
        base = {
            'installed': self.binary.is_file() and self.daemon.is_file(),
            'running': False,
            'backend_state': 'unavailable',
            'state_label': '未安装' if not self.binary.exists() else '服务未运行',
            'online': False,
            'hostname': self.hostname,
            'dns_name': '',
            'ips': [],
            'login_url': '',
            'serve_enabled': False,
            'serve_url': '',
            'funnel_enabled': False,
            'funnel_url': '',
            'error': '',
            'login_pending': self.login_pending,
        }
        if not base['installed']:
            return base
        try:
            code, out, err = await self._run('status', '--json', '--peers=false', timeout=6)
        except asyncio.TimeoutError:
            base['error'] = 'Tailscale 状态查询超时'
            return base
        except Exception as exc:
            base['error'] = self._safe_error(exc)
            return base
        data = self._json_object(out)
        if code != 0 or not data:
            base['error'] = self._safe_error(err or out or 'Tailscale 服务未响应')
            return base

        self_data = data.get('Self') or {}
        backend = str(data.get('BackendState') or 'Unknown')
        online = backend == 'Running' and bool(self_data.get('Online'))
        labels = {
            'NoState': '未初始化',
            'NeedsLogin': '等待登录',
            'Starting': '正在连接',
            'Running': '已连接',
            'Stopped': '已停止',
        }
        dns_name = str(self_data.get('DNSName') or '').rstrip('.')
        ips = [str(x) for x in (data.get('TailscaleIPs') or self_data.get('TailscaleIPs') or [])]
        hostname = self.hostname
        reported_name = str(self_data.get('HostName') or '')
        if reported_name and reported_name != 'localhost':
            hostname = reported_name
        auth_url = str(data.get('AuthURL') or '') if not online else ''
        base.update({
            'running': True,
            'backend_state': backend,
            'state_label': labels.get(backend, backend),
            'online': online,
            'hostname': hostname,
            'dns_name': dns_name,
            'ips': ips,
            'login_url': auth_url,
        })

        if online:
            try:
                serve_code, serve_out, serve_err = await self._run(
                    'serve', 'status', '--json', timeout=6)
                serve_config = self._json_object(serve_out)
                enabled = serve_code == 0 and self._serve_configured(serve_config)
                base['serve_enabled'] = enabled
                if enabled and dns_name:
                    base['serve_url'] = f'https://{dns_name}'
                elif serve_code != 0:
                    base['error'] = self._safe_error(serve_err or serve_out)
            except asyncio.TimeoutError:
                base['error'] = 'Tailscale Serve 状态查询超时'
            except Exception as exc:
                base['error'] = self._safe_error(exc)
            try:
                funnel_code, funnel_out, funnel_err = await self._run(
                    'funnel', 'status', '--json', timeout=6)
                funnel_config = self._json_object(funnel_out)
                funnel_enabled = funnel_code == 0 and self._serve_configured(funnel_config)
                base['funnel_enabled'] = funnel_enabled
                if funnel_enabled and dns_name:
                    base['funnel_url'] = f'https://{dns_name}'
                elif funnel_code != 0:
                    base['error'] = self._safe_error(funnel_err or funnel_out)
            except asyncio.TimeoutError:
                base['error'] = 'Tailscale Funnel 状态查询超时'
            except Exception as exc:
                base['error'] = self._safe_error(exc)
        return base

    async def status(self, force=False):
        async with self._status_lock:
            now = time.monotonic()
            if (not force and self._cached_status is not None and
                    now - self._cached_at < self.cache_seconds):
                result = dict(self._cached_status)
                result['login_pending'] = self.login_pending
                return result
            self._cached_status = await self._read_status_uncached()
            self._cached_at = time.monotonic()
            result = dict(self._cached_status)
            result['login_pending'] = self.login_pending
            return result

    async def start_login(self):
        async with self._login_lock:
            if self._closed:
                raise RuntimeError('服务器正在关闭')
            code, out, err = await self._run(
                'up',
                f'--hostname={self.hostname}',
                '--accept-dns=false',
                '--netfilter-mode=off',
                '--shields-up=false',
                '--timeout=5s',
                timeout=8,
            )
            result = await self.status(force=True)
            if not result['running']:
                raise RuntimeError(result['error'] or 'Tailscale 服务未运行')
            if not result['online'] and not result['login_url']:
                raise RuntimeError(self._safe_error(err or out or '未生成登录链接'))
            if result['online']:
                with contextlib.suppress(Exception):
                    await self.ensure_serve(force=True)
                return await self.status(force=True)
            if self._login_task is not None and not self._login_task.done():
                self._login_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._login_task
            self._login_task = asyncio.create_task(self._watch_login())
            return result

    async def _watch_login(self):
        # Completing the browser login does not call the server. Watch briefly so
        # the integrated Serve proxy can be enabled without another manual step.
        deadline = time.monotonic() + 10 * 60
        try:
            while not self._closed and time.monotonic() < deadline:
                await asyncio.sleep(6)
                result = await self.status(force=True)
                if result['online']:
                    with contextlib.suppress(Exception):
                        await self.ensure_serve(force=True)
                    return
                if result['backend_state'] in ('NoState', 'Stopped') and not result['login_url']:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.warning('Tailscale login monitor stopped after an error', exc_info=True)

    async def ensure_serve(self, force=False):
        async with self._serve_lock:
            result = await self.status(force=force)
            if not result['online']:
                raise RuntimeError('请先登录 Tailscale')
            if result['serve_enabled']:
                return result
            code, out, err = await self._run(
                'serve', '--bg', '--https=443', '--yes', self.serve_target,
                timeout=10,
            )
            latest = await self.status(force=True)
            if code != 0 or not latest['serve_enabled']:
                raise RuntimeError(self._safe_error(err or out or 'Tailscale Serve 配置失败'))
            return latest

    async def set_funnel(self, enabled):
        """Funnel 只暴露 Web 服务 HTTPS，不做 TCP 转发；默认关闭，需手动开启。"""
        async with self._funnel_lock:
            result = await self.status(force=True)
            if not result['online']:
                raise RuntimeError('请先登录 Tailscale')
            if enabled:
                await self.ensure_serve(force=True)
                code, out, err = await self._run(
                    'funnel', '--bg', '--https=443', '--yes', self.serve_target,
                    timeout=10,
                )
                latest = await self.status(force=True)
                if code != 0 or not latest['funnel_enabled']:
                    raise RuntimeError(self._safe_error(err or out or 'Tailscale Funnel 开启失败，请确认 tailnet 已允许 Funnel'))
                LOG.info('Tailscale Funnel 已开启：%s', latest['funnel_url'])
                return latest
            code, out, err = await self._run('funnel', 'reset', timeout=10)
            latest = await self.status(force=True)
            if code != 0 or latest['funnel_enabled']:
                raise RuntimeError(self._safe_error(err or out or 'Tailscale Funnel 关闭失败'))
            LOG.info('Tailscale Funnel 已关闭，回退为 tailnet-only Serve')
            return latest

    async def close(self):
        self._closed = True
        if self._login_task is not None and not self._login_task.done():
            self._login_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._login_task