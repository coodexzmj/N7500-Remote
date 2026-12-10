const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');
const OUT = 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/';

(async () => {
  const b = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const c = await b.newContext({ viewport: { width: 430, height: 950 } });
  const p = await c.newPage();
  await p.goto('http://n7500-n1:8081/', { waitUntil: 'load' });
  await p.fill('#username', 'BI4BYF');
  await p.fill('#password', 'COODEXBI4BYF');
  await p.click('#loginform button[type=submit]');
  await p.waitForTimeout(2600);
  await p.locator('.app-tab', { hasText: '设置' }).click();
  await p.waitForTimeout(800);
  await p.locator('#operatorRestore').scrollIntoViewIfNeeded();
  await p.waitForTimeout(600);
  console.log('badge =', (await p.locator('#operatorRestoreBadge').innerText()).trim());
  console.log('note  =', (await p.locator('#operatorRestoreNote').innerText()).trim());
  await p.screenshot({ path: OUT + 'memory-card.png' });
  await b.close();
})();
