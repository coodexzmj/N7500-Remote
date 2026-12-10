const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');
(async () => {
  const b = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const c = await b.newContext({ viewport: { width: 430, height: 900 } });
  const p = await c.newPage();
  p.on('pageerror', e => console.log('PAGEERROR', e.message));
  await p.goto('http://n7500-n1:8081/', { waitUntil: 'load' });
  await p.fill('#username', 'BI4BYF');
  await p.fill('#password', 'COODEXBI4BYF');
  await p.click('#loginform button[type=submit]');
  await p.waitForTimeout(3000);
  console.log('me =', JSON.stringify(await p.evaluate(() => window.me ?? null)));
  console.log('canPtt =', await p.evaluate(() => window.canPtt()));
  console.log('ptt text =', (await p.locator('#ptt').innerText()).trim());
  console.log('ptt disabled =', await p.locator('#ptt').isDisabled());
  console.log('pill =', (await p.locator('#pttPermission').innerText()).trim());
  await p.screenshot({ path: 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/prod-owner-2.png' });
  await b.close();
})();
