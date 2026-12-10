// Real touch-event smoke test: horizontal swipe switches adjacent tabs,
// vertical scrolls and control gestures must not.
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

const swipe = async (page, selector, from, to) => {
  return page.evaluate(({ selector, from, to }) => {
    const el = document.querySelector(selector);
    if (!el) return 'no-target';
    const touch = (x, y) => new Touch({ identifier: 7, target: el, clientX: x, clientY: y });
    el.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, touches: [touch(from[0], from[1])], changedTouches: [touch(from[0], from[1])] }));
    el.dispatchEvent(new TouchEvent('touchend', { bubbles: true, touches: [], changedTouches: [touch(to[0], to[1])] }));
    return [...document.querySelectorAll('.app-tab')].find((tab) => tab.getAttribute('aria-selected') === 'true')?.dataset.tab;
  }, { selector, from, to });
};

(async () => {
  await new Promise((r) => server.listen(PORT, '127.0.0.1', r));
  const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', headless: true, args: ['--no-sandbox'] });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => { document.getElementById('login').hidden = true; document.getElementById('panel').hidden = false; });

  check('starts on 控制', await page.evaluate(() => document.querySelector('.app-tab[aria-selected="true"]').dataset.tab) === 'control');
  check('left swipe advances to 信道', await swipe(page, '#panel-control .status-hero', [300, 500], [120, 505]) === 'channels');
  check('swipe keeps the URL route', await page.evaluate(() => location.hash) === '#channels');
  check('right swipe returns to 控制', await swipe(page, '#panel-channels', [120, 500], [300, 505]) === 'control');
  check('vertical drag does not switch', await swipe(page, '#panel-control .status-hero', [200, 700], [205, 480]) === 'control');
  check('short drag does not switch', await swipe(page, '#panel-control .status-hero', [200, 500], [170, 500]) === 'control');
  check('slider gesture does not switch', await swipe(page, '#liveRxSquelch', [300, 500], [100, 500]) === 'control');
  check('PTT gesture does not switch', await swipe(page, '#ptt', [300, 500], [100, 500]) === 'control');
  await page.evaluate(() => document.getElementById('tab-status').click());
  check('right swipe from 设置 goes back to 录音', await swipe(page, '#panel-status', [100, 500], [300, 505]) === 'recording');
  await page.evaluate(() => document.getElementById('tab-control').click());
  check('iOS edge swipe stays with the browser', await swipe(page, '#panel-control .status-hero', [10, 500], [300, 505]) === 'control');
  check('swipe animation class is directional', await (async () => {
    await swipe(page, '#panel-control .status-hero', [300, 500], [120, 505]);
    return page.evaluate(() => document.getElementById('panel-channels').classList.contains('swipe-in-next'));
  })());

  check('no page errors', errors.length === 0, errors.slice(0, 2));
  await browser.close(); server.close();
  const failed = results.filter((r) => !r).length;
  console.log(`\n${results.length - failed}/${results.length} checks passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); server.close(); process.exit(2); });
