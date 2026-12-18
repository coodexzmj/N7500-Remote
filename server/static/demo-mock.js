/* N7500 demo backend: the shared page runs against this fake device so the
   UI can be explored without touching a real radio. Loaded only on /demo. */
(function () {
  if (window.__n7500Demo) return;
  window.__n7500Demo = true;
  document.title = '[演示] ' + document.title;

  const ch = (id, name, rx, tx) => ({
    id, name, rx, tx, tx_disable: false, power: 'high', power_locked: false,
    frequency_locked: false, rx_sub_audio: '88.5', tx_sub_audio: null, empty: !name
  });
  const state = {
    channels: [
      ch(0, '演示中继', 439.125, 431.725),
      ch(1, '演示直频', 438.5, 438.5),
      ch(2, '演示备频', 145.1, 145.1),
      ch(3, '', 0, 0)
    ],
    settings: { channel_a: 0, channel_b: 1, selected_vfo: 1, dual_watch: true, tail_elim: true, scan: false },
    single_watch_side: 'A',
    regions: { '0': '演示' },
    recording: true, txEnabled: true, ptt: false, squelch: 3, battery: { voltage: 7.42, percent: 80 },
    monitor: { enabled: false, available: true, analyzing: false, error: '', event_count: 0,
               frequency: 144.64, latest: {}, events: [], history: [] },
    bss: { length: 50, max_fwd_times: 0, time_to_live: 0, ptt_release_send_location: false,
           ptt_release_send_id_info: true, ptt_release_send_bss_user_id: true,
           should_share_location: false, send_pwr_voltage: false, packet_format: 0,
           allow_position_check: false, smart_beacon_en: false, mic_e_en: false,
           send_id_by_aprs: false, location_share_interval: 300, bss_user_id: 0,
           ptt_release_id_info: 'AF77', beacon_message: '', aprs_symbol: '', aprs_callsign: '',
           aprs_ssid: 0, smart_beacon_min_interval: 0, smart_beacon_max_interval: 0 },
    operation: null
  };

  function snapshot() {
    const dual = !!state.settings.dual_watch;
    const active = dual ? (state.settings.selected_vfo === 2 ? state.settings.channel_b : state.settings.channel_a)
                        : state.settings.channel_a;
    const txSide = dual ? (state.settings.selected_vfo === 2 ? 'B' : 'A') : (state.single_watch_side === 'B' ? 'B' : 'A');
    return {
      type: 'status', connected: true, ready: true, tx_enabled: state.txEnabled, remote_ptt: false,
      recording: state.recording, error: '',
      radio: { is_in_rx: true, squelch_open: Math.random() > .5, is_in_tx: state.ptt,
               selected_vfo: state.settings.selected_vfo, dual_watch: dual,
               channel: dual ? state.settings.channel_a : active, rssi_raw: 4 + Math.round(Math.random() * 8) },
      info: { channel_count: state.channels.length, support_medium_power: true, firmware: '0.2.36-demo', regions: state.regions },
      settings: state.settings,
      active_channel: active, dual_watch: dual, single_watch_side: state.single_watch_side,
      tx_channel: active, tx_side: txSide,
      rx_channel: dual ? state.settings.channel_a : null, rx_side: dual ? 'A' : null,
      operation: state.operation,
      channel_count: state.channels.length, regions: state.regions,
      channels: state.channels,
      monitor: Object.assign({}, state.monitor),
      battery: { voltage: state.battery.voltage, percent: state.battery.percent, at: Date.now() / 1000 }
    };
  }

  function systemInfo() {
    return {
      server: { online: true, version: '0.2.36-demo', uptime_seconds: 3600 + Math.floor(Date.now() / 1000) % 86400,
                lan_url: 'demo://local', current_url: location.origin },
      gateway: { connected: true, ready: true, protocol: 1 },
      radio: { ptt_active: state.ptt, recording: state.recording, tx_enabled: state.txEnabled },
      tailscale: { installed: true, running: true, online: true, hostname: 'demo-n1',
                   ips: ['100.64.0.1'], serve_enabled: true, backend_state: 'Running', state_label: '在线（演示）' }
    };
  }

  const FAKE_RECORDINGS = [
    { name: '20261208T120500-rx-dddddddd.wav', size: 372000, duration_seconds: 36.4, protected: true, kept: false,
      source: { side: 'A', channel_id: 0, channel_name: '演示中继' } },
    { name: '20261208T120000-rx-aaaaaaaa.wav', size: 64000, duration_seconds: 12.5, protected: false, kept: false,
      source: { side: 'A', channel_id: 0, channel_name: '演示中继' } },
    { name: '20261208T115500-rx-bbbbbbbb.wav', size: 96000, duration_seconds: 18.2, protected: false, kept: false,
      source: { side: 'B', channel_id: 1, channel_name: '演示直频' } },
    { name: '20261208T115000-tx-cccccccc.wav', size: 32000, duration_seconds: 6.4, protected: false, kept: false,
      source: { side: 'TX', channel_id: 0, channel_name: '演示中继' } }
  ];

  // 演示用的尾音信令分析结果：超过 30 秒的录音演示 BSS 解码结果，其余演示未检测到
  function fakeSignal(item) {
    if (!item) return { detected: false, summary: '未检测到尾音信令', events: [], analyzed_seconds: 3, tail_seconds: 3 };
    if (item.protected) {
      return {
        detected: true, summary: 'BSS 来源呼号 AF77 · 消息 AF77',
        events: [{ kind: 'bss', title: 'BSS', summary: 'BSS 来源呼号 AF77 · 消息 AF77',
                   detail: 'AF77', raw: '010520414637370121052441463737' }],
        analyzed_seconds: 3, tail_seconds: 3
      };
    }
    return { detected: false, summary: '未检测到尾音信令', events: [], analyzed_seconds: 3, tail_seconds: 3 };
  }

  function fakeWav(seconds) {
    const rate = 16000, frames = Math.floor(rate * Math.min(2, seconds)), data = new ArrayBuffer(44 + frames * 2);
    const view = new DataView(data);
    const text = (offset, value) => { for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); };
    text(0, 'RIFF'); view.setUint32(4, 36 + frames * 2, true); text(8, 'WAVEfmt ');
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, 'data');
    view.setUint32(40, frames * 2, true);
    for (let i = 0; i < frames; i++) {
      const envelope = Math.min(1, i / (rate * .02));
      view.setInt16(44 + i * 2, Math.round(Math.sin(2 * Math.PI * 600 * i / rate) * 6000 * envelope), true);
    }
    return data;
  }

  // ---- 演示房间：让人在演示页里就能看到房间列表、成员和语音气泡 ----
  const DEMO_ROOM_ID = 204;
  const DEMO_ROOM_NAME = '演示房间 · 204';
  const DEMO_HT = { username: 'demo_ht', name: '演示账号', uid: 118210 };
  const DEMO_MEMBERS = [
    { uid: DEMO_HT.uid, name: DEMO_HT.name, self: true, owner: true, admin: false },
    { uid: 118211, name: 'BH1ABC', self: false, owner: false, admin: true },
    { uid: 118212, name: 'BD4XYZ', self: false, owner: false, admin: false },
    { uid: 118213, name: 'BG5QWE', self: false, owner: false, admin: false }
  ];
  const DEMO_CHANNELS = [
    { id: DEMO_ROOM_ID, name: DEMO_ROOM_NAME, members: 4, owner: 'BH1ABC', joined: true },
    { id: 517, name: '演示房间 · 517', members: 2, owner: 'BD4XYZ', joined: false },
    { id: 318, name: '演示房间 · 318', members: 6, owner: 'BG5QWE', joined: false }
  ];
  const demoNow = () => Date.now() / 1000;
  let demoLoggedIn = true;
  const demoRoom = {
    muted: false,
    messages: [
      { kind: 'text', text: '演示房间：这里的文字和语音都是假的，用来预览界面。',
        uid: 118211, name: 'BH1ABC', self: false, at: demoNow() - 150 },
      { kind: 'text', text: '收到，信号 59，网页这边语音很清楚。',
        uid: 118212, name: 'BD4XYZ', self: false, at: demoNow() - 120 },
      { kind: 'voice', text: '', seconds: 2.4, uid: 118211, name: 'BH1ABC', self: false, at: demoNow() - 90,
        voice_id: 'demo-voice-1' },
      { kind: 'text', text: '手机 HT App 和网页可以互通，房间链路没问题。',
        uid: 118213, name: 'BG5QWE', self: false, at: demoNow() - 45 },
      { kind: 'voice', text: '', seconds: 1.8, uid: DEMO_HT.uid, name: DEMO_HT.name, self: true, at: demoNow() - 12,
        voice_id: 'demo-voice-2' }
    ]
  };
  // 演示页的语音气泡也能点着听：合成一段 520 Hz 的短音 WAV（32 kHz 单声道 s16）
  function demoVoiceWav(seconds) {
    const rate = 32000;
    const total = Math.floor(rate * Math.max(0.4, Math.min(6, Number(seconds) || 1)));
    const bytes = new Uint8Array(44 + total * 2);
    const view = new DataView(bytes.buffer);
    const text = (offset, value) => { for (let i = 0; i < value.length; i += 1) bytes[offset + i] = value.charCodeAt(i); };
    text(0, 'RIFF'); view.setUint32(4, 36 + total * 2, true); text(8, 'WAVE'); text(12, 'fmt ');
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true);
    view.setUint16(34, 16, true); text(36, 'data'); view.setUint32(40, total * 2, true);
    for (let i = 0; i < total; i += 1) {
      const t = i / rate;
      const fade = Math.min(1, i / 500) * Math.min(1, (total - i) / 1200);
      view.setInt16(44 + i * 2, Math.round(Math.sin(2 * Math.PI * 520 * t) * 9000 * fade), true);
    }
    return bytes;
  }
  const demoPreview = row => row.kind === 'voice'
    ? '[语音] ' + row.seconds + '″'
    : String(row.text || '');

  function demoRoomRow() {
    const last = demoRoom.messages[demoRoom.messages.length - 1] || null;
    return {
      id: DEMO_ROOM_ID, name: DEMO_ROOM_NAME, joined: true, active: true,
      muted: demoRoom.muted, unread: 0, owner: true, members: DEMO_MEMBERS,
      bit_rates: 0, rx_packets: 486, tx_packets: 92, decoded_frames: 486,
      last_text: last ? demoPreview(last) : '', last_from: last ? last.name : '',
      last_at: last ? last.at : 0
    };
  }

  function demoRoomState() {
    const room = demoLoggedIn ? demoRoomRow() : {
      joined: false, id: 0, name: '', owner: false, members: [], bit_rates: 0,
      muted: false, unread: 0, active: false, rx_packets: 0, tx_packets: 0,
      decoded_frames: 0, last_text: '', last_from: '', last_at: 0
    };
    return {
      available: true, demo: true,
      login: { logged_in: demoLoggedIn, username: demoLoggedIn ? DEMO_HT.username : '',
               name: demoLoggedIn ? DEMO_HT.name : '', uid: demoLoggedIn ? DEMO_HT.uid : 0 },
      rooms: demoLoggedIn ? [room] : [], active: demoLoggedIn ? DEMO_ROOM_ID : 0, room,
      chat: { ready: demoLoggedIn, error: '',
              messages: demoLoggedIn ? demoRoom.messages.slice(-60) : [] },
      remember: {}
    };
  }

  function demoRoomSay(text) {
    const row = { kind: 'text', text: String(text || '').trim(), uid: DEMO_HT.uid, name: DEMO_HT.name,
                  self: true, target: DEMO_ROOM_ID, channel_id: DEMO_ROOM_ID, at: demoNow() };
    if (!row.text) return null;
    demoRoom.messages.push(row);
    return row;
  }
  function demoBody(options) {
    try { return JSON.parse((options && options.body) || '{}'); } catch (error) { return {}; }
  }

  const realFetch = window.fetch ? window.fetch.bind(window) : null;
  // 演示页没有后端：登录、身份和账号列表都假装成一台演示电台。
  const DEMO_IDENTITY = { username: 'demo', role: 'owner', perms: { ptt: true, settings: true } };
  const DEMO_USERS = [
    { name: 'demo', role: 'owner', perms: { ptt: true, settings: true }, disabled: false, created: null, last_login: null },
    { name: '值机-可发射', role: 'user', perms: { ptt: true, settings: false }, disabled: false, created: null, last_login: null },
    { name: '访客-只收听', role: 'user', perms: { ptt: false, settings: false }, disabled: false, created: null, last_login: null }
  ];
  const jsonOut = body => new Response(JSON.stringify(body),
    { status: 200, headers: { 'Content-Type': 'application/json' } });
  window.fetch = function (url, options) {
    const path = String(url || '');
    if (path.startsWith('/login')) return Promise.resolve(jsonOut(DEMO_IDENTITY));
    if (path.startsWith('/logout')) return Promise.resolve(jsonOut({ ok: true }));
    if (path.startsWith('/api/me')) return Promise.resolve(jsonOut(DEMO_IDENTITY));
    if (path.startsWith('/api/users')) return Promise.resolve(jsonOut({ users: DEMO_USERS, me: DEMO_IDENTITY }));
    if (path.startsWith('/api/password')) return Promise.resolve(jsonOut({ ok: true, message: '演示页不会真的改密码' }));
    if (path.startsWith('/api/htroom/state')) return Promise.resolve(jsonOut(demoRoomState()));
    if (path.startsWith('/api/htroom/voice/')) {
      const vid = decodeURIComponent(path.slice('/api/htroom/voice/'.length).split('?')[0] || '');
      const row = demoRoom.messages.find(item => item.kind === 'voice' && item.voice_id === vid);
      if (!row) return Promise.resolve(new Response('这段语音已过期或不存在',
        { status: 404, headers: { 'Content-Type': 'text/plain; charset=utf-8' } }));
      return Promise.resolve(new Response(demoVoiceWav(row.seconds),
        { status: 200, headers: { 'Content-Type': 'audio/wav' } }));
    }
    if (path.startsWith('/api/htroom/chat')) {
      const row = demoRoomSay(demoBody(options).text);
      return Promise.resolve(jsonOut({ ok: !!row, demo: true, message: row }));
    }
    if (path.startsWith('/api/htroom/channels')) return Promise.resolve(jsonOut({ channels: DEMO_CHANNELS, demo: true }));
    if (path.startsWith('/api/htroom/members')) return Promise.resolve(jsonOut({ members: DEMO_MEMBERS, demo: true }));
    if (path.startsWith('/api/htroom/mute')) {
      demoRoom.muted = !!demoBody(options).muted;
      return Promise.resolve(jsonOut(demoRoomState()));
    }
    if (path.startsWith('/api/htroom/logout')) {
      demoLoggedIn = false;
      return Promise.resolve(jsonOut(demoRoomState()));
    }
    // 登录 / 进退房 / 切房间：演示页始终当作已经在这个房间里，直接回一份状态
    if (path.startsWith('/api/htroom/')) {
      demoLoggedIn = true;
      return Promise.resolve(jsonOut(demoRoomState()));
    }
    if (path.startsWith('/recordings/')) {
      const rest = decodeURIComponent(path.slice('/recordings/'.length).split('?')[0] || '');
      const segs = rest.split('/');
      const name = segs[0], action = segs[1] || '';
      const method = String((options && options.method) || 'GET').toUpperCase();
      const index = FAKE_RECORDINGS.findIndex(file => file.name === name);
      const jsonError = message => new Response(JSON.stringify({ error: message }),
        { status: 404, headers: { 'Content-Type': 'application/json' } });
      if (method === 'DELETE' && !action) {
        if (index < 0) return Promise.resolve(jsonError('录音不存在'));
        FAKE_RECORDINGS.splice(index, 1);
        return Promise.resolve(jsonOut({ ok: true, name }));
      }
      if (method === 'POST' && action === 'keep') {
        if (index < 0) return Promise.resolve(jsonError('录音不存在'));
        const body = demoBody(options);
        const kept = body.kept !== false;
        const item = FAKE_RECORDINGS[index];
        item.kept = kept;
        item.protected = kept || item.duration_seconds > 30;
        return Promise.resolve(jsonOut({ ok: true, name, kept, protected: item.protected }));
      }
      if (action === 'signal') {
        if (index < 0) return Promise.resolve(jsonError('录音不存在'));
        return Promise.resolve(jsonOut(Object.assign({ name }, fakeSignal(FAKE_RECORDINGS[index]))));
      }
      const item = (index >= 0 ? FAKE_RECORDINGS[index] : FAKE_RECORDINGS[0]);
      return Promise.resolve(new Response(fakeWav(item.duration_seconds),
        { status: 200, headers: { 'Content-Type': 'audio/wav' } }));
    }
    if (path.startsWith('/recordings')) return Promise.resolve(new Response(JSON.stringify(FAKE_RECORDINGS),
      { status: 200, headers: { 'Content-Type': 'application/json' } }));
    if (path.startsWith('/api/system')) return Promise.resolve(new Response(JSON.stringify(systemInfo()),
      { status: 200, headers: { 'Content-Type': 'application/json' } }));
    return realFetch ? realFetch(url, options) : Promise.resolve(new Response('', { status: 404 }));
  };

  let controlClients = new Set();
  function broadcast(obj) {
    const text = JSON.stringify(obj);
    for (const client of controlClients) if (client.onmessage) client.onmessage({ data: text });
  }

  function FakeWebSocket(url) {
    const socket = this;
    this.url = url; this.readyState = 0; this.binaryType = 'arraybuffer';
    this.onopen = null; this.onmessage = null; this.onclose = null; this.onerror = null;
    this._timer = null;
    const isAudio = String(url).includes('/audio');
    setTimeout(() => {
      socket.readyState = 1;
      if (socket.onopen) socket.onopen();
      if (isAudio) {
        socket._emit(JSON.stringify({ type: 'audio_format', codec: 'pcm', rate: 32000 }));
        let phase = 0;
        socket._timer = setInterval(() => {
          if (socket.readyState !== 1) return;
          const samples = new Int16Array(640);
          const tone = 520 + (state.ptt ? 260 : 0);
          for (let i = 0; i < samples.length; i++) {
            phase += 2 * Math.PI * tone / 32000;
            samples[i] = Math.round(Math.sin(phase) * 4200 * (0.7 + 0.3 * Math.sin(phase / 90)));
          }
          if (socket.onmessage) socket.onmessage({ data: samples.buffer });
        }, 20);
      } else if (String(url).includes('/htroom')) {
        // 房间上行 WS：开着就够（页面靠 onopen 补拉状态），顺便回一条 room_ready
        socket._emit(JSON.stringify({ type: 'room_ready', room: demoRoomRow(), ptt: true }));
      } else {
        controlClients.add(socket);
        socket._emit(JSON.stringify(snapshot()));
        socket._timer = setInterval(() => broadcast(snapshot()), 1000);
      }
    }, 120);
  }
  FakeWebSocket.prototype.send = function (text) {
    const socket = this;
    const data = typeof text === 'string' ? (() => { try { return JSON.parse(text); } catch (error) { return null; } })() : null;
    if (!data) return;
    if (isAudioSocket(this)) return;
    const reply = (type, message) => socket._emit(JSON.stringify({ type, message: message || '' }));
    switch (data.type) {
      case 'ping': socket._emit(JSON.stringify({ type: 'pong', sent: data.sent })); break;
      case 'ptt_start':
        state.ptt = true;
        setTimeout(() => socket._emit(JSON.stringify({ type: 'ptt', active: true })), 220);
        break;
      case 'ptt_stop':
        state.ptt = false;
        socket._emit(JSON.stringify({ type: 'ptt', active: false }));
        socket._emit(JSON.stringify({ type: 'audio_end' }));
        break;
      case 'tune': {
        const channel = state.channels.find(item => item.id === data.channel);
        if (!channel) return reply('error', '演示模式：没有这个信道');
        if (Number.isFinite(Number(data.rx))) channel.rx = Number(data.rx);
        if (Number.isFinite(Number(data.tx))) channel.tx = Number(data.tx);
        if (data.name !== undefined) { channel.name = data.name; channel.empty = !data.name; }
        if (data.region !== undefined && typeof data.region === 'string') {
          if (data.region) state.regions[String(channel.id)] = data.region;
          else delete state.regions[String(channel.id)];
        }
        reply('ok', '已写入并切换到第 ' + (channel.id + 1) + ' 信道（演示模式）');
        break;
      }
      case 'select_tx_vfo':
        state.settings.selected_vfo = data.vfo === 'B' ? 2 : 1;
        reply('ok', 'PTT 主发射已切换到 VFO ' + data.vfo + '（演示模式）');
        break;
      case 'set_watch_channel':
        state.settings['channel_' + String(data.side).toLowerCase()] = data.channel;
        reply('ok', String(data.side) + ' 路守候信道已切换（演示模式）');
        break;
      case 'select':
      case 'select_tx_channel':
      case 'select_rx_channel':
        state.settings.channel_a = data.channel;
        reply('ok', '已切换到第 ' + (data.channel + 1) + ' 信道（演示模式）');
        break;
      case 'dual_watch':
        state.settings.dual_watch = !!data.enabled;
        reply('ok', data.enabled ? '双守候已开启（演示模式）' : '单守候已开启（演示模式）');
        break;
      case 'select_single_watch':
        state.single_watch_side = data.side === 'B' ? 'B' : 'A';
        reply('ok', data.side + ' 路单守（演示模式）');
        break;
      case 'power':
        if (state.channels[data.channel]) state.channels[data.channel].power = data.level;
        reply('ok', '功率已设置（演示模式）');
        break;
      case 'region':
        if (typeof data.region === 'string' && data.region) state.regions[String(data.channel)] = data.region;
        else delete state.regions[String(data.channel)];
        reply('ok', '地区已保存（演示模式）');
        break;
      case 'record': state.recording = !!data.enabled; break;
      case 'aprs_watch':
        state.aprsWatch = !!data.enabled;
        reply('ok', data.enabled ? 'APRS 守候已开启：B 路守候 144.640（演示模式）' : 'APRS 守候已关闭，B 路恢复原信道（演示模式）');
        break;
      case 'squelch':
        state.squelch = Math.max(0, Math.min(9, Number(data.level) || 0));
        reply('ok', '禁噪等级已设为 ' + state.squelch + '（演示模式）');
        break;
      case 'tail_elim':
        state.settings.tail_elim = !!data.enabled;
        reply('ok', (data.enabled ? '尾音消除已开启（演示模式）' : '尾音消除已关闭（演示模式）'));
        break;
      case 'bss_read':
        socket._emit(JSON.stringify({ type: 'bss', bss: Object.assign({}, state.bss), bss_hex: '' }));
        break;
      case 'bss_set': {
        const changes = data.changes || {};
        Object.keys(changes).forEach(key => {
          if (!(key in state.bss)) return;
          const old = state.bss[key];
          state.bss[key] = typeof old === 'boolean' ? !!changes[key] : changes[key];
        });
        socket._emit(JSON.stringify({ type: 'bss', bss: Object.assign({}, state.bss), bss_hex: '' }));
        reply('ok', '信令设置已保存（回读验证通过，演示模式）');
        break;
      }
      case 'monitor_set':
        state.monitor.enabled = !!data.enabled;
        if (data.frequency) state.monitor.frequency = data.frequency;
        reply('ok', data.enabled ? 'APRS 识别已开启（演示模式）' : 'APRS 识别已关闭（演示模式）');
        break;
      case 'monitor_clear': reply('ok', '识别历史已清空（演示模式）'); break;
      default: break;
    }
    setTimeout(() => broadcast(snapshot()), 80);
  };
  FakeWebSocket.prototype.close = function () {
    this.readyState = 3;
    if (this._timer) { clearInterval(this._timer); this._timer = null; }
    controlClients.delete(this);
    if (this.onclose) this.onclose({ code: 1000, reason: '' });
  };
  FakeWebSocket.prototype._emit = function (text) {
    if (this.onmessage) this.onmessage({ data: text });
  };
  function isAudioSocket(socket) { return String(socket.url || '').includes('/audio'); }

  const OriginalWebSocket = window.WebSocket;
  window.WebSocket = function (url, protocols) {
    if (String(url).includes('/control') || String(url).includes('/audio')
        || String(url).includes('/htroom')) return new FakeWebSocket(url);
    return new OriginalWebSocket(url, protocols);
  };
  window.WebSocket.prototype = OriginalWebSocket.prototype;
  window.WebSocket.CONNECTING = 0; window.WebSocket.OPEN = 1;
  window.WebSocket.CLOSING = 2; window.WebSocket.CLOSED = 3;
})();
