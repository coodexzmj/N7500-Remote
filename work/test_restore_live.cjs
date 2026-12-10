// 线上验收：把禁噪改成 8 → 重启手机网关 App → 看是否自动恢复成 8
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const BASE = 'http://n7500-n1:8081';
const STEP = process.argv[2] || 'set';   // set | read

async function loginPage(browser) {
  const c = await browser.newContext({ viewport: { width: 430, height: 950 } });
  const p = await c.newPage();
  await p.goto(BASE + '/', { waitUntil: 'load' });
  await p.fill('#username', 'BI4BYF');
  await p.fill('#password', 'COODEXBI4BYF');
  await p.click('#loginform button[type=submit]');
  await p.waitForTimeout(3000);
  return { c, p };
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
                    vfo: d.settings?.selected_vfo, operator: d.operator,
                    summary: d.operator_summary });
        }
      };
      setTimeout(() => resolve({ error: 'timeout' }), 6000);
    });
  });
}

(async () => {
  const b = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const { p } = await loginPage(b);
  const before = await snapshot(p);
  console.log('进入时：', JSON.stringify(before));

  if (STEP === 'set') {
    const target = Number(process.argv[3] || 8);
    await p.evaluate((value) => {
      const el = document.querySelector('#liveTxSquelch');
      el.value = String(value);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    }, target);
    await p.waitForTimeout(5000);
    const after = await snapshot(p);
    console.log('设置后：', JSON.stringify(after));
    console.log('期望 squelch =', target, '实际 =', after.squelch, after.squelch === target ? 'PASS' : 'FAIL');
  }

  const note = await p.locator('#operatorRestoreNote').innerText().catch(() => '');
  const badge = await p.locator('#operatorRestoreBadge').innerText().catch(() => '');
  console.log('设置记忆卡片：', badge.trim(), '|', note.trim());
  await p.screenshot({ path: 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/memory-' + STEP + '.png' });
  await b.close();
})();
