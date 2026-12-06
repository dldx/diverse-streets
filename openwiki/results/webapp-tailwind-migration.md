---
type: Result
title: Webapp styling migrated from scoped CSS to Tailwind v4
description: How the single-page SvelteKit webapp moved from ~700 lines of scoped <style> in +page.svelte to Tailwind v4 utilities — CSS-first @theme tokens, cn() class merging, Preflight and cascade-layer gotchas, and 0-pixel visual-parity verification.
tags: [results, webapp, tailwind, css, migration, svelte]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-02T23:30:00Z }
stale_after: 2027-06-02T00:00:00Z
sources:
  - id: tailwind-vite
    resource: https://tailwindcss.com/docs/installation/using-vite
    title: Tailwind CSS v4 — install with Vite
    author: org:Tailwind Labs
  - id: app-css
    resource: /webapp/src/app.css
    title: CSS-first Tailwind config — @import 'tailwindcss', @theme tokens, Preflight shims, MapLibre popup theming
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Single-page webapp — every component style now expressed as Tailwind utilities
  - id: utils
    resource: /webapp/src/lib/utils.ts
    title: cn() — clsx + tailwind-merge class helper
---

# Why

The webapp had **no Tailwind** and carried **~700 lines of scoped `<style>`**
inside the single `+page.svelte`. Migrating the component styles to Tailwind
utilities was requested directly, and it also unlocks a later incremental
adoption of **shadcn-svelte** (whose `Command` does **not** virtualise, so
[`virtua`](/results/zone-3-expansion-plan.md) remains the search virtualiser).

# Setup

- **Tailwind v4.3.5** via the **`@tailwindcss/vite`** plugin, added to
  `vite.config.ts`.
- **CSS-first configuration** in `src/app.css`: `@import 'tailwindcss'` plus an
  `@theme static` block declaring **18 design tokens** — `bg`, `panel`,
  `panel-2`, `panel-3`, `elevated`, `line`, `line-strong`, `map`, `ink`,
  `ink-soft`, `ink-muted`, `ink-dim`, `accent`, `accent-2`, `danger`, and the
  layerchart surface tokens. There is **no `tailwind.config.js`**.
- `app.css` is imported **once** in `+layout.svelte`.
- `src/lib/utils.ts` exports `cn()` (built on **clsx 2.1.1** +
  **tailwind-merge 3.7.3**) for conditional class composition.

# Migration

Every selector from the scoped block was converted to utilities — layout, hero,
chips, cards, search, the Simpson explainer, cuisine lenses, borough picker,
map shell/legend, detail card, mix bars, venue list, leaderboard, and the
method/licences sections. Conditional states use `cn()`; media queries became
mobile-first `sm:` variants; data-driven inline styles (bar widths, family
colours, the ramp gradient, listbox height) were left intact. The `<style>`
block was **removed entirely**.

# Gotchas learned

- **(a) Preflight resets.** Tailwind's Preflight changes default heading, list
  and link styles. Two small `@layer base` shims (heading weight, paragraph/list
  margins, link underline, `code` mono) plus a `.page { box-sizing: content-box }`
  shim preserve the original look.
- **(b) Cascade-layer order.** Importing Tailwind declares the canonical
  `base < components` order, which makes **layerchart's own `@layer` rules
  resolve differently** — the scatter gridlines become fainter and axis ticks
  pick up a subtle stroke. Cosmetic, accepted.
- **(c) MapLibre popup theming** must live **outside** Svelte scoping, in
  `app.css`.
- **(d) Import path.** Import the helper as **`#lib/utils.js`** — the repo uses
  `#lib`, not `$lib`.

# Verification

- `bun run check`: **0 errors** / 2 pre-existing a11y warnings.
- `bun run build`: passes.
- All **8** `dbg.mjs` headless scenarios pass with **0** page/console errors.
- **0-pixel diff** vs the pre-migration baseline on hero/search/leaderboard/
  detail/method; mobile identical outside the live map canvas; city-map
  differences come only from tile timing.
- Asset sizes: page CSS **75.04 kB** (gzip 10.97), layout/app CSS **19.17 kB**
  (gzip 4.99), route JS **264.98 kB** (gzip 82.30).

See also the [Zone 3 expansion plan](/results/zone-3-expansion-plan.md) and the
[street explorer](/results/street-explorer.md).
