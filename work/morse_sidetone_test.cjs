// Smoke test: Morse transmit sidetone (local playback of the exact TX PCM).
const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const ROOT = path.resolve(__dirname, '..');
const STATIC = path.join(ROOT, 'server', 'static');
const PORT = 8127;
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8' };

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const file = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
  const target = path.join(STATIC, file);
  if (!target.startsWith(STATIC) || !fs.existsSync(target)) { res.writeHead(404); res.end('404'); return; }
  res.writeHead(200, { 'content-type': TYPES[path.extname(target)] || 'application/octet-stream' });
  fs.createReadStream(target).pipe(res);
});

const results = [];
const check = (name, ok, detail) => { results.push(ok); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail === undefined ? '' : '  ' + JSON.stringify(detail)}`); };

(async () => {
  await new Promise((r) => server.listen(PORT, '127.0.0.1', r));
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
    args: ['--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', '--no-sandbox'],
  });
  const context = await browser.newContext({ permissions: ['microphone'] });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.route('**/api/morse', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ text: '.-' }) }));
  await page.addInitScript(() => {
    // Spy on every AudioBufferSourceNode: record start/stop and buffer length.
    window.__sidetone = [];
    const Real = AudioContext.prototype.createBufferSource;
    AudioContext.prototype.createBufferSource = function () {
      const src = Real.call(this);
      const rec = { started: false, stopped: false, frames: 0, bytes: [] };
      const start = src.start.bind(src), stop = src.stop.bind(src);
      src.start = (...a) => { rec.started = true; rec.frames = src.buffer ? src.buffer.length : 0; window.__sidetone.push(rec); return start(...a); };
      src.stop = (...a) => { rec.stopped = true; return stop(...a); };
      return src;
    };
    class FakeWS {
      constructor(url) { this.url = url; this.readyState = 0; this.sent = []; window.__ws = this; setTimeout(() => { this.readyState = 1; if (this.onopen) this.onopen({}); }, 5); }
      send(data) { this.sent.push(data); }
      close() { this.readyState = 3; if (this.onclose) this.onclose({ code: 1000, reason: 'test' }); }
    }
    FakeWS.CONNECTING = 0; FakeWS.OPEN = 1; FakeWS.CLOSING = 2; FakeWS.CLOSED = 3;
    window.WebSocket = FakeWS;
  });
  await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => {
    radioState = { ready: true, tx_enabled: true, channels: [], regions: {}, info: {} };
    document.getElementById('login').hidden = true;
    document.getElementById('panel').hidden = false;
  });

  // 1. Toggle present, default on, persisted.
  const toggle = await page.evaluate(() => {
    const t = document.getElementById('morseSidetone');
    // Simulate a stored off preference before init by re-reading the storage key path.
    return { exists: !!t, checked: t ? t.checked : null, label: t ? document.querySelector('label[for="morseSidetone"]') !== null : false };
  });
  check('sidetone toggle exists and defaults on', toggle.exists && toggle.checked === true && toggle.label, toggle);

  // 2. Direct playback: exact PCM decoded into an AudioBuffer, source started.
  const direct = await page.evaluate(async () => {
    morseSidetone = true;
    window.__sidetone = [];
    // 40 frames of a 1 kHz-ish pattern, signed 16-bit LE.
    const bytes = new Uint8Array(80);
    for (let i = 0; i < 40; i++) { const v = i % 2 ? 16000 : -16000; bytes[i * 2] = v & 255; bytes[i * 2 + 1] = (v >> 8) & 255; }
    await playMorseSidetone(bytes);
    return { count: window.__sidetone.length, frames: window.__sidetone[0] && window.__sidetone[0].frames };
  });
  check('sidetone plays exact PCM frames', direct.count === 1 && direct.frames === 40, direct);

  // 3. Off switch -> no playback.
  const off = await page.evaluate(async () => {
    morseSidetone = false;
    window.__sidetone = [];
    const bytes = new Uint8Array(80);
    await playMorseSidetone(bytes);
    return window.__sidetone.length;
  });
  check('off switch suppresses playback', off === 0, off);

  // 4. stopMorseSidetone stops the active source.
  const stopped = await page.evaluate(async () => {
    morseSidetone = true;
    window.__sidetone = [];
    const bytes = new Uint8Array(80);
    await playMorseSidetone(bytes);
    stopMorseSidetone();
    return { count: window.__sidetone.length, stopped: window.__sidetone[0] && window.__sidetone[0].stopped, nodes: morseSidetoneNodes.length };
  });
  check('stop halts the sidetone source', stopped.count === 1 && stopped.stopped === true && stopped.nodes === 0, stopped);

  // 5. Storage persistence via the change handler.
  const persist = await page.evaluate(() => {
    const t = document.getElementById('morseSidetone');
    t.checked = false; t.dispatchEvent(new Event('change'));
    const first = localStorage.getItem('n7500.morseSidetone');
    t.checked = true; t.dispatchEvent(new Event('change'));
    return { first, second: localStorage.getItem('n7500.morseSidetone'), state: morseSidetone };
  });
  check('preference persists to localStorage', persist.first === '0' && persist.second === '1' && persist.state === true, persist);

  // 6. transmitMorse starts sidetone on grant and stops it at the end (short text).
  await page.evaluate(() => {
    morseSidetone = true;
    document.getElementById('morseSpeed').value = 35;
    morseSpeed = 35;
    radioState = { ready: true, tx_enabled: true, info: {}, channels: [], regions: {}, radio: {} };
  });
  await page.evaluate(() => connect());
  await page.waitForTimeout(200);
  const integrated = await page.evaluate(async () => {
    const socket = ws;
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const start = socket.sent.length;
    window.__sidetone = [];
    held = false; active = false;
    transmitMorse('E');
    for (let i = 0; i < 100; i += 1) {
      if (socket.sent.some((v) => typeof v === 'string' && v.includes('ptt_start'))) break;
      await wait(20);
    }
    socket.onmessage({ data: JSON.stringify({ type: 'ptt', active: true }) });
    await wait(2800);
    const sent = socket.sent.slice(start);
    return {
      count: window.__sidetone.length,
      started: window.__sidetone[0] && window.__sidetone[0].started,
      stopped: window.__sidetone[0] && window.__sidetone[0].stopped,
      sentFrames: sent.filter((s) => typeof s !== 'string').length,
    };
  });
  check('transmit starts sidetone', integrated.count >= 1 && integrated.started === true, integrated);
  check('transmit stops sidetone at the end', integrated.stopped === true, integrated);
  check('real TX frames still sent', integrated.sentFrames > 0, integrated);

  check('no page errors', errors.length === 0, errors);

  await browser.close();
  server.close();
  const passed = results.filter(Boolean).length;
  console.log(`\n${passed}/${results.length} checks passed`);
  process.exit(passed === results.length ? 0 : 1);
})().catch((e) => { console.error(e); server.close(); process.exit(1); });
