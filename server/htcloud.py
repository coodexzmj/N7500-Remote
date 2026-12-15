"""HT 官方云端房间（频道）客户端。

协议来自官方 `com.benshikj.ht` 2.9.2.1：账号与控制面是 TLS gRPC + Protobuf
（`rpc.benshikj.com:800`），语音是 UDP RTP（payload type 96，Opus 48 kHz），
RTP 扩展里用 MessagePack 携带 NBSS 成员信息。

这里只做协议适配：登录、列房间、进/退房间、房间语音收发。不绕过登录、房间口令
或服务端权限；账号只保存在内存里，不落盘。
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import logging
import random
import socket
import struct
import threading
import time
import uuid
from pathlib import Path

LOG = logging.getLogger('n7500')

HOST = 'rpc.benshikj.com:800'
USER_AGENT = 'com.benshikj.ht/2.9.2.1'
LOCALE = 'zh'
HEARTBEAT_SECONDS = 25
# 官方心跳体里的 I 字段是 25*2+8=58
HEARTBEAT_FIELD = HEARTBEAT_SECONDS * 2 + 8
TX_STOP_AFTER = 0.45
# 松开 PTT 时不要直接断流：对端 Opus 会用 PLC 把最后一帧往外推，听起来就是很重的拖尾。
# 先送一小段从最后样本线性淡出的音频，再补几帧真静音，让对端解码器平滑收敛到静音。
TAIL_FADE_SAMPLES = 960          # 48 kHz 下 20 ms
TAIL_SILENCE_FRAMES = 3          # 再补 60 ms 静音
# 房间语音没有「消息」概念，只有连续 RTP。这里按停顿切段，把一段聚合成一条语音气泡：
# 静默超过 0.6 s 视为说完；太短（< 3 包 / 0.06 s）的多半是按键咔嗒声，不生成气泡。
VOICE_IDLE_SECONDS = 0.6
VOICE_MIN_PACKETS = 3
VOICE_PACKET_SECONDS = 0.02      # Opus 20 ms 一包
UPLINK_BYTES_PER_SECOND = 32000 * 2   # 上行 PCM 32 kHz s16
# 聊天气泡回放：把每一段房间语音（下行解码 PCM / 上行 PCM）另存一份 WAV。
# 音频只留在账号内存里，超出条数或总字节就淘汰最旧的，避免长期跑把内存吃满。
VOICE_PCM_RATE = 32000
VOICE_PCM_MAX_SECONDS = 60           # 单段最多留 60 秒
VOICE_CLIP_MAX_COUNT = 60
VOICE_CLIP_MAX_BYTES = 16 * 1024 * 1024
PROTO_DIR = Path(__file__).with_name('proto')


def wav_bytes(pcm, rate=VOICE_PCM_RATE):
    """32 kHz 单声道 s16 PCM → 带 RIFF 头的 WAV，浏览器 <audio> 可直接播。"""
    pcm = bytes(pcm or b'')
    header = struct.pack('<4sI4s4sIHHIIHH4sI',
                         b'RIFF', 36 + len(pcm), b'WAVE', b'fmt ', 16, 1, 1,
                         int(rate), int(rate) * 2, 2, 16, b'data', len(pcm))
    return header + pcm


# 这些房间（频道）是官方协议里的概念；本模块不缓存账号与口令。
try:  # grpc 在设备上可能尚未安装，缺依赖时只让房间功能不可用
    import grpc
    import msgpack
    from google.protobuf import descriptor_pool, message_factory, wrappers_pb2
    IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - 依赖缺失分支
    grpc = None
    msgpack = None
    IMPORT_ERROR = str(exc)


class HtCloudError(RuntimeError):
    """给界面看的房间错误。"""


def available():
    return IMPORT_ERROR is None


def _classes():
    """从 APK 恢复的 FileDescriptorProto 动态构造消息类。"""
    pool = descriptor_pool.Default()
    try:
        pool.FindFileByName('google/protobuf/wrappers.proto')
    except KeyError:
        pool.AddSerializedFile(wrappers_pb2.DESCRIPTOR.serialized_pb)
    for name in ('um.proto.bin', 'im.proto.bin'):
        path = PROTO_DIR / name
        if not path.is_file():
            raise HtCloudError('缺少协议描述文件 %s' % name)
        try:
            pool.FindFileByName(name.replace('.bin', ''))
        except KeyError:
            pool.AddSerializedFile(path.read_bytes())
    return lambda name: message_factory.GetMessageClass(pool.FindMessageTypeByName('benshikj.' + name))


def metadata(token=None):
    md = [('hl', LOCALE), ('user_agent', USER_AGENT)]
    if token:
        md.append(('access_token', token))
    return tuple(md)


def heartbeat_packet(user_id):
    return b'\x00' + msgpack.packb({'I': HEARTBEAT_FIELD, 'U': user_id, 'V': 0}, use_bin_type=True)


def nbss_extension(nbss):
    payload = msgpack.packb(nbss, use_bin_type=True)
    words = (len(payload) + 3) // 4
    return struct.pack('!HH', 4, words) + payload + b'\x00' * (words * 4 - len(payload))


def control_extension(code):
    return struct.pack('!HHI', 3, 1, code & 0xFFFFFFFF)


def rtp_packet(seq, timestamp, ssrc, payload, extension=None):
    x = 1 if extension else 0
    header = struct.pack('!BBHII', 0x80 | (x << 4), 96, seq & 0xFFFF,
                         timestamp & 0xFFFFFFFF, ssrc & 0xFFFFFFFF)
    return header + (extension or b'') + payload


def rtp_extension(packet):
    if len(packet) < 12 or (packet[0] >> 6) != 2:
        return None
    offset = 12 + (packet[0] & 0x0F) * 4
    if not ((packet[0] >> 4) & 1) or len(packet) < offset + 4:
        return None
    words = struct.unpack('!H', packet[offset + 2:offset + 4])[0]
    end = offset + 4 + words * 4
    return packet[offset:end] if end <= len(packet) else None


def rtp_payload(packet):
    extension = rtp_extension(packet)
    if extension is None:
        if len(packet) < 12 or (packet[0] >> 6) != 2:
            return None
        offset = 12 + (packet[0] & 0x0F) * 4
    else:
        offset = packet.index(extension) + len(extension)
    return packet[offset:] if offset <= len(packet) else None


def nbss_from_packet(packet):
    extension = rtp_extension(packet)
    if not extension or len(extension) < 4:
        return {}
    if struct.unpack('!H', extension[:2])[0] != 4:
        return {}
    try:
        return msgpack.Unpacker(io.BytesIO(extension[4:]), raw=False).unpack()
    except Exception:
        return {}


TEXT_MESSAGE = 1
GROUP_TARGET = 2
USER_TARGET = 1
TEXT_MESSAGE = 1
AFSK_MESSAGE = 3


def message_text(message):
    """HT 文本消息体：Type=Text 时 raw 是 UTF-8 文本。"""
    raw = bytes(message.raw or b'')
    if int(message.type) != TEXT_MESSAGE or not raw:
        return ''
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return ''


def _trim_utf8(value, limit=254):
    data = str(value or '').encode('utf-8')
    if len(data) <= limit:
        return data
    cut = data[:limit]
    while cut:
        try:
            cut.decode('utf-8')
            return cut
        except UnicodeDecodeError:
            cut = cut[:-1]
    return b''


def encode_bss(callsign, text):
    """官方客户端的聊天包（Type=AFSK）：[0x01] 后跟 TL 字段，0x20=呼号 0x24=正文。"""
    packet = bytearray([0x01])
    for field_type, value in ((0x20, callsign), (0x24, text)):
        encoded = _trim_utf8(value)
        if not encoded:
            continue
        packet.append(len(encoded) + 1)
        packet.append(field_type)
        packet.extend(encoded)
    return bytes(packet)


def decode_bss(raw):
    """解析官方聊天包，返回 {'callsign': ..., 'text': ...}。"""
    raw = bytes(raw or b'')
    if len(raw) < 2 or (raw[0] & 1) == 0:
        return {}
    fields = {}
    index = 1
    while index < len(raw):
        length = raw[index]
        if length == 0x85:
            if index + 3 > len(raw):
                break
            index += 3
            continue
        if length < 1 or index + length + 1 > len(raw):
            break
        fields[raw[index + 1]] = raw[index + 2:index + length + 1]
        index += length + 1
    return {'callsign': fields.get(0x20, b'').decode('utf-8', 'replace').strip(),
            'text': fields.get(0x24, b'').decode('utf-8', 'replace').strip()}


def uid_from_jwt(token):
    try:
        payload = token.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        for key in ('uid', 'userID', 'userId', 'sub', 'id'):
            if data.get(key) is not None:
                return int(data[key])
    except Exception:
        pass
    return 0


class _Downmix:
    """Opus 48 kHz 立体声/单声道 → 32 kHz 单声道 s16，供浏览器播放链路使用。"""

    def __init__(self, rate=32000):
        self.resampler = None
        self.rate = rate

    def convert(self, frame):
        import av
        import numpy as np
        arr = frame.to_ndarray()
        channels = int(getattr(frame.layout, 'nb_channels', 1) or 1)
        if arr.dtype != np.int16:
            arr = np.clip(arr.astype(np.float64) * 32767.0, -32768, 32767)
        if channels > 1:
            mono = arr.mean(axis=0) if (arr.ndim == 2 and arr.shape[0] == channels) else arr.reshape(-1, channels).mean(axis=1)
        else:
            mono = arr.reshape(-1)
        pcm16 = np.rint(np.clip(mono, -32768, 32767)).astype(np.int16)
        source_rate = int(getattr(frame, 'sample_rate', 0) or 48000)
        if source_rate == self.rate:
            return pcm16.tobytes()
        if self.resampler is None:
            self.resampler = av.AudioResampler(format='s16', layout='mono', rate=self.rate, frame_size=1024)
        out = bytearray()
        # 注意：pcm16 这里是 ndarray，_frame 需要 bytes（len() 语义不同）
        for chunk in self.resampler.resample(_frame(pcm16.tobytes(), source_rate)):
            out.extend(bytes(chunk.planes[0])[:chunk.samples * 2])
        return bytes(out)


def _frame(pcm16, rate):
    import av
    frame = av.AudioFrame(format='s16', layout='mono', samples=len(pcm16) // 2)
    frame.sample_rate = rate
    frame.planes[0].update(pcm16)
    return frame


class HtAccount:
    """一次 HT 账号登录：登录、列房间、进房间。"""

    def __init__(self, username):
        self.username = username
        self.token = ''
        self.uid = 0
        self.display_name = username
        self.channel = None
        self.rooms = {}          # channel_id -> HtRoom（可以同时进多个房间）
        self.active = 0          # 当前正在看的房间；0 = 停在房间列表
        self.chat = None
        self._profiles = {}
        self._recent_text = {}
        self.channel_names = {}
        # 房间文本缓存：未加入/已退出的房间也会收流，先把正文留着，进房后再补上历史
        self.text_history = {}   # channel_id -> [row, ...]（每个房间最多 60 条）
        # 语音回放缓存：voice_id -> {wav, channel_id, at}，只留在内存里
        self.voice_clips = {}
        self.voice_clip_bytes = 0
        self._clip_lock = threading.Lock()

    # ---- 控制面 ---------------------------------------------------------
    def _unary(self, path, request, response_name, timeout=60):
        factory = _classes()
        response_type = factory(response_name)
        method = self.channel.unary_unary(
            path,
            request_serializer=lambda message: message.SerializeToString(),
            response_deserializer=response_type.FromString)
        return method(request, metadata=metadata(self.token), timeout=timeout)

    def _login_sync(self, password):
        classes = _classes()
        self.channel = grpc.secure_channel(HOST, grpc.ssl_channel_credentials())
        grpc.channel_ready_future(self.channel).result(timeout=15)
        login = self._unary('/benshikj.User/Login',
                            classes('LoginRequest')(usernameOrEmail=self.username, password=password),
                            'LoginResult')
        if not login.accessToken:
            code = getattr(login, 'code', 0)
            raise HtCloudError('账号或密码不正确' if code == 1 else '登录失败（服务器未返回令牌）')
        self.token = login.accessToken
        self.uid = uid_from_jwt(self.token)
        try:
            profile = self._unary('/benshikj.User/LoadProfile',
                                  classes('LoadProfileRequest')(loadPhoto=False),
                                  'LoadProfileResult', timeout=30)
            if profile.HasField('data'):
                data = profile.data
                if data.uid:
                    self.uid = int(data.uid)
                name = (data.nickname or data.username or '').strip()
                if name:
                    self.display_name = name
                self._profiles[self.uid] = {'uid': self.uid,
                                            'username': str(data.username or self.username),
                                            'nickname': str(data.nickname or name)}
        except Exception as exc:
            LOG.warning('HT 账号资料读取失败：%s', exc)
        return login

    async def login(self, password):
        await asyncio.to_thread(self._login_sync, password)
        return self.uid, self.display_name

    def _channels_sync(self, query=None):
        classes = _classes()
        if query:
            result = self._unary('/benshikj.IHT/GetChannels',
                                 classes('GetChannelsRequest')(queryText=query, offset=0, limit=50),
                                 'GetChannelsResult')
            rows = [{'id': int(c.id), 'name': c.name, 'mine': False,
                     'passcode': bool(c.hasPasscode), 'users': int(c.userCount)} for c in result.channels]
        else:
            result = self._unary('/benshikj.IHT/GetUserChannels',
                                 classes('GetUserChannelsRequest')(offset=0, limit=100),
                                 'GetUserChannelsResult')
            rows = [{'id': int(c.channelId), 'name': c.name, 'mine': True,
                     'passcode': False, 'users': 0} for c in result.channels]
        for row in rows:
            if row['name']:
                self.channel_names[row['id']] = row['name']
        return rows

    def channel_name(self, channel_id):
        """房间名：优先用列表结果缓存，其次问 GetChannel（自己的房间才有记录）。"""
        channel_id = int(channel_id)
        name = self.channel_names.get(channel_id, '')
        if name:
            return name
        classes = _classes()
        try:
            result = self._unary('/benshikj.IHT/GetChannel',
                                 classes('GetChannelRequest')(channelID=channel_id),
                                 'GetChannelResult', timeout=15)
            if result.HasField('channel') and result.channel.name:
                self.channel_names[channel_id] = str(result.channel.name)
                return self.channel_names[channel_id]
        except Exception as exc:
            LOG.debug('HT 房间名称读取失败 %s: %s', channel_id, exc)
        return ''


    async def channels(self, query=None):
        return await asyncio.to_thread(self._channels_sync, query)

    @property
    def room(self):
        """兼容旧代码：当前激活的房间（停在列表时为 None）。"""
        return self.rooms.get(int(self.active or 0))

    def room_of(self, channel_id):
        return self.rooms.get(int(channel_id or 0))

    def remember_text(self, channel_id, row):
        """把房间文本按房间缓存下来（不依赖是否已加入），供进房后补历史。"""
        channel_id = int(channel_id or 0)
        if not channel_id:
            return []
        rows = self.text_history.get(channel_id)
        if rows is None:
            rows = self.text_history[channel_id] = []
            while len(self.text_history) > 64:
                oldest = next(iter(self.text_history))
                if oldest == channel_id:
                    break
                self.text_history.pop(oldest, None)
        rows.append(dict(row))
        del rows[:-60]
        return rows

    def store_voice_clip(self, channel_id, wav):
        """保存一段语音的 WAV，返回 voice_id；只在内存里，超上限淘汰最旧的。"""
        wav = bytes(wav or b'')
        if not wav:
            return ''
        channel_id = int(channel_id or 0)
        vid = uuid.uuid4().hex[:12]
        with self._clip_lock:
            self.voice_clips[vid] = {'wav': wav, 'channel_id': channel_id,
                                     'at': time.time()}
            self.voice_clip_bytes += len(wav)
            while self.voice_clips and (len(self.voice_clips) > VOICE_CLIP_MAX_COUNT
                                        or self.voice_clip_bytes > VOICE_CLIP_MAX_BYTES):
                old_id = next(iter(self.voice_clips))
                old = self.voice_clips.pop(old_id)
                self.voice_clip_bytes -= len(old.get('wav') or b'')
                # 历史里的对应气泡不再显示成可回放（接口也会 404）
                for row in self.text_history.get(int(old.get('channel_id') or 0), []):
                    if row.get('voice_id') == old_id:
                        row.pop('voice_id', None)
        return vid

    def voice_clip(self, vid):
        with self._clip_lock:
            return self.voice_clips.get(str(vid or ''))

    def close(self):
        for room in list(self.rooms.values()):
            room._shutdown = True
            with room._cond:
                room._cond.notify_all()
            if room.sock is not None:
                try:
                    room.sock.close()
                except OSError:
                    pass
        self.rooms.clear()
        self.active = 0
        with self._clip_lock:
            self.voice_clips.clear()
            self.voice_clip_bytes = 0
        if self.channel is not None:
            try:
                self.channel.close()
            except Exception:
                pass
            self.channel = None

    # ---- 文本消息（IM）--------------------------------------------------
    def open_chat(self, on_message, channel_id=0):
        """订阅官方 IM 流：房间文本走 `IM/ReceiveMessage` 服务端流。"""
        self.close_chat()
        self.chat = HtChat(self, on_message, channel_id)
        self.chat.start()
        return self.chat

    def close_chat(self):
        chat = getattr(self, 'chat', None)
        self.chat = None
        if chat is not None:
            chat.stop()

    def consume_echo(self, text):
        """服务器把消息回灌给自己的流时用它去重（20 秒内）。"""
        stamp = self._recent_text.pop(text, 0)
        return bool(stamp) and time.time() - stamp < 20

    def send_chat(self, text, channel_id):
        """按官方客户端的格式发送：Type=AFSK + BSS（0x20 呼号 / 0x24 正文）。"""
        classes = _classes()
        text = str(text or '').strip()
        if not text:
            raise HtCloudError('文字不能为空')
        callsign = (self.display_name or self.username or 'HT').strip()
        payload = encode_bss(callsign, text)
        # 先登记再发：服务器可能在自己的 RPC 返回前就把副本回灌到接收流
        self._recent_text[text] = time.time()
        try:
            self._unary('/benshikj.IM/SendMessage',
                        classes('SendMessageRequest')(
                            targetType=GROUP_TARGET,
                            target=int(channel_id),
                            data=classes('Message')(type=AFSK_MESSAGE, raw=payload)),
                        'SendMessageResult', timeout=25)
        except Exception:
            self._recent_text.pop(text, None)
            raise


class HtChat:
    """官方 IM 服务端流的读取线程；断线自动重连。"""

    def __init__(self, account, on_message=None, channel_id=0):
        self.account = account
        self.on_message = on_message
        self.channel_id = int(channel_id or 0)
        self._stop = False
        self._stream = None
        self._thread = None
        self.connections = 0
        self.error = ''

    def start(self):
        self._thread = threading.Thread(target=self._reader, name='HtChat', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop = True
        stream = self._stream
        self._stream = None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.cancel()

    def _name_of(self, uid):
        profile = self.account._profiles.get(uid) or {}
        name = profile.get('nickname') or profile.get('username') or ''
        if name or uid <= 0:
            return name or ('用户 %d' % uid)
        try:
            classes = _classes()
            result = self.account._unary('/benshikj.User/GetPublicProfile',
                                         classes('UserPublicProfileRequest')(uid=uid, syncAt=0),
                                         'UserPublicProfileResult', timeout=15)
            if result.HasField('data'):
                profile = {'uid': uid,
                           'username': str(result.data.username or ''),
                           'nickname': str(result.data.nickname or '')}
                self.account._profiles[uid] = profile
                return profile['nickname'] or profile['username'] or ('用户 %d' % uid)
        except Exception as exc:
            LOG.debug('HT 文本发送者资料读取失败 uid=%s: %s', uid, exc)
        return '用户 %d' % uid

    def _requests(self, factory):
        """双向流要保持请求侧打开：官方客户端也不发有意义的负载，但不会半关闭。"""
        yield factory('ReceiveMessageRequest')()
        while not self._stop:
            time.sleep(1.0)

    def _reader(self):
        classes = _classes()
        while not self._stop:
            try:
                stream = self.account.channel.stream_stream(
                    '/benshikj.IM/ReceiveMessage',
                    request_serializer=lambda message: message.SerializeToString(),
                    response_deserializer=classes('ReceiveMessageResult').FromString)
                self._stream = stream
                self.connections += 1
                LOG.info('HT 文本流已连接（第 %d 次，房间 %s）', self.connections, self.channel_id or '-')
                for result in stream(self._requests(classes), metadata=metadata(self.account.token)):
                    if self._stop:
                        break
                    target = int(result.target)
                    target_type = int(result.targetType)
                    # 私聊不显示；channel_id 为 0 时代表“多房间模式”，由调用方按房间分发
                    if target_type == USER_TARGET:
                        continue
                    if self.channel_id and target != self.channel_id:
                        continue
                    kind = int(result.data.type)
                    callsign = ''
                    if kind == AFSK_MESSAGE:
                        parsed = decode_bss(result.data.raw)
                        text = parsed.get('text', '')
                        callsign = parsed.get('callsign', '')
                    elif kind == TEXT_MESSAGE:
                        text = message_text(result.data)
                    else:
                        continue
                    if not text:
                        continue
                    uid = int(result.source)
                    is_self = uid == int(self.account.uid)
                    if is_self and self.account.consume_echo(text):
                        continue
                    row = {'uid': uid, 'name': callsign or self._name_of(uid), 'text': text,
                           'target': target, 'at': time.time(),
                           'self': is_self}
                    LOG.info('HT 文本 %s(%s) -> 房间 %s：%s', row['name'], uid, target, text[:80])
                    if self.on_message is not None:
                        with contextlib.suppress(Exception):
                            self.on_message(row)
            except Exception as exc:
                if not self._stop:
                    self.error = str(exc)
                    LOG.warning('HT 文本接收中断：%s', exc)
            if self._stop:
                break
            time.sleep(2.0)


class HtRoom:
    """一个已加入的房间：UDP 语音收发 + 成员快照。"""

    def __init__(self, account, channel_id, channel_name, passcode=0,
                 on_audio=None, on_level=None):
        self.account = account
        self.channel_id = int(channel_id)
        self.channel_name = (channel_name or '').strip()
        self.passcode = int(passcode or 0)
        self.on_audio = on_audio
        self.on_level = on_level
        self.parm = None
        self.remote = None
        self.sock = None
        self.ssrc = random.randint(1, 0x7FFFFFFF)
        self.seq = random.randint(0, 0xFFFF)
        self.priority = 0
        self.encoder = None
        self.decoder = None
        self.downmix = _Downmix()
        self.tx_buffer = bytearray()
        self.tx_active = False
        self._stop_flush = False      # 松开 PTT：由发送线程补淡出+静音收尾
        self._last_sample = 0         # 最后一帧的最后一个样本，用于淡出起点
        self.tx_timestamp = random.randint(0, 0xFFFFFFFF)
        self.last_audio_at = 0.0
        self.tx_thread = None
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._shutdown = False
        self._loop = None
        self.members = []
        self.rx_sender = ''
        self.rx_active = False
        self.rx_last_at = 0.0
        # ---- 语音段落（聚合成聊天气泡）----
        self.voice_sender = ''       # 本段说话人呼号
        self.voice_uid = 0
        self.voice_packets = 0       # 本段收到的 RTP 包数（×20 ms = 时长）
        self.voice_bytes = 0
        self.tx_voice_bytes = 0      # 本轮上行累计的 PCM 字节（松开时结算成气泡）
        self.tx_voice_started_at = 0.0  # 本轮第一帧上行的时刻（排障：回采检测）
        self._own_voice_at = 0.0     # 刚生成过自己的上行气泡，用于吞掉服务端回灌的副本
        # 气泡回放的 PCM：下行一段、上行一轮各留一份，结算时打包成 WAV
        self._voice_pcm = bytearray()
        self._own_pcm = bytearray()
        self.last_heartbeat = 0.0
        self.bit_rates = 32000
        self.is_owner = False
        # ---- 语音流量计数（现场排障用：收/发过多少个 RTP 包）----
        self.rx_packets = 0
        self.rx_bytes = 0
        self.tx_packets = 0
        self.rx_last_packet_at = 0.0
        self.decoded_frames = 0
        # ---- 多房间会话状态（列表页用）----
        self.active = False      # 只有当前房间解码/播放语音，其余房间只保持在线
        self.muted = False
        self.unread = 0
        self.messages = []       # 本房间最近 120 条文本
        self.last_at = 0.0
        self.last_text = ''
        self.last_from = ''

    def set_active(self, value):
        """切换是否在“当前房间”：不在的房间不解码语音（省 CPU，也不混音）。"""
        value = bool(value)
        if value == self.active:
            return
        self.active = value
        if not value:
            if self.rx_active:
                # 切走时这一段已经说完了：照样结算，别丢了一条语音
                self._close_voice()
            self.rx_active = False
            self.rx_sender = ''

    def touch(self, row):
        """记录最后一条消息，供房间列表显示预览。"""
        self.last_at = float(row.get('at') or time.time())
        if row.get('kind') == 'voice':
            self.last_text = '[语音] %s″' % row.get('seconds', '')
        else:
            self.last_text = str(row.get('text') or '')
        self.last_from = str(row.get('name') or '')
        self.messages.append(row)
        del self.messages[:-120]

    # ---- 加入 / 退出 ----------------------------------------------------
    def _join_sync(self):
        classes = _classes()
        try:
            self.account._unary('/benshikj.IHT/JoinChannel',
                                classes('JoinChannelRequest')(channelID=self.channel_id,
                                                              passcode=self.passcode),
                                'JoinChannelResult')
        except Exception as exc:
            detail = getattr(exc, 'details', lambda: str(exc))()
            raise HtCloudError('进入房间失败：%s' % detail)
        if not self.channel_name or self.channel_name.isdigit():
            self.channel_name = self.account.channel_name(self.channel_id) or '' 
        self.parm = self.account._unary(
            '/benshikj.IHT/GetChannelConnectionParm',
            classes('GetChannelConnectionParmRequest')(channelID=self.channel_id),
            'GetChannelConnectionParmResult')
        if not self.parm.ip or not self.parm.port:
            raise HtCloudError('服务器没有返回语音地址')
        self.bit_rates = int(self.parm.bitRates or 32000)
        if self.parm.HasField('auth'):
            self.priority = int(self.parm.auth.callPriority or 0)
        self.remote = (self.parm.ip, int(self.parm.port))
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(('0.0.0.0', 0))
        self.sock.settimeout(0.5)
        self._send_heartbeat()
        self.members = self._members_sync()

    def _members_sync(self):
        classes = _classes()
        result = self.account._unary('/benshikj.IHT/GetChannelMembers',
                                     classes('GetChannelMembersRequest')(channelID=self.channel_id),
                                     'GetChannelMembersResult', timeout=30)
        owner = int(result.ownUserID or 0)
        self.is_owner = owner > 0 and owner == self.account.uid
        rows = []
        for member in result.members[:40]:
            uid = int(member.userID)
            profile = self.account._profiles.get(uid) or {}
            if not profile and uid > 0:
                profile = self._profile_sync(uid)
            rows.append({'uid': uid,
                         'name': profile.get('nickname') or profile.get('username') or ('用户 %d' % uid),
                         'admin': bool(member.isAdmin),
                         'owner': uid == owner,
                         'self': uid == self.account.uid})
        rows.sort(key=lambda row: (not row['owner'], not row['self'], row['name']))
        return rows

    def _profile_sync(self, uid):
        classes = _classes()
        try:
            result = self.account._unary('/benshikj.User/GetPublicProfile',
                                         classes('UserPublicProfileRequest')(uid=uid, syncAt=0),
                                         'UserPublicProfileResult', timeout=15)
            if result.HasField('data'):
                data = result.data
                profile = {'uid': uid,
                           'username': str(data.username or ''),
                           'nickname': str(data.nickname or '')}
                self.account._profiles[uid] = profile
                return profile
        except Exception as exc:
            LOG.debug('HT 成员资料读取失败 uid=%s: %s', uid, exc)
        return {}

    async def join(self):
        self._loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._join_sync)
        threading.Thread(target=self._rx_worker, name='HtRoomRx', daemon=True).start()
        self.tx_thread = threading.Thread(target=self._tx_worker, name='HtRoomTx', daemon=True)
        self.tx_thread.start()
        return {'id': self.channel_id, 'name': self.channel_name, 'members': self.members,
                'owner': self.is_owner, 'bit_rates': self.bit_rates}

    async def refresh_members(self):
        self.members = await asyncio.to_thread(self._members_sync)
        return self.members

    def _send_heartbeat(self):
        try:
            self.sock.sendto(heartbeat_packet(self.account.uid), self.remote)
            self.last_heartbeat = time.monotonic()
        except OSError as exc:
            LOG.debug('HT 心跳发送失败：%s', exc)

    def _quit_sync(self):
        try:
            classes = _classes()
            self.account._unary('/benshikj.IHT/QuitChannel',
                                classes('QuitChannelRequest')(channelID=self.channel_id),
                                'QuitChannelResult', timeout=15)
        except Exception as exc:
            LOG.warning('退出 HT 房间失败：%s', exc)

    # ---- 收 --------------------------------------------------------------
    def _rx_worker(self):
        import av
        decoder = av.CodecContext.create('libopus', 'r')
        while not self._shutdown:
            now = time.monotonic()
            if now - self.last_heartbeat >= HEARTBEAT_SECONDS:
                self._send_heartbeat()
            if self.rx_active and now - self.rx_last_at > VOICE_IDLE_SECONDS:
                # 一段说完：先结算成语音气泡，再通知前端收起「正在讲话」
                self.rx_active = False
                self.rx_sender = ''
                self._close_voice()
                self._notify({'type': 'room_voice', 'event': 'end',
                              'channel_id': self.channel_id})
            try:
                data, _ = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            payload = rtp_payload(data)
            if not payload:
                continue
            # 计数放在 active 判断之前：能区分「房间里没人讲话」和
            # 「包到了但当前房间不播放」，现场只看这一行日志即可
            self.rx_packets += 1
            self.rx_bytes += len(payload)
            self.rx_last_packet_at = time.monotonic()
            if self.rx_packets == 1 or self.rx_packets % 500 == 0:
                LOG.info('HT 房间音频：%s（%s）已收 %s 包 / %s KB%s',
                         self.channel_name or '房间', self.channel_id, self.rx_packets,
                         self.rx_bytes // 1024, '' if self.active else '（非当前房间，未播放）')
            nbss = nbss_from_packet(data)
            sender = str(nbss.get('From') or '').strip()
            # 分段只看包头，不解码：后台房间也要有完整的语音气泡记录
            self._track_voice(sender, int(nbss.get('Uid') or 0), len(payload))
            if not self.active:
                # 不在当前房间：保持在线（心跳）但不解码，避免多房间同时解码烧 CPU
                continue
            try:
                for frame in decoder.decode(av.Packet(payload)):
                    self.decoded_frames += 1
                    pcm = self.downmix.convert(frame)
                    if pcm:
                        # 一边实时送给浏览器播放，一边按段攒起来，松开/静默后做成可回放的气泡
                        self._append_voice_pcm(pcm)
                    if pcm and self.on_audio is not None and self._loop is not None:
                        asyncio.run_coroutine_threadsafe(self.on_audio(pcm), self._loop)
            except Exception as exc:
                LOG.debug('HT 房间音频解码失败：%s', exc)

    def _append_voice_pcm(self, pcm):
        if not pcm:
            return
        cap = VOICE_PCM_RATE * 2 * VOICE_PCM_MAX_SECONDS
        with self._lock:
            if len(self._voice_pcm) < cap:
                self._voice_pcm.extend(pcm[:cap - len(self._voice_pcm)])

    def _store_clip(self, row, pcm):
        """把一段 PCM 存成可回放的语音片段，成功就把 voice_id 写进气泡行。"""
        if len(pcm) < VOICE_PCM_RATE * 2 * 0.1:      # 不足 0.1 秒不存
            return row
        store = getattr(self.account, 'store_voice_clip', None)
        if store is None:
            return row
        try:
            vid = store(self.channel_id, wav_bytes(pcm))
        except Exception as exc:
            LOG.warning('HT 语音片段保存失败：%s', exc)
            return row
        if vid:
            row['voice_id'] = vid
        return row

    def _notify(self, event):
        if self.on_level is not None and self._loop is not None:
            asyncio.run_coroutine_threadsafe(self.on_level(event), self._loop)

    # ---- 语音段落 -> 聊天气泡 -------------------------------------------
    def _track_voice(self, sender, uid, size):
        """按包累计一段语音；静默超时或换人后由 _close_voice 结算成一条气泡。"""
        sender = sender or ''
        if self.rx_active and ((sender and sender != self.rx_sender)
                               or (uid and self.voice_uid and uid != self.voice_uid)):
            # 换人：上一段立刻结算，别把两个人并成一条
            self._close_voice()
            self.rx_active = False
        if not self.rx_active:
            self.rx_active = True
            self.rx_sender = sender or 'HT'
            self.voice_sender = self.rx_sender
            self.voice_uid = uid
            self.voice_packets = 0
            self.voice_bytes = 0
            with self._lock:
                self._voice_pcm = bytearray()
            self._notify({'type': 'room_voice', 'event': 'start',
                          'from': self.rx_sender, 'channel_id': self.channel_id})
        self.rx_last_at = time.monotonic()
        self.voice_packets += 1
        self.voice_bytes += size

    def _close_voice(self):
        """把刚说完的一段聚合成语音气泡：时长按收到的包数算（一包 20 ms）。"""
        packets = self.voice_packets
        sender, uid = self.voice_sender, self.voice_uid
        self.voice_packets = 0
        self.voice_bytes = 0
        self.voice_sender = ''
        self.voice_uid = 0
        with self._lock:
            pcm = bytes(self._voice_pcm)
            self._voice_pcm = bytearray()
        if packets < VOICE_MIN_PACKETS:
            return None
        row = {'kind': 'voice', 'text': '',
               'seconds': round(packets * VOICE_PACKET_SECONDS, 1),
               'uid': uid, 'name': sender or '房间成员',
               'self': bool(uid) and uid == int(getattr(self.account, 'uid', 0) or 0),
               'at': time.time(), 'target': self.channel_id, 'channel_id': self.channel_id}
        if row['self'] and time.time() - self._own_voice_at < 8:
            # 服务端把自己上行回灌了：气泡已由 _flush_own_voice 生成，别出现两条
            self._own_voice_at = 0.0
            return None
        self._store_clip(row, pcm)
        self._notify({'type': 'room_chat', 'message': row, 'channel_id': self.channel_id})
        return row

    def _flush_own_voice(self):
        """上行结束：把这一轮说话的时长结算成自己的语音气泡。"""
        with self._lock:
            seconds = self.tx_voice_bytes / float(UPLINK_BYTES_PER_SECOND)
            self.tx_voice_bytes = 0
            pcm = bytes(self._own_pcm)
            self._own_pcm = bytearray()
        if self._shutdown or seconds < 0.3:
            return None
        row = {'kind': 'voice', 'text': '', 'seconds': round(seconds, 1),
               'uid': int(getattr(self.account, 'uid', 0) or 0),
               'name': str(getattr(self.account, 'display_name', '') or '我'),
               'self': True, 'at': time.time(),
               'target': self.channel_id, 'channel_id': self.channel_id}
        self._own_voice_at = time.time()
        self._store_clip(row, pcm)
        self._notify({'type': 'room_chat', 'message': row, 'channel_id': self.channel_id})
        return row

    # ---- 发 --------------------------------------------------------------
    def push_uplink(self, pcm32):
        """浏览器上行 32 kHz s16 单声道 PCM。"""
        if not pcm32 or self._shutdown:
            return
        if len(pcm32) % 2:
            pcm32 = pcm32[:-1]
        with self._cond:
            self.last_audio_at = time.perf_counter()
            if not self.tx_voice_started_at:
                self.tx_voice_started_at = self.last_audio_at
            if not self.tx_voice_bytes:
                # 新一轮 PTT：上行 PCM 从零攒，松开后做成自己的气泡回放
                self._own_pcm = bytearray()
            cap = VOICE_PCM_RATE * 2 * VOICE_PCM_MAX_SECONDS
            if len(self._own_pcm) < cap:
                self._own_pcm.extend(pcm32[:cap - len(self._own_pcm)])
            self.tx_buffer.extend(pcm32)
            self.tx_voice_bytes += len(pcm32)   # 松开时换算成这条语音气泡的时长
            if len(pcm32) >= 2:
                self._last_sample = int.from_bytes(pcm32[-2:], 'little', signed=True)
            self._cond.notify_all()

    def _encode(self, pcm48):
        import av
        if self.encoder is None:
            self.encoder = av.CodecContext.create('libopus', 'w')
            self.encoder.sample_rate = 48000
            self.encoder.layout = 'mono'
            self.encoder.format = 's16'
            self.encoder.bit_rate = max(8000, min(64000, int(self.bit_rates or 32000)))
            self.encoder.open()
        frame = _frame(pcm48, 48000)
        return [bytes(packet) for packet in self.encoder.encode(frame)]

    def _send_packet(self, payload, extension=None):
        if self.sock is None:
            return
        try:
            self.sock.sendto(rtp_packet(self.seq, self.tx_timestamp, self.ssrc, payload, extension), self.remote)
        except OSError as exc:
            LOG.debug('HT 房间上行发送失败：%s', exc)
            return
        self.seq = (self.seq + 1) & 0xFFFF
        self.tx_timestamp = (self.tx_timestamp + 960) & 0xFFFFFFFF

    def _tail_pcm(self):
        """松开 PTT 的收尾音频：从最后样本线性淡出 + 几帧真静音（48 kHz s16）。"""
        last = max(-32768, min(32767, int(getattr(self, '_last_sample', 0) or 0)))
        samples = bytearray()
        span = max(1, TAIL_FADE_SAMPLES - 1)   # 最后一个样本正好落到 0
        for index in range(TAIL_FADE_SAMPLES):
            value = int(last * (1.0 - index / float(span)))
            samples += int(value).to_bytes(2, 'little', signed=True)
        samples += b'\x00\x00' * (TAIL_FADE_SAMPLES * TAIL_SILENCE_FRAMES)
        return bytes(samples)

    def _tail_payloads(self):
        pcm = self._tail_pcm()
        size = TAIL_FADE_SAMPLES * 2
        payloads = []
        for offset in range(0, len(pcm), size):
            payloads.extend(self._encode(pcm[offset:offset + size]))
        return payloads

    def _nbss_extension(self):
        nbss = {'Uid': self.account.uid}
        if self.priority:
            nbss['CallPriority'] = self.priority
        if self.account.display_name:
            nbss['From'] = self.account.display_name
        return nbss_extension(nbss)

    def _finish_transmission(self):
        """发送线程侧收尾：淡出 → 静音 → 控制包，别让对端把尾音外推。"""
        with self._cond:
            self._stop_flush = False
        try:
            extension = self._nbss_extension()
            for payload in self._tail_payloads():
                self._send_packet(payload, extension)
                self.tx_packets += 1
        except Exception as exc:
            LOG.debug('HT 房间上行收尾失败：%s', exc)
        self.tx_active = False
        self._send_packet(b'', control_extension(1))
        self._flush_own_voice()

    def _tx_worker(self):
        """每 20 ms 发一包，先把 32 kHz 缓冲升到 48 kHz。"""
        import av
        resampler = av.AudioResampler(format='s16', layout='mono', rate=48000, frame_size=960)
        pending = bytearray()
        next_tick = time.perf_counter()
        while not self._shutdown:
            if self._stop_flush:
                pending.clear()          # 残留的半帧直接丢，别在控制包之后再冒出来
                self._finish_transmission()
                next_tick = time.perf_counter()
                continue
            with self._cond:
                if not self.tx_buffer and len(pending) < 1920:
                    if self.tx_active and time.perf_counter() - self.last_audio_at > TX_STOP_AFTER:
                        self._stop_transmission()
                    self._cond.wait(0.02)
                    next_tick = time.perf_counter()
                    continue
                chunk = b''
                if self.tx_buffer:
                    chunk = bytes(self.tx_buffer[:1280])  # 20 ms @ 32 kHz
                    del self.tx_buffer[:len(chunk)]
            if chunk:
                for out in resampler.resample(_frame(chunk, 32000)):
                    pending.extend(bytes(out.planes[0])[:out.samples * 2])
            while len(pending) >= 1920:
                block = bytes(pending[:1920])
                del pending[:1920]
                try:
                    packets = self._encode(block)
                except Exception as exc:
                    LOG.warning('HT 房间 Opus 编码失败：%s', exc)
                    continue
                if packets and not self.tx_active:
                    self.tx_active = True
                extension = self._nbss_extension()
                for packet in packets:
                    self._send_packet(packet, extension)
                    self.tx_packets += 1
                if self.tx_packets == 1 or self.tx_packets % 500 == 0:
                    LOG.info('HT 房间上行：%s（%s）已发 %s 包',
                             self.channel_name or '房间', self.channel_id, self.tx_packets)
                now = time.perf_counter()
                next_tick += 0.020
                delay = next_tick - now
                if delay > 0:
                    time.sleep(delay)
                elif delay < -0.100:
                    next_tick = now

    def _stop_transmission(self):
        """松开 PTT：交给发送线程补淡出+静音再收尾（直接断流会被对端 PLC 拖出尾音）。"""
        # 诊断：按住的时长 vs 真正上行进去的音频时长。音频明显更长 = 扬声器
        # 放出来的房间声音被同一个麦克风回采了（半双工没生效）。
        hold = time.perf_counter() - (self.tx_voice_started_at or time.perf_counter())
        seconds = self.tx_voice_bytes / float(UPLINK_BYTES_PER_SECOND)
        if seconds >= 0.2:
            LOG.info('HT 上行收尾：%s（id=%s）按住 %.1f s / 上行音频 %.1f s %s',
                     self.channel_name or '房间', self.channel_id, hold, seconds,
                     '· 上行比按住长，疑似扬声器回采' if seconds > hold + 0.6 else '· 长度正常')
        self.tx_voice_started_at = 0.0
        if not self.tx_active and not self._stop_flush:
            with self._cond:
                self.tx_buffer.clear()
            return
        with self._cond:
            self.tx_buffer.clear()
            self._stop_flush = True
            self._cond.notify_all()

    async def close(self):
        self.tx_voice_bytes = 0     # 退出房间不为最后半句话补气泡
        self._stop_transmission()
        # 给发送线程 200 ms 把收尾帧发完，再停线程
        for _ in range(10):
            if not self._stop_flush:
                break
            await asyncio.sleep(0.02)
        self._shutdown = True
        with self._cond:
            self._cond.notify_all()
        if self.tx_thread is not None:
            self.tx_thread.join(timeout=1.0)
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        if self.account is not None:
            await asyncio.to_thread(self._quit_sync)
