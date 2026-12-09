// Verify Morse preview uses the exact same PCM/pitch as the transmitter.
const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const ROOT = path.resolve(__dirname, '..');
const STATIC = path.join(ROOT, 'server', 'static');
const PORT = 8128;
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
    args: ['--autoplay-policy=no-user-gesture-required', '--no-sandbox'],
  });
  const context = await browser.newContext();
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.addInitScript(() => {
    window.__buffers = [];
    const Real = AudioContext.prototype.createBuffer;
    AudioContext.prototype.createBuffer = function (channels, length, rate) {
      const buf = Real.call(this, channels, length, rate);
      window.__buffers.push(buf);
      return buf;
    };
  });
  await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: 'domcontentloaded' });

  // Compare preview buffer samples with the exact TX PCM, at two pitches.
  const cmp = await page.evaluate(async () => {
    morsePitch = 880; morseSpeed = 20;
    const code = '.- -...';
    const tx = morsePcmBytes(code);
    window.__buffers = [];
    await playMorseCode(code);
    const buf = window.__buffers[0];
    const ch = buf.getChannelData(0);
    let maxErr = 0;
    for (let i = 0; i < ch.length; i += 1) {
      const v = (tx[i * 2] | (tx[i * 2 + 1] << 8)) / 32768;
      maxErr = Math.max(maxErr, Math.abs(v - ch[i]));
    }
    return { frames: ch.length, txFrames: tx.byteLength / 2, rate: buf.sampleRate, maxErr };
  });
  check('preview buffer length equals TX PCM', cmp.frames === cmp.txFrames, cmp);
  check('preview buffer sample rate is 32 kHz', cmp.rate === 32000, cmp.rate);
  check('preview samples are bit-exact with TX PCM', cmp.maxErr === 0, cmp.maxErr);

  // Pitch change must change the encoded tone, not a separate oscillator.
  const pitch = await page.evaluate(() => {
    morsePitch = 700; const a = morsePcmBytes('.-');
    morsePitch = 1000; const b = morsePcmBytes('.-');
    // Lead silence is 400 ms = 12800 frames at 32 kHz; sample the first mark after it.
    const cross = (bytes) => {
      let n = 0, last = 0;
      for (let i = 13000; i < 14300; i += 1) {
        const v = bytes[i * 2] | (bytes[i * 2 + 1] << 8);
        if (last <= 0 && v > 0) n += 1;
        last = v;
      }
      return n;
    };
    const ca = cross(a), cb = cross(b);
    return { ca, cb, different: ca !== cb };
  });
  check('TX tone changes with pitch (no fixed 700 Hz)', pitch.different, pitch);

  // sidetone reuses the same conversion helper.
  const src = await page.evaluate(() => {
    const htmlSrc = document.documentElement.outerHTML;
    return { helper: htmlSrc.includes('function morsePcmToBuffer(bytes)'), previewCall: htmlSrc.includes('const bytes=morsePcmBytes(code);') };
  });
  check('preview and sidetone share PCM conversion', src.helper && src.previewCall, src);

  check('no page errors', errors.length === 0, errors);

  await browser.close();
  server.close();
  const passed = results.filter(Boolean).length;
  console.log(`\n${passed}/${results.length} checks passed`);
  process.exit(passed === results.length ? 0 : 1);
})().catch((e) => { console.error(e); server.close(); process.exit(1); });
