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
// This sandbox routes all outbound traffic through an authenticated HTTP proxy
// ($https_proxy/$http_proxy) which Chromium ignores, so forward it explicitly;
// localhost (the dev server) stays direct via `bypass`.
function envProxy() {
  const raw =
    process.env.https_proxy ?? process.env.HTTPS_PROXY ?? process.env.http_proxy ?? process.env.HTTP_PROXY;
  if (!raw) return undefined;
  try {
    const u = new URL(raw);
    return {
      server: `${u.protocol}//${u.hostname}:${u.port}`,
      username: decodeURIComponent(u.username),
      password: decodeURIComponent(u.password),
      bypass: 'localhost,127.0.0.1'
    };
  } catch {
    return undefined;
  }
}

let browser = null;
async function withBrowser(fn) {
  if (!browser) {
    browser = await chromium.launch({
      executablePath: EXE,
      args: ['--disable-crash-reporter', '--disable-crashpad'],
      ignoreDefaultArgs: ['--enable-crash-reporter'],
      proxy: envProxy(),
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
      // Chromium auto-requests /favicon.ico on a fresh context; the app ships none,
      // so that one 404 would pollute the "no errors" signal. Serve a stub.
      await page.route('**/favicon.ico', (r) => r.fulfill({ status: 204 }));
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

// The scatter follows the metric toggle: the title re-plots per metric and the
// points must survive the re-plot (null-metric streets drop out for the
// length-based metrics, so only assert > 0, not a fixed count).
const SCATTER_TITLES = {
  'length-adjusted': 'Size vs. length-adjusted diversity',
  'kinds / 100 m': 'Size vs. richness density',
  'rarity-weighted': 'Size vs. rarity-weighted diversity',
  'raw Simpson': 'Size vs. raw diversity'
};

async function assertScatter(page, expectedTitle) {
  const deadline = Date.now() + 30000;
  let state = { title: '', nPts: 0 };
  while (Date.now() < deadline) {
    state = await page.evaluate(() => ({
      title: (document.querySelector('#scatter-title')?.textContent ?? '')
        .replace(/\s+/g, ' ')
        .trim(),
      nPts: document.querySelectorAll('circle.scat-pt').length
    }));
    if (state.title === expectedTitle && state.nPts > 0) return state.nPts;
    await page.waitForTimeout(400);
  }
  throw new Error(
    `scatter never showed "${expectedTitle}" (title="${state.title}", points=${state.nPts})`
  );
}

await scenario('metric toggle + leaderboard changes', async (page) => {
  // capture errors during the toggle cycle so we can assert the colour-refresh
  // path (raw → length → density → raw) leaves the city map healthy.
  const cycErrors = [];
  page.on('console', (m) => { if (m.type() === 'error') cycErrors.push('[console.error] ' + m.text()); });
  page.on('pageerror', (e) => cycErrors.push('[pageerror] ' + e.message));
  await page.waitForTimeout(4000);
  const first = page.locator('.board .row .name').first();
  const expected = {
    'length-adjusted': 'Most diverse for their length',
    'kinds / 100 m': 'Most cuisine kinds per 100 m',
    'rarity-weighted': 'Most unusually mixed streets',
    'raw Simpson': 'Most diverse streets'
  };
  const tops = [];
  for (const name of ['length-adjusted', 'kinds / 100 m', 'rarity-weighted', 'raw Simpson', 'length-adjusted']) {
    const t = await applyMetric(page, name, expected[name]);
    const f = (await first.textContent())?.trim();
    const nPts = await assertScatter(page, SCATTER_TITLES[name]);
    tops.push(f);
    console.log(`  [${name}] title="${t}" top="${f}" scatter-points=${nPts}`);
  }
  // tops[0] = length-adjusted, tops[3] = raw Simpson — the two must disagree
  if (tops[0] === tops[3]) throw new Error('metric toggles did not change the leaderboard');

  // copy: both the map hint and the metric hint must advertise the log ramp
  const hints = await page.evaluate(() => {
    const secText = (id) =>
      [...(document.querySelector(`section[aria-labelledby="${id}"]`)?.querySelectorAll('.hint') ?? [])]
        .map((e) => e.textContent ?? '')
        .join(' ');
    return { map: secText('map-title'), metric: secText('lens-title') };
  });
  if (!/log[-\s]scaled/i.test(hints.map)) {
    throw new Error(`map hint does not mention the log scale: "${hints.map}"`);
  }
  if (!/log[-\s]scaled/i.test(hints.metric)) {
    throw new Error(`metric hint does not mention the log scale: "${hints.metric}"`);
  }
  console.log('  map + metric hints mention the log scale');

  // colour-refresh path: raw → length → density → rarity → raw keeps the city map alive
  const waitCanvas = async () => {
    const deadline = Date.now() + 30000;
    let c = 0;
    while (Date.now() < deadline && c < 1) {
      c = await page.evaluate(() => document.querySelectorAll('.map canvas.maplibregl-canvas').length);
      if (c < 1) await page.waitForTimeout(300);
    }
    return c;
  };
  if ((await waitCanvas()) < 1) throw new Error('city map canvas never appeared');
  for (const name of ['raw Simpson', 'length-adjusted', 'kinds / 100 m', 'rarity-weighted', 'raw Simpson']) {
    await applyMetric(page, name, expected[name]);
    const c = await page.evaluate(
      () => document.querySelectorAll('.map canvas.maplibregl-canvas').length
    );
    console.log(`  [cycle ${name}] map-canvas=${c}`);
    if (c < 1) throw new Error(`city map canvas missing after toggling to "${name}"`);
  }
  if (cycErrors.length) throw new Error('errors during metric cycle: ' + cycErrors.join(' | '));
  console.log('  city map rendered through raw→length→density→rarity→raw with 0 console errors');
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

// I: scatter point — real mouse hover then click must reach our marker and
// select the street, scrolling the detail card into view. (layerchart's
// `.lc-highlight-point` overlay used to sit on top and swallow the click.)
await scenario('scatter point click selects + scrolls to detail', async (page) => {
  // the SVG marks appear once the index hydrates and the chart renders
  await page.locator('circle.scat-pt').first().waitFor({ state: 'attached', timeout: 60000 });

  // bring the scatter into view, then pick an on-screen point
  await page.locator('#scatter-title').scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);

  const target = await page.evaluate(() => {
    const circles = [...document.querySelectorAll('circle.scat-pt')];
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    for (const c of circles) {
      const r = c.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      if (cx > 48 && cx < vw - 48 && cy > 96 && cy < vh - 96) {
        // only pick a point that is actually the topmost hit target at its
        // centre, so overlapping points can't make the click select another
        if (document.elementFromPoint(cx, cy) !== c) continue;
        const id = c.getAttribute('data-street-id');
        const label = (c.getAttribute('aria-label') || '').split(':')[0].trim();
        if (label && id) return { id, label, cx, cy, count: circles.length };
      }
    }
    return null;
  });
  if (!target) throw new Error('no on-screen scatter point with an aria-label found');

  // --- hover preview: hovering the point drives the city map's selected overlay
  // (`hoveredId ?? selected`) from the already-loaded overview geometry.
  const previewId = () =>
    page.evaluate(() => {
      const el = document.querySelector('.map[data-preview-id]');
      return el?.getAttribute('data-preview-id') ?? null;
    });
  const previewBefore = await previewId();
  await page.mouse.move(target.cx, target.cy);
  await page.waitForTimeout(300);
  const previewHover = await previewId();
  // move the pointer well clear of the scatter (top-left corner) → preview clears
  await page.mouse.move(2, 2);
  await page.waitForTimeout(300);
  const previewAway = await previewId();
  const pinnedEmpty = previewBefore ?? '';
  if (previewHover !== target.id) {
    throw new Error(`hover did not preview "${target.id}" (data-preview-id="${previewHover}")`);
  }
  if (previewAway !== pinnedEmpty) {
    throw new Error(
      `preview did not revert on pointer-leave (got "${previewAway}", expected "${pinnedEmpty}")`
    );
  }

  // hover first so layerchart's highlight overlay appears (the old click trap)
  await page.mouse.move(target.cx, target.cy);
  await page.waitForTimeout(300);
  const hit = await page.evaluate(
    ({ cx, cy }) => {
      const el = document.elementFromPoint(cx, cy);
      const hl = document.querySelector('.lc-highlight-point');
      return {
        tag: el?.tagName?.toLowerCase() ?? '',
        cls: el?.getAttribute?.('class') ?? '',
        label: (el?.getAttribute?.('aria-label') ?? '').split(':')[0].trim(),
        highlightPE: hl ? getComputedStyle(hl).pointerEvents : 'absent'
      };
    },
    { cx: target.cx, cy: target.cy }
  );

  // a real mouse click (not el.click()) exercises hit-testing at the point
  await page.mouse.click(target.cx, target.cy);
  // clear the hover so the pinned selection is what remains under test
  await page.mouse.move(2, 2);
  await page.waitForTimeout(200);

  // the detail card must switch to that street …
  let title = '';
  const titleDeadline = Date.now() + 30000;
  while (Date.now() < titleDeadline) {
    await page.waitForTimeout(400);
    title = await page.evaluate(() =>
      (document.querySelector('#detail-title')?.textContent ?? '').replace(/\s+/g, ' ').trim()
    );
    if (title.includes(target.label)) break;
  }
  // … and the smooth scroll must bring it into view
  let inView = false;
  const scrollDeadline = Date.now() + 15000;
  while (Date.now() < scrollDeadline && !inView) {
    inView = await page.evaluate(() => {
      const el = document.getElementById('street-map');
      if (!el) return false;
      const r = el.getBoundingClientRect();
      return r.top < window.innerHeight - 40 && r.bottom > 40;
    });
    if (!inView) await page.waitForTimeout(300);
  }

  const previewPinned = await previewId();
  console.log(
    `  point="${target.label}" id="${target.id}" of ${target.count} · preview hover="${previewHover}" away="${previewAway}" pinned="${previewPinned}" · hit=${hit.tag}.${hit.cls} (${hit.label}) · highlight-pointer-events=${hit.highlightPE} · detail="${title}" · card-in-view=${inView}`
  );
  if (!title.includes(target.label)) {
    throw new Error(`detail did not switch to "${target.label}" (got "${title}")`);
  }
  if (previewPinned !== target.id) {
    throw new Error(`click did not pin the preview to "${target.id}" (got "${previewPinned}")`);
  }
  if (!inView) throw new Error('detail card was not scrolled into view');
});

// J: per-street inset legend — single click toggles a family, double-click solos
// it (show only that family), and double-clicking the soloed chip restores all.
// Uses real mouse events at the chip's centre so the browser's native dblclick
// fires; the UI debounces the first click (220 ms) so it doesn't also toggle.
await scenario('inset legend: single-click toggle, double-click solo', async (page) => {
  await searchAndSelect(page, 'Holloway Road');

  // wait for the inset map + its family legend to hydrate
  const deadline = Date.now() + 120000;
  let ready = false;
  while (Date.now() < deadline && !ready) {
    await page.waitForTimeout(300);
    ready = await page.evaluate(
      () =>
        document.querySelectorAll('.street-legend .chip[aria-pressed]').length >= 2 &&
        !!document.querySelector('.street-map-wrap[data-visible-venues]')
    );
  }
  if (!ready) throw new Error('inset legend never hydrated with >=2 families');

  // current visible count and the per-family chips (name / pressed / venue count)
  const readState = () =>
    page.evaluate(() => {
      const wrap = document.querySelector('.street-map-wrap[data-visible-venues]');
      const visible = Number(wrap?.getAttribute('data-visible-venues') ?? NaN);
      const chips = [...document.querySelectorAll('.street-legend .chip[aria-pressed]')].map(
        (b) => {
          const text = (b.textContent ?? '').replace(/\s+/g, ' ').trim();
          const m = text.match(/·\s*(\d+)\s*$/);
          return {
            text,
            count: m ? Number(m[1]) : NaN,
            pressed: b.getAttribute('aria-pressed') === 'true'
          };
        }
      );
      return { visible, chips };
    });

  const centreOf = async (index) => {
    const box = await page.evaluate((i) => {
      const b = document.querySelectorAll('.street-legend .chip[aria-pressed]')[i];
      b?.scrollIntoView({ block: 'center' });
      const r = b?.getBoundingClientRect();
      return r ? { x: r.left + r.width / 2, y: r.top + r.height / 2 } : null;
    }, index);
    if (!box) throw new Error(`legend chip ${index} has no box`);
    return box;
  };

  const state0 = await readState();
  const sum = state0.chips.reduce((a, c) => a + c.count, 0);
  console.log(`  initial visible=${state0.visible} chips=${state0.chips.length} counts=${state0.chips.map((c) => c.count).join('+')}=${sum}`);
  if (!(state0.visible > 0)) throw new Error('no venues visible before filtering');
  if (!state0.chips.every((c) => c.pressed)) throw new Error('legend did not start fully pressed');
  if (sum !== state0.visible) {
    throw new Error(`chip counts ${sum} do not match visible venues ${state0.visible}`);
  }

  // target the largest family (sorted by count desc) — soloing it must reduce
  const target = state0.chips[0];
  const tIdx = 0;

  // --- single click still toggles the family off
  const c1 = await centreOf(tIdx);
  await page.mouse.click(c1.x, c1.y);
  await page.waitForTimeout(400); // > the 220 ms click debounce
  const afterSingle = await readState();
  console.log(
    `  single-click "${target.text}" → pressed=${afterSingle.chips[tIdx].pressed} visible=${afterSingle.visible}`
  );
  if (afterSingle.chips[tIdx].pressed) throw new Error('single click did not hide the family');
  if (afterSingle.visible !== state0.visible - target.count) {
    throw new Error(
      `single-click visible ${afterSingle.visible} != expected ${state0.visible - target.count}`
    );
  }

  // --- "all" chip resets
  const allBox = await page.evaluate(() => {
    const b = document.querySelector('.street-legend .chip'); // first chip is "all"
    const r = b?.getBoundingClientRect();
    return r ? { x: r.left + r.width / 2, y: r.top + r.height / 2 } : null;
  });
  if (!allBox) throw new Error('no "all" chip');
  await page.mouse.click(allBox.x, allBox.y);
  await page.waitForTimeout(250);
  const afterAll = await readState();
  if (afterAll.visible !== state0.visible || !afterAll.chips.every((c) => c.pressed)) {
    throw new Error('"all" did not reset the legend');
  }

  // --- double-click solos the family (only it pressed, only its venues visible)
  await page.mouse.dblclick(c1.x, c1.y);
  await page.waitForTimeout(300);
  const afterSolo = await readState();
  const othersPressed = afterSolo.chips.filter((c, i) => i !== tIdx && c.pressed).length;
  console.log(
    `  double-click "${target.text}" → solo pressed=${afterSolo.chips[tIdx].pressed} othersPressed=${othersPressed} visible=${afterSolo.visible} expected=${target.count}`
  );
  if (!afterSolo.chips[tIdx].pressed) throw new Error('soloed chip is not pressed');
  if (othersPressed !== 0) throw new Error(`solo left ${othersPressed} other families pressed`);
  if (afterSolo.visible !== target.count) {
    throw new Error(`solo visible ${afterSolo.visible} != family count ${target.count}`);
  }

  // --- double-click the soloed chip again restores every family
  await page.mouse.dblclick(c1.x, c1.y);
  await page.waitForTimeout(300);
  const afterRestore = await readState();
  console.log(
    `  double-click solo chip again → allPressed=${afterRestore.chips.every((c) => c.pressed)} visible=${afterRestore.visible} expected=${state0.visible}`
  );
  if (!afterRestore.chips.every((c) => c.pressed)) throw new Error('un-solo did not restore all chips');
  if (afterRestore.visible !== state0.visible) {
    throw new Error(`un-solo visible ${afterRestore.visible} != total ${state0.visible}`);
  }

  console.log('  ✓ single-click toggle · solo · un-solo all verified');
});

if (browser) await browser.close().catch(() => {});
process.exit(0);