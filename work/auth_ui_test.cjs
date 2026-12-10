// 真实浏览器验证：用户名密码登录、账号管理、权限开关是否真的挡住 PTT 与电台设置。
const { chromium } = require('C:/Users/Zhang minjun/Documents/Codex/2026-12-06/c-users-zhang-minjun-documents-codex/work/node_modules/playwright-core');

const BASE = process.env.N7500_BASE || 'http://127.0.0.1:8099';
const OWNER_PASSWORD = process.env.N7500_OWNER_PASSWORD || 'smoke-token-1234';
const SHOTS = 'C:/Users/Zhang minjun/Documents/Codex/2026-12-04/new-chat/work/auth-ui';
const RUN = String(Date.now()).slice(-5);
const READONLY = '只读' + RUN;
const PTTONLY = '值机' + RUN;
const results = [];
const check = (name, pass, extra = '') => {
  results.push({ name, pass, extra });
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${extra ? ' :: ' + extra : ''}`);
};

(async () => {
  const fs = require('fs');
  fs.mkdirSync(SHOTS, { recursive: true });
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    args: ['--no-sandbox']
  });
  const context = await browser.newContext({ viewport: { width: 430, height: 900 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', message => {
    if (message.type() !== 'error') return;
    if (/Failed to load resource/.test(message.text())) return; // 未登录时的 401 探测
    errors.push(message.text());
  });
  const login = async (user, password) => {
    await page.fill('#username', user);
    await page.fill('#password', password);
    await page.click('#loginform button[type=submit]');
    await page.waitForTimeout(1400);
  };

  await page.goto(BASE, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(600);
  await page.screenshot({ path: SHOTS + '/1-login.png' });
  check('登录页有用户名与密码两个输入', (await page.locator('#username').count()) === 1 && (await page.locator('#password').count()) === 1);

  await login('admin', 'wrong-password');
  check('错误密码被拒绝', (await page.locator('#loginerror').innerText()).includes('不正确'), await page.locator('#loginerror').innerText());

  await login('admin', OWNER_PASSWORD);
  check('owner 登录成功并显示面板', await page.locator('#panel').isVisible());
  check('账号卡片显示用户名', (await page.locator('#accountName').innerText()).trim() === 'admin', await page.locator('#accountName').innerText());
  check('owner 有账号与权限卡片', await page.locator('#usersCard').evaluate(el => !el.hidden));

  await page.click('#tab-status');
  await page.waitForTimeout(500);
  await page.locator('#accountCard').scrollIntoViewIfNeeded();
  await page.screenshot({ path: SHOTS + '/2-owner-account.png' });

  const before = await page.locator('#userList .user-row').count();
  await page.fill('#newUserName', READONLY);
  await page.fill('#newUserPassword', 'readonly123');
  await page.uncheck('#newUserPtt');
  await page.uncheck('#newUserSettings');
  await page.click('#userForm button[type=submit]');
  await page.waitForTimeout(1200);
  check('新增只读账号出现在列表里', (await page.locator('#userList .user-row').count()) === before + 1);

  await page.fill('#newUserName', PTTONLY);
  await page.fill('#newUserPassword', 'pttonly123');
  await page.check('#newUserPtt');
  await page.uncheck('#newUserSettings');
  await page.click('#userForm button[type=submit]');
  await page.waitForTimeout(1200);
  check('第二个账号也在列表里', (await page.locator('#userList .user-row').count()) === before + 2);
  await page.locator('#userList').scrollIntoViewIfNeeded();
  await page.screenshot({ path: SHOTS + '/3-user-list.png' });

  await page.locator('#accountCard').scrollIntoViewIfNeeded();
  await page.click('#accountLogout');
  await page.waitForTimeout(1300);
  check('退出后回到登录页', await page.locator('#login').isVisible());

  await login(READONLY, 'readonly123');
  check('只读账号能登录', await page.locator('#panel').isVisible());
  check('只读账号 PTT 被禁用', !(await page.evaluate(() => window.canPtt())) && await page.locator('#ptt').isDisabled());
  check('只读账号不见信道页签', await page.locator('#tab-channels').evaluate(el => el.hidden));
  check('只读账号看不到账号管理卡片', await page.locator('#usersCard').evaluate(el => el.hidden));
  const pttText = await page.locator('#ptt').innerText();
  check('PTT 按钮提示无权限', pttText.includes('无权发射'), pttText);
  check('只读账号双守候被锁定', await page.locator('#dualWatch').evaluate(el => el.classList.contains('perm-locked')));
  await page.screenshot({ path: SHOTS + '/4-readonly.png' });

  await page.click('#tab-status');
  await page.waitForTimeout(400);
  await page.locator('#accountCard').scrollIntoViewIfNeeded();
  await page.screenshot({ path: SHOTS + '/5-readonly-account.png' });
  await page.click('#accountLogout');
  await page.waitForTimeout(1300);

  await login(PTTONLY, 'pttonly123');
  check('可发射账号 PTT 可用', await page.evaluate(() => window.canPtt()));
  check('可发射账号仍不见信道页签', await page.locator('#tab-channels').evaluate(el => el.hidden));
  check('可发射账号双守候被锁定', await page.locator('#dualWatch').evaluate(el => el.classList.contains('perm-locked')));
  await page.screenshot({ path: SHOTS + '/6-ptt-only.png' });

  check('页面无 JS 异常', errors.length === 0, errors.slice(0, 3).join(' | '));

  await browser.close();
  const failed = results.filter(item => !item.pass);
  console.log(`\n${results.length - failed.length}/${results.length} 通过`);
  process.exit(failed.length ? 1 : 0);
})().catch(error => { console.error(error.message); process.exit(2); });
