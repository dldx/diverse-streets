// Debug: load the page in headless chromium, capture console/HTTP errors.
import { chromium } from 'playwright-core';

const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
const page = await browser.newPage();
const errors = [];
page.on('console', (m) => {
  if (m.type() === 'error' || m.type() === 'warning') errors.push(`[console.${m.type()}] ${m.text()}`);
});
page.on('pageerror', (e) => errors.push(`[pageerror] ${e.message}`));
page.on('response', (r) => {
  if (r.status() >= 400) errors.push(`[http ${r.status()}] ${r.url()}`);
});
const resp = await page.goto(process.env.URL || 'http://localhost:5173/', { waitUntil: 'networkidle', timeout: 30000 }).catch((e) => {
  errors.push(`[goto] ${e.message}`);
  return null;
});
console.log('status:', resp?.status());
await page.waitForTimeout(4000);
await page.screenshot({ path: '../.tmp/shot.png' });
console.log('--- errors ---');
console.log(errors.slice(0, 40).join('\n') || '(none)');
await browser.close();