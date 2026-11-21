import { chromium } from 'playwright-core';
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
const errors = [];
page.on('pageerror', (e) => errors.push('[pageerror] ' + e.message));
page.on('console', (m) => { if (m.type() === 'error') errors.push('[console.error] ' + m.text()); });
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle', timeout: 30000 });
await page.waitForTimeout(2000);
for (let i = 0; i < 4; i++) {
  await page.getByRole('button', { name: 'Sample two random venues' }).click();
  await page.waitForTimeout(250);
}
const pair = await page.locator('.pair').textContent().catch(() => 'NOT SHOWN');
console.log('pair UI:', pair?.trim());
await page.locator('.card').first().screenshot({ path: '../.tmp/shot-sampler.png' });
console.log('--- errors ---');
console.log(errors.join('\n') || '(none)');
await browser.close();