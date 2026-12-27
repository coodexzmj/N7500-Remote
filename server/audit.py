"""账号登录与操作记录（仅管理员可查）。

数据落在 ``data/audit.jsonl``，追加写、每行一条 JSON：

- ``k=s`` 会话开始：id / user / ip / ua / login_at
- ``k=e`` 操作事件：t / sid / user / ip / a / d
- ``k=x`` 会话结束：id / t / r（原因）

内存里只保留最近 ``max_sessions`` 个会话与 ``max_events`` 条事件；
启动加载与写入行数过多时压缩重写，避免 N1 存储被日志撑满。
IP 取 ``X-Forwarded-For`` 首段（Tailscale Funnel 会转交真实客户端地址），
没有该头时退回 TCP 对端地址。
"""

import contextlib
import json
import os
import re
import secrets
import time
from pathlib import Path

MAX_SESSIONS = 400
MAX_EVENTS = 8000
MAX_UA = 80
MAX_DETAIL = 200

_BROWSERS = (
    ('MicroMessenger', '微信'),
    ('Edg/', 'Edge'),
    ('OPR/', 'Opera'),
    ('Firefox/', 'Firefox'),
    ('FxiOS/', 'Firefox'),
    ('Chrome/', 'Chrome'),
    ('CriOS/', 'Chrome'),
    ('Safari/', 'Safari'),
)
_SYSTEMS = (
    ('iPhone', 'iPhone'),
    ('iPad', 'iPad'),
    ('Android', 'Android'),
    ('Windows', 'Windows'),
    ('Mac OS X', 'macOS'),
    ('Macintosh', 'macOS'),
    ('Linux', 'Linux'),
)

# 这些事件只存英文动作标识，界面按此表显示；手输的自由文本（例如电台操作回执）原样显示。
ACTION_LABELS = {
    'login': '登录', 'login_fail': '登录失败', 'logout': '退出登录',
    'ptt_start': '开始发射', 'ptt_stop': '结束发射',
    'tune': '写入信道', 'select': '切换信道', 'select_tx_channel': '切换发射信道',
    'select_rx_channel': '切换接收信道', 'set_watch_channel': '设置守候信道',
    'power': '设置功率', 'clear_channel': '删除设备信道', 'dual_watch': '双守候',
    'select_tx_vfo': '切换发射 VFO', 'select_single_watch': '切换单守线路',
    'region': '设置地区', 'squelch': '设置禁噪', 'tail_elim': '尾音消除',
    'aprs_watch': 'APRS 守候', 'move_channel': '移动/交换信道',
    'record': '录音开关', 'monitor_set': 'APRS/信令识别', 'monitor_clear': '清空识别历史',
    'igate_config': 'IGATE 上传配置', 'bss_set': '写入信令设置',
    'operator_restore': '设置记忆恢复', 'password': '修改密码', 'admin': '账号管理',
}


def clean_ip(value):
    """取最前面的源地址，去掉 IPv4 映射前缀，限制到 IP 列宽。"""
    text = str(value or '').split(',')[0].strip()
    if text.lower().startswith('::ffff:'):
        text = text[7:]
    if not text or len(text) > 45 or not re.fullmatch(r'[0-9A-Fa-f:.%]+', text):
        return text[:45]
    return text


def short_ua(user_agent):
    """把 User-Agent 缩成「Chrome · Windows」这类短标签；认不出就截断原文。"""
    text = str(user_agent or '').strip()
    if not text:
        return '未知设备'
    browser = next((label for key, label in _BROWSERS if key in text), '')
    system = next((label for key, label in _SYSTEMS if key in text), '')
    if browser and system:
        return f'{browser} · {system}'
    if browser or system:
        return browser or system
    return text[:40]


class AuditLog:
    """会话 + 操作事件记录，线程内单事件循环使用。"""

    def __init__(self, directory, max_sessions=MAX_SESSIONS, max_events=MAX_EVENTS):
        self.path = Path(directory) / 'audit.jsonl'
        self.max_sessions = max_sessions
        self.max_events = max_events
        self.sessions = {}
        self.events = []
        self._lines = 0
        self._load()

    # -- 读写文件 -----------------------------------------------------------
    def _load(self):
        try:
            lines = self.path.read_text(encoding='utf-8').splitlines()
        except OSError:
            return
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            kind = row.get('k')
            if kind == 's' and row.get('id'):
                login_at = int(row.get('login_at') or 0)
                self.sessions[row['id']] = {
                    'id': row['id'], 'user': str(row.get('user') or ''),
                    'ip': clean_ip(row.get('ip')), 'ua': str(row.get('ua') or '未知设备'),
                    'login_at': login_at,
                    'last_at': int(row.get('last_at') or login_at),
                    'logout_at': int(row['logout_at']) if row.get('logout_at') else None,
                    'reason': str(row.get('reason') or ''),
                }
            elif kind == 'x' and row.get('id') in self.sessions:
                session = self.sessions[row['id']]
                session['logout_at'] = int(row.get('t') or 0)
                session['reason'] = str(row.get('r') or '')
            elif kind == 'e' and row.get('user'):
                self.events.append({
                    't': int(row.get('t') or 0), 'sid': str(row.get('sid') or ''),
                    'user': str(row.get('user') or ''), 'ip': clean_ip(row.get('ip')),
                    'a': str(row.get('a') or ''), 'd': str(row.get('d') or '')[:MAX_DETAIL],
                })
        self._lines = len(lines)
        self._trim()
        if self._lines > max(600, 2 * (len(self.sessions) + len(self.events))):
            self._compact()

    def _append(self, row):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, 'a', encoding='utf-8', newline='\n') as handle:
                handle.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            with contextlib.suppress(OSError):
                os.chmod(self.path, 0o600)
            self._lines += 1
        except OSError:
            pass
        if self._lines > 6000 and self._lines > 2 * (len(self.sessions) + len(self.events)) + 200:
            self._compact()

    def _compact(self):
        lines = [json.dumps({'k': 's', **session}, ensure_ascii=False, separators=(',', ':'))
                 for session in self.sessions.values()]
        lines += [json.dumps({'k': 'e', **event}, ensure_ascii=False, separators=(',', ':'))
                  for event in self.events]
        temporary = self.path.with_name(self.path.name + '.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text('\n'.join(lines) + ('\n' if lines else ''),
                                 encoding='utf-8', newline='\n')
            with contextlib.suppress(OSError):
                os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
            self._lines = len(lines)
        except OSError:
            pass

    def _trim(self):
        if len(self.sessions) > self.max_sessions:
            keep = sorted(self.sessions.values(), key=lambda item: item['login_at'])[-self.max_sessions:]
            self.sessions = {session['id']: session for session in keep}
            self.events = [event for event in self.events
                           if not event.get('sid') or event['sid'] in self.sessions]
        if len(self.events) > self.max_events:
            self.events = self.events[-self.max_events:]

    # -- 写入 ---------------------------------------------------------------
    def open_session(self, user, ip='', ua=''):
        now = int(time.time())
        sid = secrets.token_hex(6)
        session = {
            'id': sid, 'user': user, 'ip': clean_ip(ip), 'ua': short_ua(ua),
            'login_at': now, 'last_at': now, 'logout_at': None, 'reason': '',
        }
        self.sessions[sid] = session
        self._append({'k': 's', **session})
        self._trim()
        return sid

    def close_session(self, sid, reason=''):
        session = self.sessions.get(sid)
        if session is None or session.get('logout_at'):
            return None
        now = int(time.time())
        session['logout_at'] = now
        session['reason'] = reason
        self._append({'k': 'x', 'id': sid, 't': now, 'r': reason})
        return session

    def log(self, user, action, detail='', sid=None, ip=''):
        if not user or not action:
            return
        now = int(time.time())
        session = self.sessions.get(sid) if sid else None
        if session is not None:
            session['last_at'] = now
            ip = ip or session.get('ip', '')
        event = {
            't': now, 'sid': sid or '', 'user': user, 'ip': clean_ip(ip),
            'a': str(action)[:24], 'd': str(detail or '')[:MAX_DETAIL],
        }
        self.events.append(event)
        self._append({'k': 'e', **event})
        self._trim()

    def close_all(self, reason):
        for sid in list(self.sessions):
            self.close_session(sid, reason)

    # -- 查询 ---------------------------------------------------------------
    def user_record(self, user, active_sids=(), now=None):
        """某账号的全部会话（新→旧）与每条会话的操作事件，供管理员查看。"""
        now = int(now or time.time())
        active = set(active_sids)
        by_sid = {}
        for event in self.events:
            if event.get('sid'):
                by_sid.setdefault(event['sid'], []).append(event)
        sessions = []
        for session in sorted((item for item in self.sessions.values() if item['user'] == user),
                              key=lambda item: item['login_at'], reverse=True):
            item = dict(session)
            if not item.get('logout_at') and item['id'] in active:
                item['online'] = True
                item['duration'] = max(0, now - int(item['login_at']))
            else:
                if not item.get('logout_at'):
                    # 未正常退出的旧会话（服务重启 / 会话超时 / 浏览器直接关闭）：
                    # 结束时间取最后一次有记录的活动时刻，避免把离线时间算进时长。
                    end = max(int(item.get('last_at') or item['login_at']), int(item['login_at']))
                    item['logout_at'] = end
                    item['reason'] = item.get('reason') or 'interrupted'
                    session['logout_at'] = end
                    session['reason'] = item['reason']
                    self._append({'k': 'x', 'id': session['id'], 't': end, 'r': item['reason']})
                item['online'] = False
                item['duration'] = max(0, int(item['logout_at']) - int(item['login_at']))
            item['events'] = [{'t': event['t'], 'a': event['a'], 'd': event['d']}
                              for event in by_sid.get(item['id'], [])]
            item['event_count'] = len(item['events'])
            sessions.append(item)
        failed = [{'t': event['t'], 'ip': event.get('ip', ''),
                   'd': event.get('d') or ACTION_LABELS.get(event.get('a'), '')}
                  for event in self.events
                  if event.get('user') == user and not event.get('sid') and event.get('a') == 'login_fail']
        return {'user': user, 'now': now, 'sessions': sessions, 'failed': failed[-30:][::-1]}
