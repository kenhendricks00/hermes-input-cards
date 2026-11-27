"""Optional LOCAL Playwright check and README screenshots. No remote browser, no network.

  PYTHONPATH= uv run --no-project --with playwright python tests/browser_check.py

Each card is wrapped in a small host page that stands in for Hermes (theme variables, dark or light
background). All non-local requests are blocked.
"""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
from pathlib import Path
import tempfile
import threading
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('input_card', ROOT / 'skills/input-cards/scripts/input_card.py')
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)

DARK = '--foreground:#ececee;--muted-foreground:#9a9ca3;--border:#34363c;--card:#1b1c20;color-scheme:dark'
LIGHT = '--foreground:#16171a;--muted-foreground:#5f636b;--border:#e3e4e8;--card:#ffffff;color-scheme:light'

HOST = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>:root{THEME}html{background:BG}body{margin:0;padding:16px;font-family:'Segoe UI',Inter,Helvetica,Arial,sans-serif;color:var(--foreground,#16171a)}</style>
</head><body>CARD</body></html>"""

NAME = 'OPENWEATHER_API_KEY'
DESC = "Paste your OpenWeather API key. It's saved securely and never shows up in chat."
HELP = 'https://home.openweathermap.org/api_keys'


def luminance(rgb):
    vals = [int(x) / 255 for x in rgb[rgb.index('(') + 1:rgb.index(')')].split(',')[:3]]
    vals = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def main():
    docs = ROOT / 'docs'
    docs.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ic-browser-') as temp:
        site = Path(temp)

        def write(name, state, theme=DARK, bg='#141518'):
            page = card.render(state, NAME, 'API key', DESC, HELP)
            (site / f'{name}.html').write_text(HOST.replace('THEME', theme).replace('BG', bg).replace('CARD', page),
                                               encoding='utf-8')

        for state in ('waiting', 'saved', 'skipped'):
            write(state, state)
            write(f'{state}-light', state, LIGHT, '#ffffff')

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Quiet, directory=str(site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}/'
        blocked, errors, passed = [], [], []

        def route(r):
            if r.request.url.startswith(('http://127.0.0.1:', 'data:')):
                r.continue_()
            else:
                blocked.append(r.request.url)
                r.abort()

        try:
            with sync_playwright() as pw:
                # Existing local Edge only. Never download a browser implicitly.
                browser = pw.chromium.launch(channel='msedge', headless=True)

                def open_page(name, width=640, height=600):
                    ctx = browser.new_context(viewport={'width': width, 'height': height}, device_scale_factor=2)
                    ctx.route('**/*', route)
                    pg = ctx.new_page()
                    pg.on('pageerror', lambda e: errors.append(f'{name}: {e}'))
                    pg.goto(base + name + '.html')
                    pg.wait_for_load_state('networkidle')
                    pg.wait_for_timeout(300)
                    return pg

                def snap(pg, out):
                    box = pg.locator('.ic-card').bounding_box()
                    pg.screenshot(path=str(docs / out), clip={'x': 0, 'y': 0, 'width': pg.viewport_size['width'],
                                                               'height': box['y'] + box['height'] + 16})

                # Waiting card: content, no inputs of any kind, help link, screenshot.
                pg = open_page('waiting')
                c = pg.locator('.ic-card')
                assert c.get_attribute('data-state') == 'waiting'
                assert pg.locator('input, textarea, select, button, form, [contenteditable]').count() == 0
                txt = c.inner_text()
                for t in ('Secrets', 'API key', NAME, "Enter it in Hermes's secure prompt",
                          'Stored securely, never shown to your Bot', 'Waiting'):
                    assert t in txt, t
                assert pg.get_by_text('Where to find it').get_attribute('href') == HELP
                snap(pg, 'waiting.png')
                passed.append('waiting card: content, help link, no input elements')

                # Saved pill: collapsed, hover-only toggle states, expand and collapse.
                pg = open_page('saved')
                det = pg.locator('details.ic-card')
                summary = det.locator('summary')
                toggle = summary.locator('.tg')
                assert det.evaluate('e => e.open') is False
                assert 'Saved \u00b7 API key' in summary.inner_text()
                assert not pg.locator('.body').is_visible()
                pg.mouse.move(630, 590)
                pg.wait_for_timeout(200)
                snap(pg, 'saved.png')
                for expanded in (False, True):
                    pg.mouse.move(630, 590)
                    pg.wait_for_timeout(200)
                    assert toggle.evaluate('e => getComputedStyle(e).opacity') == '0', ('rest', expanded)
                    summary.hover(position={'x': 40, 'y': 20})
                    pg.wait_for_timeout(200)
                    assert toggle.evaluate('e => getComputedStyle(e).opacity') == '1', ('card hover', expanded)
                    assert toggle.evaluate('e => getComputedStyle(e).backgroundColor') == 'rgba(0, 0, 0, 0)', expanded
                    toggle.hover()
                    pg.wait_for_timeout(200)
                    assert toggle.evaluate('e => getComputedStyle(e).backgroundColor') != 'rgba(0, 0, 0, 0)', expanded
                    assert toggle.locator('.t-close' if expanded else '.t-open').is_visible()
                    assert not toggle.locator('.t-open' if expanded else '.t-close').is_visible()
                    if not expanded:
                        toggle.click()
                        pg.wait_for_timeout(150)
                        assert det.evaluate('e => e.open') is True
                        assert pg.locator('.body').is_visible()
                        assert 'Saved securely and kept private' in pg.locator('.body').inner_text()
                pg.mouse.move(630, 590)
                pg.wait_for_timeout(200)
                snap(pg, 'saved-expanded.png')
                summary.click()
                pg.wait_for_timeout(150)
                assert det.evaluate('e => e.open') is False and not pg.locator('.body').is_visible()
                passed.append('saved pill: toggle hidden at rest, shown on card hover, circle only on toggle hover, '
                              'both collapsed and expanded; expand and collapse work')

                pg = open_page('skipped')
                assert 'Skipped \u00b7 API key' in pg.locator('summary').inner_text()
                pg.mouse.move(630, 590)
                pg.wait_for_timeout(200)
                snap(pg, 'skipped.png')
                passed.append('skipped pill renders')

                # Touch devices: toggle stays visible (no hover:hover media match).
                ctx = browser.new_context(viewport={'width': 390, 'height': 600}, has_touch=True, is_mobile=True)
                ctx.route('**/*', route)
                pg = ctx.new_page()
                pg.goto(base + 'saved.html')
                pg.wait_for_timeout(300)
                assert pg.locator('.tg').evaluate('e => getComputedStyle(e).opacity') == '1'
                passed.append('touch: toggle always visible')

                # 360px: no horizontal overflow in any state, collapsed and expanded.
                for state in ('waiting', 'saved', 'skipped'):
                    pg = open_page(state, 360, 700)
                    assert pg.evaluate('document.documentElement.scrollWidth <= innerWidth'), state
                    if state != 'waiting':
                        pg.locator('summary').click()
                        pg.wait_for_timeout(100)
                        assert pg.evaluate('document.documentElement.scrollWidth <= innerWidth'), state + ' open'
                    box = pg.locator('.ic-card').bounding_box()
                    assert box['x'] >= 0 and box['x'] + box['width'] <= 360, (state, box)
                passed.append('360px: no horizontal overflow')

                # Light theme: text readable against the page.
                for state in ('waiting', 'saved', 'skipped'):
                    pg = open_page(f'{state}-light')
                    if state != 'waiting':
                        pg.locator('summary').click()
                    for sel in ('.ic-t', '.ic-d'):
                        color = pg.locator(sel).first.evaluate('e => getComputedStyle(e).color')
                        ratio = contrast(color, 'rgb(255, 255, 255)')
                        assert ratio >= 4.5, (state, sel, color, ratio)
                passed.append('light theme: title and description contrast >= 4.5:1')

                assert not errors, errors
                assert not blocked, blocked
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
    for item in passed:
        print('PASS', item)
    print('LOCAL Edge headless, all non-local requests blocked (none attempted), zero page errors.')
    print('Screenshots: docs/waiting.png, saved.png, saved-expanded.png, skipped.png')


if __name__ == '__main__':
    main()
