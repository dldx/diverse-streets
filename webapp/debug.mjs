// Debug/e2e: desktop full-page, click a leaderboard row, then mobile viewport.
import { chromium } from 'playwright-core';

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
const errors = [];

async function newPage(opts) {
  const page = await browser.newPage(opts);
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(`[console.error] ${m.text()}`);
  });
  page.on('pageerror', (e) => errors.push(`[pageerror] ${e.message}`));
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push(`[http ${r.status()}] ${r.url()}`);
  });
  return page;
}

// desktop
const page = await newPage({ viewport: { width: 1280, height: 800 } });
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle', timeout: 30000 });
await page.waitForTimeout(2500);
await page.screenshot({ path: '../.tmp/shot-full.png', fullPage: true });
// click leaderboard row #2 (Blackstock Road) then capture detail card
const rows = page.locator('.board .row');
if ((await rows.count()) > 1) {
  await rows.nth(1).click();
  await page.waitForTimeout(800);
  const detail = page.locator('.detail');
  console.log('detail visible:', await detail.count());
  await detail.scrollIntoViewIfNeeded().catch(() => {});
  await page.waitForTimeout(400);
  await detail.screenshot({ path: '../.tmp/shot-detail.png' }).catch((e) => console.log('detail shot fail', e.message));
}
await page.close();

// mobile
const mob = await newPage({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
await mob.goto('http://localhost:5173/', { waitUntil: 'networkidle', timeout: 30000 });
await mob.waitForTimeout(2500);
await mob.screenshot({ path: '../.tmp/shot-mobile.png', fullPage: true });
await mob.close();

console.log('--- errors ---');
console.log(errors.slice(0, 10).join('\n') || '(none)');
await browser.close();