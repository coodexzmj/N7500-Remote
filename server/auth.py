"""账号、密码与会话。

N1 是单机设备，账号库就是一个 JSON 文件（默认 ``data/users.json``）。
密码用 PBKDF2-HMAC-SHA256 加盐保存，文件权限 0600，永不明文落盘。

权限只有两项，够用且好解释：

``ptt``       发射（网页里的 PTT / SSTV 上行）
``settings``  电台设置（信道写入、功率、亚音、禁噪、双守候、APRS 守候、诊断）

``owner`` 与 ``admin``（管理员）角色恒有全部权限；owner 额外保留密钥等系统级管理，
``admin`` 可进入「账号与权限」管理普通账号。
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

ITERATIONS = 210_000
MIN_PASSWORD = 6
MAX_PASSWORD = 64
NAME_RE = re.compile(r'^[A-Za-z0-9_.\-\u4e00-\u9fa5]{2,24}$')
PERMISSIONS = ('ptt', 'settings')
ADMIN_ROLES = ('owner', 'admin')
PERMISSION_LABELS = {'ptt': '发射（PTT）', 'settings': '电台设置'}
SESSION_TTL = 12 * 3600
MIN_SESSION_TTL = 5 * 60
SESSION_TTL_STEP = 12 * 3600
MAX_SESSION_TTL = 7 * 24 * 3600
MAX_SESSIONS_PER_USER = 5


class SessionLimitReached(Exception):
    """同一账号同时登录的会话数已达上限。"""


def session_ttl_options():
    """可选登录超时（秒）：最短 5 分钟，之后每 12 小时递进一档，最长 7 天。"""
    return [MIN_SESSION_TTL] + list(range(SESSION_TTL_STEP, MAX_SESSION_TTL + 1, SESSION_TTL_STEP))


def valid_session_ttl(value):
    return isinstance(value, int) and not isinstance(value, bool) and value in session_ttl_options()


def format_session_ttl(seconds):
    seconds = int(seconds or SESSION_TTL)
    if seconds < 3600:
        return f'{seconds // 60} 分钟'
    return f'{seconds // 3600} 小时'


def valid_name(name):
    return isinstance(name, str) and bool(NAME_RE.match(name))


def valid_password(password):
    return (isinstance(password, str) and MIN_PASSWORD <= len(password) <= MAX_PASSWORD
            and password.isprintable() and password == password.strip())


def hash_password(password, salt=None, iterations=ITERATIONS):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt), iterations)
    return {'salt': salt, 'hash': digest.hex(), 'iterations': iterations}


def check_password(password, record):
    try:
        expected = bytes.fromhex(record['hash'])
        salt = bytes.fromhex(record['salt'])
        iterations = int(record['iterations'])
    except (KeyError, ValueError, TypeError):
        return False
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, iterations)
    return hmac.compare_digest(digest, expected)


def _public(user):
    return {
        'name': user['name'],
        'role': user['role'],
        'perms': {key: bool(user.get(key)) for key in PERMISSIONS},
        'disabled': bool(user.get('disabled')),
        'session_timeout': int(user.get('session_timeout') or SESSION_TTL),
        'created': user.get('created'),
        'last_login': user.get('last_login'),
    }


class UserStore:
    """一个文件里的账号库；所有写操作都是整文件原子替换。"""

    def __init__(self, directory):
        self.path = Path(directory) / 'users.json'
        self.lock = threading.Lock()
        self.users = []
        self._load()

    def _load(self):
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = {}
        users = raw.get('users') if isinstance(raw, dict) else None
        self.users = [u for u in (users or []) if isinstance(u, dict) and u.get('name')]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {'version': 1, 'users': self.users}
        temporary = self.path.with_name(self.path.name + '.tmp')
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        with_path = str(temporary)
        try:
            os.chmod(with_path, 0o600)
        except OSError:
            pass
        os.replace(with_path, self.path)

    # -- 查询 ---------------------------------------------------------------
    def find(self, name):
        name = (name or '').strip()
        for user in self.users:
            if user['name'].lower() == name.lower():
                return user
        return None

    def owner(self):
        for user in self.users:
            if user.get('role') == 'owner':
                return user
        return None

    def listing(self):
        with self.lock:
            self._load()
            return [_public(u) for u in self.users]

    # -- 引导 ---------------------------------------------------------------
    def ensure_owner(self, name, password):
        """首次启动（或账号库被清空）时用 CONTROL_TOKEN 建立 owner。"""
        with self.lock:
            self._load()
            if self.owner() is not None:
                return False
            name = (name or 'admin').strip() or 'admin'
            if not valid_name(name):
                name = 'admin'
            if not valid_password(password):
                return False
            record = {'name': name, 'role': 'owner', 'disabled': False,
                      'ptt': True, 'settings': True,
                      'session_timeout': SESSION_TTL,
                      'created': int(time.time()), 'last_login': None}
            record.update(hash_password(password))
            self.users = [record]
            self._save()
            return True

    # -- 校验 ---------------------------------------------------------------
    def authenticate(self, name, password):
        user = self.find(name)
        if user is None or user.get('disabled'):
            # Still spend the time: a missing user must not answer faster than a
            # wrong password, or the login page becomes a name oracle.
            check_password(password or '', {'salt': '00' * 16, 'hash': '00' * 32, 'iterations': ITERATIONS})
            return None
        if not check_password(password or '', user):
            return None
        with self.lock:
            stored = self.find(name)
            if stored is not None:
                stored['last_login'] = int(time.time())
                self._save()
        return user

    def check(self, name, password):
        """Verify a password without touching last_login (used for re-auth)."""
        user = self.find(name)
        return bool(user) and not user.get('disabled') and check_password(password or '', user)

    # -- 写入 ---------------------------------------------------------------
    def create(self, name, password, ptt, settings, role='user', session_timeout=None):
        name = (name or '').strip()
        if not valid_name(name):
            raise ValueError('用户名需为 2～24 位中文、字母、数字或 _ . -')
        if not valid_password(password):
            raise ValueError(f'密码需为 {MIN_PASSWORD}～{MAX_PASSWORD} 位可见字符')
        if session_timeout is None:
            session_timeout = SESSION_TTL
        if not valid_session_ttl(session_timeout):
            raise ValueError('登录超时只能选 5 分钟，或 12 小时的整数倍（最长 7 天）')
        if self.find(name) is not None:
            raise ValueError('用户名已存在')
        with self.lock:
            record = {'name': name, 'role': role, 'disabled': False,
                      'ptt': bool(ptt), 'settings': bool(settings),
                      'session_timeout': session_timeout,
                      'created': int(time.time()), 'last_login': None}
            record.update(hash_password(password))
            self.users.append(record)
            self._save()
            return _public(record)

    def update(self, name, *, ptt=None, settings=None, disabled=None, password=None, session_timeout=None):
        with self.lock:
            user = self.find(name)
            if user is None:
                raise KeyError('用户不存在')
            if user.get('role') in ADMIN_ROLES:
                if disabled:
                    raise ValueError('不能禁用管理员账号')
                if ptt is False or settings is False:
                    raise ValueError('管理员账号始终拥有全部权限')
            if ptt is not None:
                user['ptt'] = bool(ptt)
            if settings is not None:
                user['settings'] = bool(settings)
            if disabled is not None:
                user['disabled'] = bool(disabled)
            if session_timeout is not None:
                if not valid_session_ttl(session_timeout):
                    raise ValueError('登录超时只能选 5 分钟，或 12 小时的整数倍（最长 7 天）')
                user['session_timeout'] = session_timeout
            if password is not None:
                if not valid_password(password):
                    raise ValueError(f'密码需为 {MIN_PASSWORD}～{MAX_PASSWORD} 位可见字符')
                user.update(hash_password(password))
            self._save()
            return _public(user)

    def delete(self, name):
        with self.lock:
            user = self.find(name)
            if user is None:
                raise KeyError('用户不存在')
            if user.get('role') in ADMIN_ROLES:
                raise ValueError('不能删除管理员账号')
            self.users = [u for u in self.users if u is not user]
            self._save()
            return _public(user)


class Sessions:
    """内存会话：重启即全部退出，N1 单机部署不需要持久会话。"""

    def __init__(self, ttl=SESSION_TTL):
        self.ttl = ttl
        self.records = {}

    def count_user(self, name):
        now = time.monotonic()
        return sum(1 for record in self.records.values()
                   if record['user'] == name and record['expires'] > now)

    def has_room(self, name, limit=MAX_SESSIONS_PER_USER):
        return self.count_user(name) < limit

    def evict_oldest(self, name, limit=MAX_SESSIONS_PER_USER):
        """达到同时登录上限时，挤出该账号最早登录的会话，让新登录总能成功。

        返回被挤出的会话记录；名额未满时返回 None。旧的 token 立即失效，
        对应设备下一次请求会收到 401 并重新登录。
        """
        now = time.monotonic()
        candidates = {key: record for key, record in self.records.items()
                      if record['user'] == name and record['expires'] > now}
        if len(candidates) < limit:
            return None
        oldest = min(candidates, key=lambda key: candidates[key].get('created', 0))
        return self.records.pop(oldest, None)

    def open(self, user, ttl=None, meta=None, limit=MAX_SESSIONS_PER_USER):
        now = time.monotonic()
        self.records = {k: v for k, v in self.records.items() if v['expires'] > now}
        if limit and not self.has_room(user['name'], limit):
            raise SessionLimitReached(user['name'])
        token = secrets.token_urlsafe(32)
        record = {
            'user': user['name'],
            'role': user.get('role', 'user'),
            'perms': {key: bool(user.get(key)) for key in PERMISSIONS},
            'expires': now + (ttl or self.ttl),
            'created': now,
        }
        for key in ('sid', 'ip'):
            if meta and meta.get(key):
                record[key] = meta[key]
        self.records[token] = record
        return token

    def get(self, token):
        record = self.records.get(token or '')
        if not record:
            return None
        if record['expires'] <= time.monotonic():
            self.records.pop(token, None)
            return None
        return record

    def remaining(self, token):
        record = self.get(token)
        return 0 if record is None else max(0, record['expires'] - time.monotonic())

    def close(self, token):
        return self.records.pop(token or '', None)

    def expire(self):
        """Drop timed-out sessions and return their records (for audit close)."""
        now = time.monotonic()
        removed = []
        for key in [k for k, v in self.records.items() if v['expires'] <= now]:
            removed.append(self.records.pop(key, None))
        return [record for record in removed if record]

    def close_user(self, name):
        removed = []
        for key in [k for k, v in self.records.items() if v['user'] == name]:
            removed.append(self.records.pop(key, None))
        return [record for record in removed if record]

    def apply_ttl(self, name, ttl):
        """账号登录超时改动后立刻收紧现有会话；已登录会话不会被延长。"""
        now = time.monotonic()
        changed = 0
        for record in self.records.values():
            if record['user'] == name and record['expires'] > now + ttl:
                record['expires'] = now + ttl
                changed += 1
        return changed

    def close_others(self, keep_token):
        removed = []
        for key in [k for k in self.records if k != keep_token]:
            removed.append(self.records.pop(key, None))
        return [record for record in removed if record]

    def __len__(self):
        return len(self.records)


def permissions_of(record):
    """Session record -> {'ptt': bool, 'settings': bool}."""
    if not record:
        return {key: False for key in PERMISSIONS}
    if record.get('role') in ADMIN_ROLES:
        return {key: True for key in PERMISSIONS}
    return {key: bool(record.get('perms', {}).get(key)) for key in PERMISSIONS}
