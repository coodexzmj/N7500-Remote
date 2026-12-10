const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');
const OUT = 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/';

(async () => {
  const b = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const c = await b.newContext({ viewport: { width: 430, height: 950 } });
  const p = await c.newPage();
  await p.goto('http://n7500-n1:8081/', { waitUntil: 'load' });
  await p.screenshot({ path: OUT + 'prod-0-login.png' });

  await p.fill('#username', 'BI4BYF');
  await p.fill('#password', 'COODEXBI4BYF');
  await p.click('#loginform button[type=submit]');
  await p.waitForTimeout(2500);

  const tabs = await p.locator('.app-tab').evaluateAll(ns => ns.map(n => n.dataset.tab + '|' + n.id));
  console.log('tabs:', tabs.join(' '));

  await p.locator(".app-tab", { hasText: "设置" }).click();
  await p.waitForTimeout(900);
  await p.locator('#accountCard').scrollIntoViewIfNeeded().catch(e => console.log('accountCard:', e.message));
  await p.waitForTimeout(500);
  await p.screenshot({ path: OUT + 'prod-3-account.png' });

  await p.locator('#usersCard').scrollIntoViewIfNeeded().catch(e => console.log('usersCard:', e.message));
  await p.waitForTimeout(500);
  await p.screenshot({ path: OUT + 'prod-4-users.png' });

  await b.close();
})();
