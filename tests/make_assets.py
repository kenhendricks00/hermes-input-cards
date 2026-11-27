"""Rebuild the icon PNGs and the README banner with LOCAL headless Edge.

  PYTHONPATH= uv run --no-project --with playwright python tests/make_assets.py
"""
import importlib.util
from pathlib import Path
import tempfile
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('input_card', ROOT / 'skills/input-cards/scripts/input_card.py')
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)

THEME = (':root{--foreground:#ececee;--muted-foreground:#9a9ca3;--border:#34363c;--card:#1b1c20;color-scheme:dark}'
         "body{margin:0;font-family:'Segoe UI',Inter,Helvetica,Arial,sans-serif;color:var(--foreground)}")

BANNER = """<!doctype html><meta charset="utf-8"><style>THEME
html,body{width:1200px;height:600px;overflow:hidden}
body{background:radial-gradient(900px 500px at 100% 0,#1b2230,transparent),#0f1013;display:flex;align-items:center;padding:0 80px;gap:56px;box-sizing:border-box}
.l{flex:1}.l img{width:120px;height:120px}
.l h1{font-size:64px;margin:46px 0 14px;font-weight:700;color:#f3f4f6;letter-spacing:-.5px}
.l p{font-size:26px;line-height:1.4;color:#9aa1ae;margin:0;max-width:520px}
.r{width:400px;flex:none}</style>
<div class="l"><img src="ICON"><h1>Input Cards</h1><p>Give your Hermes agent an API key without pasting it into chat.</p></div>
<div class="r">CARD</div>"""


def main():
    assets, docs = ROOT / 'assets', ROOT / 'docs'
    docs.mkdir(exist_ok=True)
    icon = (assets / 'icon.svg').resolve().as_uri()
    with tempfile.TemporaryDirectory(prefix='ic-assets-') as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        ctx = browser.new_context(device_scale_factor=1)
        ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(('file://', 'data:')) else r.abort())
        page = ctx.new_page()
        for size in (512, 256, 128, 64):
            page.set_viewport_size({'width': size, 'height': size})
            page.set_content(f'<style>body{{margin:0}}img{{display:block}}</style><img src="{icon}" width="{size}" height="{size}">')
            page.wait_for_timeout(100)
            page.screenshot(path=str(assets / f'icon-{size}.png'), omit_background=True)

        banner_card = card.render('waiting', 'OPENWEATHER_API_KEY', 'API key',
                                  "Paste your OpenWeather API key. It's saved securely and never shows up in chat.",
                                  'https://home.openweathermap.org/api_keys')
        f = Path(temp) / 'banner.html'
        f.write_text(BANNER.replace('THEME', THEME).replace('ICON', icon).replace('CARD', banner_card), encoding='utf-8')
        page.set_viewport_size({'width': 1200, 'height': 600})
        page.goto(f.as_uri())
        page.wait_for_timeout(300)
        page.screenshot(path=str(docs / 'banner.png'))
        browser.close()
    print('Wrote assets/icon-{512,256,128,64}.png, docs/banner.png')


if __name__ == '__main__':
    main()
