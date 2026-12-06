import { chromium } from 'playwright-core';
import { existsSync, readdirSync } from 'node:fs';

// Full chromium crashes on crashpad in this sandbox — use chrome-headless-shell.
// Resolve once: $CHROME_PATH > newest chromium_headless_shell > newest full chromium.
function resolveChrome() {
  if (process.env.CHROME_PATH && existsSync(process.env.CHROME_PATH)) return process.env.CHROME_PATH;
  const roots = [`${process.env.HOME}/.cache/ms-playwright`];
  const pick = (re, tail) => {
    for (const root of roots) {
      if (!existsSync(root)) continue;
      const dirs = readdirSync(root).filter((d) => re.test(d)).sort().reverse();
      for (const d of dirs) {
        const p = `${root}/${d}/${tail}`;
        if (existsSync(p)) return p;
      }
    }
    return null;
  };
  return (
    pick(/^chromium_headless_shell-/, 'chrome-headless-shell-linux64/chrome-headless-shell') ??
    pick(/^chromium-/, 'chrome-linux64/chrome')
  );
}

const EXE = resolveChrome();
if (!EXE) {
  console.error('No Chrome executable found (set CHROME_PATH)');
  process.exit(1);
}

// One browser for all scenarios — launching four SwiftShader chromiums back-to-back
// OOMs this sandbox's 3.7 GB and kills the last scenario's browser.
let browser = null;
async function withBrowser(fn) {
  if (!browser) {
    browser = await chromium.launch({
      executablePath: EXE,
      args: ['--disable-crash-reporter', '--disable-crashpad'],
      ignoreDefaultArgs: ['--enable-crash-reporter'],
    });
  }
  return fn();
}

async function scenario(name, setup, opts = {}) {
  const errors = [];
  try {
    await withBrowser(async () => {
      const context = await browser.newContext(
        opts.touch
          ? { hasTouch: true, viewport: { width: 390, height: 844 } }
          : { viewport: { width: 1280, height: 900 } }
      );
      const page = await context.newPage();
      page.on('pageerror', (e) => errors.push('[pageerror] ' + e.message + ' | ' + (e.stack || '').split('\n')[1]));
      page.on('console', (m) => { if (m.type() === 'error') errors.push('[console.error] ' + m.text()); });
      await page.goto(process.env.DBG_URL ?? 'http://localhost:5173/', {
        waitUntil: 'load',
        timeout: 60000
      });
      await page.waitForTimeout(2200);
      await setup(page);
      await page.waitForTimeout(700);
      console.log(`--- ${name} ---`);
      console.log(errors.join('\n') || '(no errors)');
      await context.close();
    });
  } catch (e) {
    console.log(`--- ${name} --- ${errors.join(' | ') || '(none)'} | step-fail: ${e.message.split('\n')[0]}`);
  }
}

// Playwright's actionability click stalls after scrolling when the WebGL canvas
// is re-rendering (the production bundle is one ~14 MB chunk). Dispatching the
// click through the DOM is just as faithful to the Svelte handlers and stable.
async function domClick(locator) {
  await locator.evaluate((el) => el.click());
}

// A: rapid-fire chip clicking (race on derived recompute)
await scenario('rapid chip clicks (family mode)', async (page) => {
  const chips = page.locator('.toggles .chip');
  const n = await chips.count();
  for (let r = 0; r < 3; r++) for (let i = 0; i < n; i++) await domClick(chips.nth(i));
});

// B: rapid granularity flipping
await scenario('rapid granularity flips', async (page) => {
  for (let i = 0; i < 8; i++) {
    await page.evaluate((name) => {
      [...document.querySelectorAll('.gran .chip')]
        .find((b) => b.textContent.trim() === name)
        ?.click();
    }, i % 2 ? 'broad families' : 'specific cuisines');
  }
});

// C: touch emulation — tap a chip (pointerdown+click both fire)
await scenario(
  'mobile touch: tap lens chips',
  async (page) => {
    const chip = page.locator('.toggles .chip').first();
    await domClick(chip);
    await page.waitForTimeout(300);
    await domClick(chip);
  },
  { touch: true }
);

// D: fine mode + rapid chip clicks
await scenario('fine mode rapid clicks', async (page) => {
  await page.evaluate(() => {
    [...document.querySelectorAll('.gran .chip')]
      .find((b) => b.textContent.trim() === 'specific cuisines')
      ?.click();
  });
  const chips = page.locator('.toggles .chip');
  const n = await chips.count();
  for (let i = 0; i < n; i++) await domClick(chips.nth(i));
});

// E: metric toggle — every chip must switch the leaderboard without errors.
// The 12 MB bundle takes a while to hydrate in headless (and Playwright's
// actionability checks time out on the heavy re-render), so click via the DOM
// and poll until the leaderboard title reflects the selected metric.
async function applyMetric(page, name, expectedTitle) {
  const deadline = Date.now() + 60000;
  let title = '';
  while (Date.now() < deadline) {
    await page.evaluate((n) => {
      const btn = [...document.querySelectorAll('.gran .chip')].find(
        (b) => b.textContent.trim() === n
      );
      btn?.click();
    }, name);
    await page.waitForTimeout(600);
    title = (await page.locator('#board-title').textContent())?.trim() ?? '';
    if (title === expectedTitle) return title;
  }
  throw new Error(`metric ${name} never applied (title="${title}")`);
}

await scenario('metric toggle + leaderboard changes', async (page) => {
  await page.waitForTimeout(4000);
  const first = page.locator('.board .row .name').first();
  const expected = {
    'length-adjusted': 'Most diverse for their length',
    'kinds / 100 m': 'Most cuisine kinds per 100 m',
    'raw Simpson': 'Most diverse streets'
  };
  const tops = [];
  for (const name of ['length-adjusted', 'kinds / 100 m', 'raw Simpson', 'length-adjusted']) {
    const t = await applyMetric(page, name, expected[name]);
    const f = (await first.textContent())?.trim();
    tops.push(f);
    console.log(`  [${name}] title="${t}" top="${f}"`);
  }
  if (tops[0] === tops[2]) throw new Error('metric toggles did not change the leaderboard');
});

// F: mobile metric toggle — no horizontal overflow in board / stat grid
await scenario('mobile metric toggle (390px)', async (page) => {
  await page.waitForTimeout(4000);
  const expected = {
    'length-adjusted': 'Most diverse for their length',
    'kinds / 100 m': 'Most cuisine kinds per 100 m'
  };
  for (const name of Object.keys(expected)) {
    await applyMetric(page, name, expected[name]);
    const vw = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth
    }));
    const rowFits = await page
      .locator('.board .row')
      .first()
      .evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
    const gridFits = await page
      .locator('.stat-grid')
      .first()
      .evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
    console.log(`  [${name}] page ${vw.scroll}/${vw.client} row-fits=${rowFits} grid-fits=${gridFits}`);
    if (vw.scroll > vw.client) throw new Error('horizontal overflow at 390px');
    if (!rowFits || !gridFits) throw new Error('leaderboard/stat grid overflows');
  }
}, { touch: true });

// G: street search + per-street map (desktop), then 390px overflow check
// G/H: street search + per-street map. Shared helper: type the name, select the
// result (re-typing until hydration is done), and return the match count.
async function searchAndSelect(page, name) {
  const input = page.locator('input[type="search"]');
  let nResults = 0;
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline && nResults === 0) {
    await input.click();
    await input.fill(name);
    await page.waitForTimeout(500);
    nResults = await page.locator('.search-result').count();
  }
  if (nResults === 0) {
    const dbg = await page.evaluate(() => ({
      value: document.querySelector('input[type=search]')?.value,
      results: document.querySelectorAll('.search-result').length
    }));
    throw new Error('search returned no results ' + JSON.stringify(dbg));
  }
  await page.locator('.search-result', { hasText: name }).first().click({ timeout: 60000 });
  // Selecting a street re-renders the WebGL map; under software rendering this
  // can stall the main thread for tens of seconds, so poll via evaluate (no
  // Playwright 30 s actionability cap) instead of locator.textContent().
  let title = '';
  const titleDeadline = Date.now() + 120000;
  while (Date.now() < titleDeadline && !title.includes(name)) {
    await page.waitForTimeout(400);
    title = await page.evaluate(() =>
      (document.querySelector('#detail-title')?.textContent ?? '').replace(/\s+/g, ' ').trim()
    );
  }
  if (!title.includes(name)) throw new Error(`detail did not switch: "${title}"`);
  return nResults;
}

async function assertStreetMap(page, name) {
  const nResults = await searchAndSelect(page, name);
  let counts = { cityCanvas: 0, streetCanvas: 0, legendChips: 0 };
  const mapDeadline = Date.now() + 120000;
  while (Date.now() < mapDeadline && (counts.cityCanvas === 0 || counts.streetCanvas === 0)) {
    await page.waitForTimeout(300);
    counts = await page.evaluate(() => ({
      cityCanvas: document.querySelectorAll('.map canvas.maplibregl-canvas').length,
      streetCanvas: document.querySelectorAll('.street-map-wrap canvas.maplibregl-canvas').length,
      legendChips: document.querySelectorAll('.street-legend .chip').length
    }));
  }
  const detail = await page.evaluate(() =>
    (document.querySelector('#detail-title')?.textContent ?? '').replace(/\s+/g, ' ').trim()
  );
  console.log(
    `  results=${nResults} cityCanvas=${counts.cityCanvas} streetCanvas=${counts.streetCanvas} legendChips=${counts.legendChips} detail="${detail}"`
  );
  if (counts.cityCanvas < 1) throw new Error('no city map canvas');
  if (counts.streetCanvas < 1) throw new Error('no street map canvas');
  if (counts.legendChips < 1) throw new Error('no legend chips');
  if (!detail.includes(name)) throw new Error('detail card does not show the street name');
}

await scenario('street search + street map', async (page) => {
  await assertStreetMap(page, 'Holloway Road');
});

// H: same flow on a fresh 390px touch context — the new card must not overflow
await scenario(
  'mobile street search + map (390px)',
  async (page) => {
    await assertStreetMap(page, 'Holloway Road');
    const vw = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth
    }));
    const cardFits = await page
      .locator('.street-map-card')
      .evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
    console.log(`  mobile page ${vw.scroll}/${vw.client} map-card-fits=${cardFits}`);
    if (vw.scroll > vw.client) throw new Error('horizontal overflow at 390px');
    if (!cardFits) throw new Error('street map card overflows at 390px');
  },
  { touch: true }
);

if (browser) await browser.close().catch(() => {});
process.exit(0);