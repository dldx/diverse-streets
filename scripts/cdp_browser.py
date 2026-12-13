# /// script
# requires-python = ">=3.10"
# dependencies = ["websockets>=13"]
# ///
"""Keyless web search + page text through a local Chrome over CDP.

Drives a Chrome you already started with remote debugging (default
``http://127.0.0.1:9222``) over the DevTools WebSocket: no Playwright, no API
key. Used by ``resolve_cuisine_web.py`` as the ``browser_ddg`` search provider
and the ``browser`` scrape backend (replacing Firecrawl search/scrape).

Isolation: everything runs in a fresh browser context (incognito-like: no
cookies or logins from your profile, downloads denied) holding one tab we own.
``close()`` disposes that context; it never touches your tabs or closes Chrome.

Start Chrome yourself, outside the sandbox, with a dedicated profile (Chrome
136+ ignores ``--remote-debugging-port`` on the default profile):

  google-chrome --remote-debugging-port=9222 --user-data-dir=$HOME/.cache/ds-chrome

Search uses DuckDuckGo's HTML endpoint (``html.duckduckgo.com/html/``). It
answers a zero-result query with its anomaly/CAPTCHA page, so one
``SearchChallenge`` is ambiguous (no results *or* rate-limited); only a run of
them means a real block. Callers back off; nothing here solves challenges.

CLI (smoke tests):
  uv run scripts/cdp_browser.py search 'Dishoom Kings Cross London'
  uv run scripts/cdp_browser.py text https://www.dishoom.com/kings-cross/
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import urlopen

from websockets.sync.client import ClientConnection, connect

DEFAULT_ENDPOINT = "http://127.0.0.1:9222"
DDG_HTML_URL = "https://html.duckduckgo.com/html/"
TEXT_CACHE_CHARS = 20000  # stored page text cap; callers truncate further

LAUNCH_HINT = (
    "start Chrome with remote debugging and a dedicated profile, e.g. "
    "`google-chrome --remote-debugging-port=9222 "
    "--user-data-dir=$HOME/.cache/ds-chrome`")


class CDPError(RuntimeError):
    """A DevTools command, navigation or extraction failed."""


class SearchChallenge(CDPError):
    """DuckDuckGo served its anomaly/CAPTCHA page instead of results."""


# Non-ad organic results from the DDG HTML layout, plus anomaly detection.
DDG_EXTRACT_JS = r"""(() => {
  const challenge = !!document.querySelector(
    '#challenge-form, .anomaly-modal__modal, form[action*="anomaly.js"]');
  const results = [...document.querySelectorAll('.result')]
    .filter(el => !el.classList.contains('result--ad'))
    .map(el => {
      const a = el.querySelector('a.result__a');
      return {
        title: a ? a.innerText.trim() : '',
        href: a ? (a.getAttribute('href') || '') : '',
        snippet: (el.querySelector('.result__snippet')?.innerText || '').trim(),
      };
    });
  return {challenge, results, hasForm: !!document.querySelector('.header__form')};
})()"""

# Readable text for the judge: title, meta description, schema.org cuisine
# hints, then the main content's rendered text minus chrome/cookie banners.
PAGE_TEXT_JS = r"""(() => {
  const meta = sel => document.querySelector(sel)?.getAttribute('content') || '';
  const lines = [];
  if (document.title) lines.push('# ' + document.title.trim());
  const desc = meta('meta[name="description"]') || meta('meta[property="og:description"]');
  if (desc) lines.push(desc.trim());
  const seen = new Set();
  const walk = node => {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) { node.forEach(walk); return; }
    const type = [].concat(node['@type'] || []).join(',');
    const cuisine = [].concat(node.servesCuisine || []).join(', ');
    if (cuisine || /Restaurant|Food|Cafe|Bakery|Bar|Takeaway/i.test(type)) {
      const s = `schema.org: type=${type}` + (cuisine ? ` servesCuisine=${cuisine}` : '');
      if (!seen.has(s)) { seen.add(s); lines.push(s); }
    }
    if (node['@graph']) walk(node['@graph']);
  };
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { walk(JSON.parse(s.textContent)); } catch (e) {}
  }
  const text = el => {
    if (!el) return '';
    const clone = el.cloneNode(true);
    clone.querySelectorAll(
      'script,style,noscript,svg,iframe,template,img,video,picture,nav,footer,header,form,button,' +
      '[aria-hidden="true"],[role="dialog"],[id*="cookie" i],[class*="cookie" i],' +
      '[id*="consent" i],[class*="consent" i]').forEach(e => e.remove());
    const box = document.createElement('div');
    box.style.cssText = 'position:absolute;left:-100000px;top:0;width:1200px';
    box.appendChild(clone);
    document.body.appendChild(box);
    const out = clone.innerText || '';
    box.remove();
    return out;
  };
  let body = text(document.querySelector('main, [role="main"], article'));
  if (body.trim().length < 200) body = text(document.body);
  lines.push(body);
  return {
    url: location.href,
    text: lines.join('\n').split('\n').map(l => l.trim()).filter(Boolean).join('\n'),
  };
})()"""


def ddg_target_url(href: str) -> str:
    """Unwrap DDG's ``//duckduckgo.com/l/?uddg=<url>`` redirect; '' for ads/internal."""
    if not href:
        return ""
    absolute = urljoin("https://duckduckgo.com", href)
    parsed = urlparse(absolute)
    if parsed.netloc.endswith("duckduckgo.com"):
        target = (parse_qs(parsed.query).get("uddg") or [""])[0]
        if not target or urlparse(target).netloc.endswith("duckduckgo.com"):
            return ""  # ad click-through (duckduckgo.com/y.js) or internal link
        return target
    return absolute


def resolve_ws_url(endpoint: str, timeout: float = 3.0) -> str:
    """Accept a ``ws://`` URL as-is, else read ``/json/version`` from an HTTP base."""
    if endpoint.startswith(("ws://", "wss://")):
        return endpoint
    base = endpoint.rstrip("/")
    try:
        with urlopen(f"{base}/json/version", timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))["webSocketDebuggerUrl"]
    except Exception as exc:  # noqa: BLE001 - any failure means "not reachable"
        raise CDPError(f"no Chrome DevTools endpoint at {base} ({exc}); {LAUNCH_HINT}") from None


class CDPBrowser:
    """One owned tab in an isolated context of an external Chrome.

    Thread-safe: every public method holds one re-entrant lock, so worker
    threads share the tab serially (a CDP socket is not safe to interleave).
    """

    def __init__(self, endpoint: str = DEFAULT_ENDPOINT, *, command_timeout: float = 30.0):
        self.endpoint = endpoint
        self.command_timeout = command_timeout
        self.lock = threading.RLock()
        self._id = 0
        # websockets >= 14 wants connect() used as a context manager; enter it by
        # hand so the socket lives as long as this object.
        self._cm = connect(resolve_ws_url(endpoint), max_size=None)
        self.ws: ClientConnection | None = self._cm.__enter__()
        self.context: str | None = None
        try:
            self.context = self._call("Target.createBrowserContext",
                                      disposeOnDetach=True)["browserContextId"]
        except CDPError:
            self.context = None  # very old Chrome: fall back to the default context
        extra = {"browserContextId": self.context} if self.context else {}
        self.target = self._call("Target.createTarget", url="about:blank",
                                 background=True, **extra)["targetId"]
        self.session = self._call("Target.attachToTarget", targetId=self.target,
                                  flatten=True)["sessionId"]
        if self.context:
            try:
                self._call("Browser.setDownloadBehavior", behavior="deny",
                           browserContextId=self.context)
            except CDPError:
                pass
        # Keep the background tab rendering (rAF, lazy content) without focusing it.
        self._call("Emulation.setFocusEmulationEnabled", session=True, enabled=True)

    # -- protocol -----------------------------------------------------------
    def _call(self, method: str, session: bool = False, timeout: float | None = None,
              **params: Any) -> dict[str, Any]:
        if self.ws is None:
            raise CDPError("CDP connection closed")
        self._id += 1
        msg_id = self._id
        msg: dict[str, Any] = {"id": msg_id, "method": method, "params": params}
        if session:
            msg["sessionId"] = self.session
        deadline = time.monotonic() + (timeout or self.command_timeout)
        try:
            self.ws.send(json.dumps(msg))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CDPError(f"{method} timed out")
                reply = json.loads(self.ws.recv(timeout=remaining))
                if reply.get("id") == msg_id:  # events and stale replies are skipped
                    break
        except TimeoutError:
            raise CDPError(f"{method} timed out") from None
        except CDPError:
            raise
        except Exception as exc:  # noqa: BLE001 - socket closed / bad frame
            raise CDPError(f"{method} failed: {exc}") from None
        if "error" in reply:
            err = reply["error"]
            raise CDPError(f"{method}: {err.get('message')} ({err.get('code')})")
        return reply.get("result", {})

    def evaluate(self, expression: str) -> Any:
        with self.lock:
            res = self._call("Runtime.evaluate", session=True, expression=expression,
                             returnByValue=True)
            if res.get("exceptionDetails"):
                detail = res["exceptionDetails"]
                text = detail.get("exception", {}).get("description") or detail.get("text")
                raise CDPError(f"evaluate failed: {str(text)[:200]}")
            return res.get("result", {}).get("value")

    def navigate(self, url: str, timeout: float = 20.0) -> str:
        """Load ``url`` and wait for the *new* document to finish loading.

        ``document.readyState`` of the previous page is already 'complete', so a
        per-navigation token is planted on ``window`` first; the load counts as
        done once the token is gone (new document) and the state is complete.
        A page that never fires load is accepted once interactive at timeout.
        """
        with self.lock:
            token = uuid.uuid4().hex
            try:
                self.evaluate(f"window.__dsNav = {json.dumps(token)}")
            except CDPError:
                pass
            res = self._call("Page.navigate", session=True, url=url, timeout=timeout)
            if res.get("errorText"):
                raise CDPError(f"navigation failed: {res['errorText']}")
            probe = f"[window.__dsNav === {json.dumps(token)}, document.readyState, location.href]"
            deadline = time.monotonic() + timeout
            last: list | None = None
            while time.monotonic() < deadline:
                try:
                    last = self.evaluate(probe)
                except CDPError:  # context destroyed mid-navigation
                    last = None
                if last and not last[0] and last[1] == "complete":
                    return str(last[2])
                time.sleep(0.15)
            if last and not last[0] and last[1] == "interactive":
                return str(last[2])
            raise CDPError(f"page load timed out: {url}")

    # -- tasks --------------------------------------------------------------
    def search_ddg(self, query: str, limit: int = 5, locale: str = "uk-en") -> list[dict]:
        """Organic DDG results as ``{title, url, description, snippet, markdown}``.

        Same shape as the Firecrawl / SearchApi parsers in the resolver. Raises
        ``SearchChallenge`` on the anomaly page and ``CDPError`` when the page is
        neither results nor a recognisable empty SERP (layout change).
        """
        with self.lock:
            params = {"q": query}
            if locale:
                params["kl"] = locale
            self.navigate(f"{DDG_HTML_URL}?{urlencode(params)}")
            page = self.evaluate(DDG_EXTRACT_JS) or {}
        if page.get("challenge"):
            raise SearchChallenge("DuckDuckGo anomaly page (zero results or rate-limited)")
        raw = page.get("results") or []
        if not raw and not page.get("hasForm"):
            raise CDPError("unrecognised DuckDuckGo page (layout change?)")
        results = []
        for item in raw:
            url = ddg_target_url(item.get("href") or "")
            if not url:
                continue
            snippet = (item.get("snippet") or "").strip()
            results.append({
                "title": (item.get("title") or "").strip(),
                "url": url,
                "description": snippet,
                "snippet": snippet[:1000],
                "markdown": "",
            })
            if len(results) >= limit:
                break
        return results

    def page_text(self, url: str, settle: float = 4.0) -> tuple[str, str]:
        """Navigate to ``url``; return ``(text, final_url)`` once the text settles.

        Waits (up to ``settle`` s) until the body text length stops growing so
        client-rendered menus/descriptions are included.
        """
        with self.lock:
            final = self.navigate(url)
            deadline = time.monotonic() + settle
            prev, stable = -1, 0
            while time.monotonic() < deadline and stable < 2:
                try:
                    n = int(self.evaluate("document.body ? document.body.innerText.length : 0") or 0)
                except CDPError:
                    n = -1
                stable = stable + 1 if n == prev and n > 0 else 0
                prev = n
                time.sleep(0.4)
            out = self.evaluate(PAGE_TEXT_JS) or {}
        return str(out.get("text") or "")[:TEXT_CACHE_CHARS], str(out.get("url") or final)

    def close(self) -> None:
        """Dispose our context/tab and the socket; never close the user's Chrome."""
        with self.lock:
            if self.ws is None:
                return
            try:
                if self.context:
                    self._call("Target.disposeBrowserContext", browserContextId=self.context)
                else:
                    self._call("Target.closeTarget", targetId=self.target)
            except CDPError:
                pass
            try:
                self._cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self.ws = None

    def __enter__(self) -> "CDPBrowser":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="CDP smoke tests: DDG search / page text")
    ap.add_argument("--cdp", default=DEFAULT_ENDPOINT, help="DevTools HTTP base or ws:// URL")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=5)
    s.add_argument("--locale", default="uk-en")
    t = sub.add_parser("text")
    t.add_argument("url")
    t.add_argument("--chars", type=int, default=2000)
    args = ap.parse_args()
    try:
        with CDPBrowser(args.cdp) as browser:
            if args.cmd == "search":
                for r in browser.search_ddg(args.query, args.limit, args.locale):
                    print(json.dumps(r, ensure_ascii=False))
            else:
                text, final = browser.page_text(args.url)
                print(f"final_url: {final}\n{text[:args.chars]}")
    except CDPError as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
