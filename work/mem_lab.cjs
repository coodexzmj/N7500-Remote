// 线上实验台：登录后按命令改一个参数或读一次快照，用来判断到底哪些参数会随网关重连复位
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const BASE = 'http://n7500-n1:8081';
const [cmd, arg] = process.argv.slice(2);

async function open(browser) {
  const c = await browser.newContext({ viewport: { width: 430, height: 950 } });
  const p = await c.newPage();
  await p.goto(BASE + '/', { waitUntil: 'load' });
  await p.fill('#username', 'BI4BYF');
  await p.fill('#password', 'COODEXBI4BYF');
  await p.click('#loginform button[type=submit]');
  await p.waitForTimeout(2800);
  return p;
}

async function snapshot(p) {
  return await p.evaluate(async () => {
    return await new Promise(resolve => {
      const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/control');
      ws.onmessage = ev => {
        const d = JSON.parse(ev.data);
        if (d.type === 'status') {
          ws.close();
          resolve({ squelch: d.settings?.squelch_level, dual: d.dual_watch,
                    a: d.settings?.channel_a, b: d.settings?.channel_b,
                    vfo: d.settings?.selected_vfo, side: d.single_watch_side,
                    aprs: d.aprs_watch, recording: d.recording,
                    saved: d.operator?.squelch, summary: d.operator_summary });
        }
      };
      setTimeout(() => resolve({ error: 'timeout' }), 6000);
    });
  });
}

(async () => {
  const b = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const p = await open(b);

  if (cmd === 'snap') {
    console.log(JSON.stringify(await snapshot(p)));
  } else if (cmd === 'off' || cmd === 'on') {
    await p.evaluate(enabled => window.send({ type: 'operator_restore', enabled }), cmd === 'on');
    await p.waitForTimeout(1500);
    const s = await snapshot(p);
    console.log('restore 开关 ->', cmd, '|', JSON.stringify(s));
  } else if (cmd === 'squelch') {
    await p.evaluate(value => {
      const el = document.querySelector('#liveTxSquelch');
      el.value = String(value);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    }, Number(arg));
    await p.waitForTimeout(5000);
    console.log('squelch ->', JSON.stringify(await snapshot(p)));
  } else if (cmd === 'bchannel') {
    // B 路守候信道：走 set_watch_channel('B', idx)
    await p.evaluate(async idx => {
      await new Promise(resolve => {
        const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/control');
        ws.onopen = () => ws.send(JSON.stringify({ type: 'select_rx_channel', channel: idx }));
        ws.onmessage = ev => { const d = JSON.parse(ev.data); if (d.type === 'ok' || d.type === 'error') { console.log(d.message); ws.close(); resolve(); } };
        setTimeout(() => resolve(), 9000);
      });
    }, Number(arg));
    await p.waitForTimeout(4000);
    console.log('B 路 ->', JSON.stringify(await snapshot(p)));
  } else {
    console.log('用法: snap | off | on | squelch <0-9> | bchannel <0-9>');
  }

  await b.close();
})();
