// The page fetches its data client-side (index first, then borough geometry),
// so render it as a client-only island rather than SSR-then-hydrate.
export const ssr = false;
// Static adapter: emit a prerendered shell (plus 404.html fallback).
export const prerender = true;
