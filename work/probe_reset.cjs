// 只读探针：对比两次进入页面时控制页显示的值，找出到底哪些参数会“复位”
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const BASE = 'http://n7500-n1:8081';

async function snapshotUI(browser, label) {
  const c = await browser.newContext({ viewport: { width: 430, height: 950 } });
  const p = await c.newPage();
  await p.goto(BASE + '/', { waitUntil: 'load' });
  await p.fill('#username', 'BI4BYF');
  await p.fill('#password', 'COODEXBI4BYF');
  await p.click('#loginform button[type=submit]');
  await p.waitForTimeout(3000);

  const val = async (sel) => {
    try {
      const el = p.locator(sel);
      if (await el.count() === 0) return null;
      return await el.evaluate(n => (n.type === 'range' ? n.value : (n.value !== undefined ? n.value : n.textContent.trim())));
    } catch (e) { return 'ERR:' + e.message.slice(0, 40); }
  };

  const out = {
    标签: label,
    A路下拉: await val('#liveTxChannelSelect'),
    B路下拉: await val('#liveRxChannelSelect'),
    A路下拉文本: await p.locator('#liveTxChannelSelect option:checked').innerText().catch(() => ''),
    B路下拉文本: await p.locator('#liveRxChannelSelect option:checked').innerText().catch(() => ''),
    禁噪A: await val('#liveTxSquelch'),
    禁噪B: await val('#liveRxSquelch'),
    禁噪A显示: await p.locator('#liveTxSquelchValue').innerText().catch(() => ''),
    禁噪B显示: await p.locator('#liveRxSquelchValue').innerText().catch(() => ''),
    收音音量: await val('#rxVolume'),
    双守候按钮: await p.locator('#dualWatchBtn, #dualWatch').first().innerText().catch(() => ''),
    APRS_A路: await p.locator('#liveTxRadio0').isChecked().catch(() => null),
    APRS_B路: await p.locator('#liveTxRadio1').isChecked().catch(() => null),
    A路频率RX: await p.locator('#liveTxFreq, #txRxFreq').first().inputValue().catch(() => ''),
  };

  // 服务端自己的说法：直接读 WS 的首帧快照
  const raw = await p.evaluate(async () => {
    return await new Promise(resolve => {
      const out = {};
      try {
        const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/control');
        ws.onmessage = ev => {
          try {
            const d = JSON.parse(ev.data);
            if (d.type === 'status') {
              out.settings = d.settings; out.active = d.active_channel; out.tx_side = d.tx_side;
              out.single_watch_side = d.single_watch_side; out.dual = d.dual_watch;
              out.radio = d.radio; out.aprs = d.aprs_watch;
              ws.close(); resolve(out);
            }
          } catch (e) {}
        };
        ws.onerror = () => resolve({ error: 'ws error' });
        setTimeout(() => resolve({ error: 'timeout' }), 5000);
      } catch (e) { resolve({ error: e.message }); }
    });
  });

  await p.screenshot({ path: 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/probe-' + label + '.png' });
  await c.close();
  return { ui: out, server: raw };
}

(async () => {
  const b = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const a = await snapshotUI(b, '1');
  await new Promise(r => setTimeout(r, 3000));
  const c2 = await snapshotUI(b, '2');
  console.log(JSON.stringify({ first: a, second: c2 }, null, 1));
  await b.close();
})();
