// 线上（N1）验收：owner 登录 + 只读账号的权限隔离
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const BASE = 'http://n7500-n1:8081';
const OWNER = { username: 'BI4BYF', password: 'COODEXBI4BYF' };
const RO = { username: 'ro_test1', password: 'readonly123' };
const shots = 'C:/Users/Zhang minjun/WorkBuddy/2026-12-10-14-58-08/tmp/';
const results = [];
const check = (name, ok, extra = '') => { results.push({ name, ok, extra }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? '  → ' + extra : ''}`); };

(async () => {
  const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const errors = [];

  const owner = await browser.newContext({ viewport: { width: 430, height: 900 } });
  const page = await owner.newPage();
  page.on('pageerror', e => errors.push('owner: ' + e.message));
  await page.goto(BASE + '/', { waitUntil: 'load' });
  check('登录页出现', await page.locator('#login').isVisible());
  check('登录页有用户名输入框', await page.locator('#username').count() === 1);

  await page.fill('#username', OWNER.username);
  await page.fill('#password', 'wrongpass');
  await page.click('#loginform button[type=submit]');
  await page.waitForTimeout(1200);
  check('错误密码被拒绝', (await page.locator('#loginerror').innerText()).trim().length > 0
    && await page.locator('#login').isVisible());

  await page.fill('#password', OWNER.password);
  await page.click('#loginform button[type=submit]');
  await page.waitForTimeout(2500);
  check('owner 登录成功', await page.locator('#panel').isVisible());
  check('账号名显示 BI4BYF', (await page.locator('#accountName').innerText()).includes('BI4BYF'));
  const ownerTabNames = await page.locator('.app-tab:visible').allInnerTexts();
  check('owner 可见信道页', ownerTabNames.join(',').includes('信道'), ownerTabNames.join('/'));

  const created = await page.evaluate(async (u) => {
    const r = await fetch('/api/users', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: u.username, password: u.password, ptt: false, settings: false }),
    });
    return r.status;
  }, RO);
  check('创建只读测试账号', created === 200 || created === 400, 'HTTP ' + created);

  await page.screenshot({ path: shots + 'prod-1-owner.png', fullPage: false });

  const roCtx = await browser.newContext({ viewport: { width: 430, height: 900 } });
  const ro = await roCtx.newPage();
  ro.on('pageerror', e => errors.push('ro: ' + e.message));
  await ro.goto(BASE + '/', { waitUntil: 'load' });
  await ro.fill('#username', RO.username);
  await ro.fill('#password', RO.password);
  await ro.click('#loginform button[type=submit]');
  await ro.waitForTimeout(2500);
  check('只读账号登录成功', await ro.locator('#panel').isVisible());
  const roTabs = await ro.locator('.app-tab:visible').allInnerTexts();
  check('只读账号看不到信道页', !roTabs.join(',').includes('信道'), roTabs.join('/'));
  check('只读账号 PTT 禁用', await ro.locator('#ptt').isDisabled());
  check('只读账号无账号管理入口', (await ro.locator('#userList, #userForm').count()) === 0
    || !(await ro.locator('#userForm').isVisible()));
  await ro.screenshot({ path: shots + 'prod-2-readonly.png', fullPage: false });

  const del = await page.evaluate(async (name) => {
    const r = await fetch('/api/users/' + encodeURIComponent(name), { method: 'DELETE' });
    return r.status;
  }, RO.username);
  check('清理测试账号', del === 200, 'HTTP ' + del);

  check('无页面 JS 异常', errors.length === 0, errors.slice(0, 2).join(' | '));

  const failed = results.filter(r => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  await browser.close();
  process.exit(failed.length ? 1 : 0);
})();
