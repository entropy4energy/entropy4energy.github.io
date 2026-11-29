"""Browser checks of the CHAOS overview's public face, which names what an account
gives and links to nothing behind the sign-in, and checks of what the build
publishes: every page, script and style a built page refers to on the site is in
this build, and the overview asks the gate for its public counts only. Made-up
answers only.

    make && python tests/test_chaos_face.py --dist dist
"""
import argparse
import functools
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright

WIDTHS = [320, 375, 600, 768, 800, 1024, 1100, 1440]
SITE_HOSTS = ("s4e.ai", "chaos.s4e.ai", "www.s4e.ai")
# the gate's public pages: its documentation, sign-in, sign-out, accounts and keys, the site's usage events;
# CHAOS-Agent's door
GATE_PUBLIC = re.compile(r"^/API/(\?(help|schema|stats)\b.*|signin|signout|account|keys|events)?$|^/chaos/agent/$")


def unbuilt(dist, page, ref):
    """The site address ref (on the page at dist/page) names, when this build has no file for it; else None."""
    base = "https://s4e.ai/" + page
    full = urljoin(base, ref)
    u = urlsplit(full)
    if u.scheme not in ("http", "https") or u.hostname not in SITE_HOSTS:
        return None
    path = u.path
    if GATE_PUBLIC.match(path + ("?" + u.query if u.query and path.endswith("/API/") else "")):
        return None
    if path in ("", "/"):
        return None
    rel = path.lstrip("/")
    for cand in (rel, rel + ".html", rel.rstrip("/") + "/index.html"):
        if (dist / cand).is_file():
            return None
    if u.hostname == "s4e.ai" and re.match(r"^/(xrd|loop|fusion-mirrors/api)(/|$)", path):
        return None   # other apps on the same host
    return full


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        # Extensionless pages, as on the production server.
        target, _, query = self.path.partition("?")
        if not Path(target).suffix and Path(self.directory, target.lstrip("/") + ".html").is_file():
            self.path = target + ".html" + ("?" + query if query else "")
        super().do_GET()

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    dist = args.dist.resolve()
    checks = []

    def check(ok, label):
        if not ok:
            raise AssertionError(label)
        checks.append(label)

    # what the build publishes: every page, script and style the CHAOS and tools pages name on the site is in the build
    check(len(list(dist.glob("*.html"))) > 10, "the build has its pages")
    pages = [dist / n for n in ("chaos.html", "tools.html", "terms.html", "index.html") if (dist / n).is_file()]
    check(len(pages) == 4, "the CHAOS, tools, terms and home pages are built")
    missing = []
    for p in pages:
        for ref in re.findall(r'(?:src|href|action)="([^"#][^"]*)"', p.read_text()):
            gone = unbuilt(dist, p.name, ref)
            if gone:
                missing.append(f"{p.name}: {gone}")
    check(not missing, "every site address these pages name is built: " + "; ".join(missing[:5]))
    for js in sorted((dist / "js").glob("*.js")):
        for ref in re.findall(r'["\'](/API/[^"\']*)["\']', js.read_text()):
            check(GATE_PUBLIC.match(ref.split("#")[0]) or ref.startswith("/API/chaos/?"), f"{js.name} asks the gate for public pages only ({ref})")

    # every page: each script, style and image it loads from the site is in the build (a file left out of the build
    # is never asked for)
    for p in sorted(dist.glob("*.html")):
        text = p.read_text()
        for kind, rx in (("script", r'<script[^>]+src="([^"]+)"'), ("style", r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"|<link[^>]+href="([^"]+\.css[^"]*)"'),
                         ("image", r'<img[^>]+src="([^"]+)"')):
            refs = [r for m in re.findall(rx, text) for r in (m if isinstance(m, tuple) else (m,)) if r]
            gone = [r for r in refs if unbuilt(dist, p.name, r)]
            check(not gone, f"{p.name}: every {kind} it loads from the site is built {gone[:2]}")

    # the built pages: nothing behind the sign-in in what every visitor receives
    built = dist / "chaos.html"
    html = built.read_text()
    plain = re.sub(r"<script\b.*?</script>", "", html, flags=re.S)
    check(not re.search(r'<script[^>]+src="js/chaos', html), "the overview loads no CHAOS script")
    check("Miedema" not in plain, "no value the oxide systems do not have")
    # every data- attribute on the overview is one a built script or style reads (no hooks for a script not built)
    read = " ".join(f.read_text() for f in list((dist / "js").glob("*.js")) + list((dist / "css").glob("*.css"))) + html
    attrs = set(re.findall(r"\s(data-[a-z0-9-]+)=", plain))
    unread = sorted(a for a in attrs if len(re.findall(re.escape(a) + r"(?![a-z0-9-])", read)) < 2 and a.removeprefix("data-") not in read)
    check(not unread, f"every data- attribute of the overview is read by the build {unread}")

    server = ThreadingHTTPServer(("localhost", 0), functools.partial(Handler, directory=str(dist)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://localhost:{server.server_port}"
    asked = []

    def gate(route):
        asked.append(route.request.url)
        return route.fulfill(status=200, content_type="application/json", body='{"release": "madeup"}')

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
            # a gate that would let anything in: the page asks it for nothing but the public counts, and adds nothing
            ctx.route(origin + "/API/**", gate)
            page = ctx.new_page()
            page.goto(origin + "/chaos.html")
            page.wait_for_load_state("networkidle")
            label = "signed out or in: "
            private = [u for u in asked if not re.search(r"/API/chaos/\?stats$", u)]
            check(not private, label + "the page asks the gate for its public counts only " + repr(private[:3]))
            check(any("?stats" in u for u in asked), label + "the counts come from ?stats")
            check(page.evaluate("[...document.documentElement.attributes].map(a => a.name)") == ["lang"], label + "the page element carries only its language")
            check(page.locator(".access-card, form[role=search]").count() == 0, label + "no search, no cards")
            hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
            check(not [h for h in hrefs if unbuilt(dist, "chaos.html", h)], label + "every link leads to a built page or the public API")
            check(page.locator(".chaos-hero h1").inner_text() == "CHAOS", label + "the band")
            check(page.locator("#chaos-cta a").all_inner_texts() == ["Sign in to CHAOS", "Get an account"], label + "the sign-in")
            check(page.locator(".chaos-offer dt").all_inner_texts() == ["API", "CHAOS-Agent"], label + "what an account gives")
            check(page.locator(".chaos-offer a").all_inner_texts() == ["Documentation, fields and examples"], label + "only the public documentation links")
            check(page.locator('.product-nav[data-product="chaos"] a').all_inner_texts() == ["Overview", "API"], label + "public tabs only")
            check(page.locator("a.ptable-cell, a.chaos-stat").count() == 0, label + "counts are plain")
            for w in WIDTHS:
                page.set_viewport_size({"width": w, "height": 800})
                over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                check(over <= 0, f"{w} px: no sideways scroll ({over})")
                rows = page.evaluate("new Set([...document.querySelectorAll('.chaos-hero .chaos-stat')].map(e => e.getBoundingClientRect().top)).size")
                check(rows in (1, 2, 4), f"{w} px: the four counts in even rows ({rows})")
            page.set_viewport_size({"width": 1280, "height": 900})
            if args.screenshots:
                page.screenshot(path=str(args.screenshots / "face_out.png"), full_page=True)
            ctx.close()
            browser.close()
    finally:
        server.shutdown()
    print(f"{len(checks)} checks passed")


if __name__ == "__main__":
    main()
