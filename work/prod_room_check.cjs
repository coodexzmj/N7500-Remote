// 房间页签验收：登录 N1 → 打开房间页 → 检查登录卡片与错误提示（不碰真实 HT 账号）
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const BASE = 'http://n7500-n1:8081';
const OWNER = { username: 'BI4BYF', password: 'COODEXBI4BYF' };
const shots = 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/';
const results = [];
const check = (name, ok, extra = '') => { results.push({ name, ok }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? '  → ' + extra : ''}`); };

(async () => {
  const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const errors = [];
  const context = await browser.newContext({ viewport: { width: 430, height: 940 } });
  const page = await context.newPage();
  page.on('pageerror', e => errors.push(e.message));

  await page.goto(BASE + '/', { waitUntil: 'load' });
  await page.fill('#username', OWNER.username);
  await page.fill('#password', OWNER.password);
  await page.click('#loginform button[type=submit]');
  await page.waitForTimeout(2200);

  const tabs = await page.locator('.app-tab:visible').allInnerTexts();
  check('页签里有「房间」', tabs.join(',').includes('房间'), tabs.join('/'));

  await page.click('#tab-room');
  await page.waitForTimeout(1200);
  check('房间面板可见', await page.locator('#panel-room').isVisible());
  check('HT 登录卡片可见', await page.locator('#htLoginCard').isVisible());
  check('房间列表卡片默认隐藏', await page.locator('#htRoomsCard').isHidden());
  check('房间内卡片默认隐藏', await page.locator('#htRoomCard').isHidden());
  check('未登录徽标', (await page.locator('#htAccountBadge').innerText()).trim() === '未登录');
  await page.screenshot({ path: shots + 'room-tab-idle.png', fullPage: true });

  // 错误口令：服务端应拒绝，界面显示错误而不是崩溃
  await page.fill('#htUser', '13100000000');
  await page.fill('#htPass', 'definitely-wrong');
  await page.click('#htLoginBtn');
  await page.waitForTimeout(6000);
  const errorText = (await page.locator('#htError').innerText()).trim();
  check('错误 HT 账号被拒绝并提示', errorText.length > 0, errorText);
  check('仍停留在登录卡片', await page.locator('#htLoginCard').isVisible());
  await page.screenshot({ path: shots + 'room-tab-error.png', fullPage: true });

  check('页面无 JS 异常', errors.length === 0, errors.join(' | '));
  await browser.close();
  const failed = results.filter(r => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} 通过`);
  process.exit(failed.length ? 1 : 0);
})();
