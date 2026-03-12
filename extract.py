#!/usr/bin/env python3
"""
Frame Extractor — Google Sites Edition
Fully renders pages with Playwright (headless Chromium) before extracting.
Works on any Google Sites page, including unblocked game embeds.

Install:
    pip install flask requests beautifulsoup4 playwright
    playwright install chromium

Run:
    python app.py  →  http://localhost:5000
"""

import re
import asyncio
from urllib.parse import urljoin, urlparse, unquote
from flask import Flask, request, jsonify, render_template_string
import requests as req_lib
from bs4 import BeautifulSoup

app = Flask(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Service detector
# ─────────────────────────────────────────────────────────────────────────────

KNOWN_SERVICES = [
    (r'docs\.google\.com/document',                  'Google Docs'),
    (r'docs\.google\.com/spreadsheets',              'Google Sheets'),
    (r'docs\.google\.com/presentation',              'Google Slides'),
    (r'docs\.google\.com/forms',                     'Google Forms'),
    (r'docs\.google\.com/drawings',                  'Google Drawings'),
    (r'calendar\.google\.com',                       'Google Calendar'),
    (r'maps\.google\.com|google\.com/maps',          'Google Maps'),
    (r'youtube\.com/embed|youtu\.be',                'YouTube'),
    (r'drive\.google\.com',                          'Google Drive'),
    (r'lookerstudio\.google\.com|datastudio\.google', 'Looker Studio'),
    (r'script\.google\.com',                         'Apps Script'),
    (r'jamboard\.google\.com',                       'Jamboard'),
    (r'miro\.com',                                   'Miro'),
    (r'figma\.com',                                  'Figma'),
    (r'airtable\.com',                               'Airtable'),
    (r'notion\.so',                                  'Notion'),
    (r'canva\.com',                                  'Canva'),
    (r'padlet\.com',                                 'Padlet'),
    (r'scratch\.mit\.edu',                           'Scratch'),
    (r'github\.io',                                  'GitHub Pages'),
    (r'itch\.io',                                    'itch.io'),
    (r'coolmathgames\.com',                          'Cool Math Games'),
]


def detect_service(url: str) -> str:
    for pat, name in KNOWN_SERVICES:
        if re.search(pat, url, re.I):
            return name
    return ''


# ─────────────────────────────────────────────────────────────────────────────
# Frame builder
# ─────────────────────────────────────────────────────────────────────────────

def build_frame(idx, src, ftype, attrs, raw, base_url):
    if src and not src.startswith(('http', 'data:', 'blob:', '//')):
        src = urljoin(base_url, src) if base_url else src
    elif src and src.startswith('//'):
        src = 'https:' + src
    if not src:
        src = '(no src)'
    raw = raw.strip()
    if len(raw) > 1000:
        raw = raw[:1000] + '\n… (truncated)'
    return {
        'index':   idx,
        'src':     src,
        'type':    ftype,
        'service': detect_service(src) if src != '(no src)' else '',
        'width':   attrs.get('width',   '—') or '—',
        'height':  attrs.get('height',  '—') or '—',
        'title':   attrs.get('title',   '—') or '—',
        'allow':   attrs.get('allow',   '—') or '—',
        'loading': attrs.get('loading', '—') or '—',
        'raw_html': raw,
    }


def tag_attrs(tag):
    return {k: (tag.get(k) or '—') for k in ('width','height','title','allow','loading')}


# ─────────────────────────────────────────────────────────────────────────────
# Parser  — 6 strategies
# ─────────────────────────────────────────────────────────────────────────────

# URLs to skip — Google infrastructure, not embeds
SKIP_URL_FRAGMENTS = (
    'googleapis.com/css', 'gstatic.com', 'google-analytics',
    'googletagmanager', 'accounts.google.com', 'oauth',
    'fonts.googleapis', '/recaptcha/', '/jsapi', 'plus.google',
    'apis.google.com', 'translate.google', 'support.google',
    'policies.google', 'google.com/policies',
)

# URL fragments that suggest it's actually a page/embed worth capturing
KEEP_URL_FRAGMENTS = (
    'embed', 'game', 'play', 'iframe', '.html', '.htm',
    'github.io', 'itch.io', 'scratch.mit', 'drive.google', 'docs.google',
    'youtube.com/embed', 'maps.google', 'calendar.google',
    'lookerstudio', 'miro.com', 'figma.com', 'padlet', 'airtable',
    'view', 'pub?', 'export', 'preview',
)


def is_skip_url(url: str) -> bool:
    return any(s in url for s in SKIP_URL_FRAGMENTS)


def is_keep_url(url: str) -> bool:
    return any(k in url for k in KEEP_URL_FRAGMENTS)


def parse_html(html: str, base_url: str = '') -> dict:
    soup = BeautifulSoup(html, 'html.parser')
    frames = []
    seen = set()

    def add(src, ftype, attrs=None, raw=''):
        key = (src or '').strip().lower().rstrip('/')
        if key and key in seen:
            return
        if key:
            seen.add(key)
        frames.append(build_frame(len(frames)+1, src, ftype, attrs or {}, raw, base_url))

    # ── 1. <iframe> ──────────────────────────────────────────────────────────
    for tag in soup.find_all('iframe'):
        src = (tag.get('src') or tag.get('data-src') or
               tag.get('data-original-src') or '')
        add(src, 'iframe', tag_attrs(tag), str(tag))

    # ── 2. <object> / <embed> ────────────────────────────────────────────────
    for tag in soup.find_all('object'):
        if tag.get('data'):
            add(tag['data'], 'object', tag_attrs(tag), str(tag))
    for tag in soup.find_all('embed'):
        if tag.get('src'):
            add(tag['src'], 'embed', tag_attrs(tag), str(tag))

    # ── 3. Google Sites widget elements with data-* ──────────────────────────
    DATA_ATTRS = ('data-embed-url','data-src','data-url','data-iframely-url','data-original-src')
    for tag in soup.find_all(True):
        if tag.name in ('iframe','object','embed','script','style','link'):
            continue
        for attr in DATA_ATTRS:
            val = (tag.get(attr) or '').strip()
            if val and val.startswith('http'):
                add(val, 'gsites_widget',
                    {'width': tag.get('width','—'), 'height': tag.get('height','—'),
                     'title': tag.get('title','—'), 'allow':'—', 'loading':'—'},
                    str(tag)[:800])
                break

    # ── 4 & 5. Inline <script> scanning ─────────────────────────────────────
    raw_scripts = []

    for script in soup.find_all('script'):
        content = script.string or ''
        if not content.strip():
            continue
        raw_scripts.append(content)

        # 4a. Percent-encoded https:// URLs (AF_initDataCallback payloads)
        for m in re.finditer(
            r'https?%3A%2F%2F[A-Za-z0-9%._~:/?#\[\]@!$&\'()*+,;=\-]+', content
        ):
            candidate = unquote(m.group(0))
            candidate = re.sub(r'["\'\\\s,\]\[]+$', '', candidate)
            if len(candidate) > 12 and not is_skip_url(candidate):
                add(candidate, 'json_blob', {},
                    f'Decoded from AF_initDataCallback:\n{candidate}')

        # 4b. Plain https:// URLs in JSON string values — catch ALL embeddable ones
        for m in re.finditer(r'"(https?://[^"\\]{10,})"', content):
            candidate = m.group(1)
            if is_skip_url(candidate):
                continue
            if is_keep_url(candidate):
                add(candidate, 'json_blob', {},
                    f'Found in script JSON:\n{candidate}')

        # 5. src= / url= variable assignments
        for m in re.finditer(
            r'''(?:\.src|\.url|src|url|href)\s*[=:]\s*['"]([^'"]{10,})['"]''',
            content, re.I
        ):
            candidate = m.group(1)
            if (candidate.startswith('http') and
                    not is_skip_url(candidate) and
                    not candidate.endswith(('.js', '.css', '.png', '.jpg', '.gif'))):
                add(candidate, 'script_inject', {},
                    f'Script src= assignment:\n{m.group(0)[:300]}')

    # ── 6. Catch-all data-* attribute sweep ──────────────────────────────────
    for tag in soup.find_all(True, attrs=True):
        if tag.name in ('iframe','object','embed','script','style','link'):
            continue
        for attr_name, attr_val in tag.attrs.items():
            if not isinstance(attr_val, str):
                continue
            if (attr_name.startswith('data-') and
                    any(x in attr_name for x in ('url','src','embed','href')) and
                    attr_val.startswith('http') and
                    not is_skip_url(attr_val)):
                add(attr_val, 'data_attr',
                    {'width':'—','height':'—','title':'—','allow':'—','loading':'—'},
                    f'<{tag.name} {attr_name}="{attr_val[:200]}">')

    return {'frames': frames, 'raw_scripts': raw_scripts}


# ─────────────────────────────────────────────────────────────────────────────
# Playwright renderer
# ─────────────────────────────────────────────────────────────────────────────

async def _render(url: str):
    from playwright.async_api import async_playwright, TimeoutError as PWT

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=['--no-sandbox','--disable-setuid-sandbox',
                  '--disable-dev-shm-usage','--disable-gpu'],
        )
        ctx = await browser.new_context(
            user_agent=(
                'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/124.0.0.0 Safari/537.36'
            ),
            viewport={'width': 1280, 'height': 900},
            extra_http_headers={'Accept-Language': 'en-US,en;q=0.9'},
        )
        page = await ctx.new_page()

        try:
            await page.goto(url, wait_until='domcontentloaded', timeout=30_000)
        except PWT:
            raise RuntimeError('Page load timed out (30 s).')
        except Exception as e:
            raise RuntimeError(f'Navigation error: {e}')

        # Wait for network idle then give JS time to render
        try:
            await page.wait_for_load_state('networkidle', timeout=15_000)
        except PWT:
            pass

        await page.wait_for_timeout(3000)
        # Scroll to trigger lazy-loads
        await page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
        await page.wait_for_timeout(1500)
        await page.evaluate('window.scrollTo(0, 0)')
        await page.wait_for_timeout(500)

        html  = await page.content()
        title = await page.title()
        await browser.close()
        return html, title


def playwright_render(url: str):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_render(url))
    finally:
        loop.close()


# ─────────────────────────────────────────────────────────────────────────────
# Fallback: plain requests
# ─────────────────────────────────────────────────────────────────────────────

def requests_fetch(url: str):
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/124.0.0.0 Safari/537.36'
        ),
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
    }
    r = req_lib.get(url, headers=headers, timeout=20, allow_redirects=True)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, 'html.parser')
    title = (soup.title.string or '').strip() if soup.title else ''
    return r.text, title


# ─────────────────────────────────────────────────────────────────────────────
# Flask routes
# ─────────────────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template_string(HTML_PAGE)


@app.route('/extract', methods=['POST'])
def extract():
    body = request.get_json(force=True) or {}
    url  = body.get('url', '').strip()
    mode = body.get('mode', 'auto')

    if not url:
        return jsonify({'error': 'No URL provided.'}), 400
    if urlparse(url).scheme not in ('http', 'https'):
        return jsonify({'error': 'URL must start with http:// or https://'}), 400

    is_gsites = 'sites.google.com' in url.lower()
    use_browser = mode == 'browser' or (mode == 'auto' and is_gsites)

    html = title = method = ''

    if use_browser:
        try:
            html, title = playwright_render(url)
            method = 'playwright (headless Chromium)'
        except RuntimeError as e:
            try:
                html, title = requests_fetch(url)
                method = f'requests (playwright failed: {e})'
            except Exception as e2:
                return jsonify({'error': f'Browser: {e} | Fallback: {e2}'}), 502
        except Exception as e:
            return jsonify({'error': str(e)}), 500
    else:
        try:
            html, title = requests_fetch(url)
            method = 'requests'
        except req_lib.exceptions.HTTPError as e:
            if e.response.status_code == 403 and mode == 'auto':
                try:
                    html, title = playwright_render(url)
                    method = 'playwright (escalated from 403)'
                except Exception as e2:
                    return jsonify({'error': f'HTTP 403 + browser failed: {e2}'}), 502
            else:
                return jsonify({'error': f'HTTP {e.response.status_code}'}), 502
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    result = parse_html(html, base_url=url)

    return jsonify({
        'url':           url,
        'page_title':    title,
        'frame_count':   len(result['frames']),
        'frames':        result['frames'],
        'render_method': method,
        'html_length':   len(html),
        'script_count':  len(result['raw_scripts']),
        'raw_scripts':   result['raw_scripts'],
    })


@app.route('/extract-html', methods=['POST'])
def extract_html_route():
    body     = request.get_json(force=True) or {}
    html     = body.get('html', '').strip()
    base_url = body.get('base_url', '').strip()

    if not html:
        return jsonify({'error': 'No HTML provided.'}), 400

    soup  = BeautifulSoup(html, 'html.parser')
    title = (soup.title.string or '').strip() if soup.title else ''
    result = parse_html(html, base_url=base_url)

    return jsonify({
        'url':           base_url or '(pasted HTML)',
        'page_title':    title,
        'frame_count':   len(result['frames']),
        'frames':        result['frames'],
        'render_method': 'html-paste',
        'html_length':   len(html),
        'script_count':  len(result['raw_scripts']),
        'raw_scripts':   result['raw_scripts'],
    })


# ─────────────────────────────────────────────────────────────────────────────
# UI
# ─────────────────────────────────────────────────────────────────────────────

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Frame Extractor · Google Sites</title>
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&family=Inter:wght@300;400;500&display=swap');
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#07080d;--s1:#0c0e16;--s2:#12151f;--s3:#181c28;
  --b1:#1e2235;--b2:#283050;
  --green:#22d3a0;--blue:#38bdf8;--amber:#fbbf24;
  --red:#f87171;--purple:#a78bfa;--pink:#f472b6;
  --text:#e2e8f0;--sub:#8899aa;--dim:#445566;
}
body{
  background:var(--bg);color:var(--text);
  font-family:'Inter',sans-serif;font-size:14px;
  min-height:100vh;padding:44px 20px 100px;
  display:flex;flex-direction:column;align-items:center;
}
body::after{
  content:'';position:fixed;inset:0;pointer-events:none;z-index:0;
  background:repeating-linear-gradient(0deg,transparent,transparent 2px,rgba(0,0,0,.07) 2px,rgba(0,0,0,.07) 4px);
}
.w{position:relative;z-index:1;width:100%;max-width:800px}
.eyebrow{
  font-family:'JetBrains Mono',monospace;font-size:10px;
  letter-spacing:.25em;text-transform:uppercase;color:var(--green);
  display:flex;align-items:center;gap:10px;margin-bottom:18px;
}
.eyebrow::before{content:'';width:28px;height:1px;background:var(--green);opacity:.6}
h1{font-family:'JetBrains Mono',monospace;font-weight:700;font-size:clamp(22px,3.8vw,36px);letter-spacing:-.03em;line-height:1.1}
h1 .g{color:var(--green)}h1 .d{color:var(--dim)}
.sub{margin-top:8px;color:var(--sub);font-size:13px;font-weight:300;line-height:1.75;max-width:580px}
header{margin-bottom:40px}
.tabs{display:flex;background:var(--s1);border:1px solid var(--b1);border-radius:10px;padding:4px;margin-bottom:12px}
.tab{flex:1;background:none;border:none;border-radius:7px;font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:.06em;text-transform:uppercase;color:var(--sub);padding:9px;cursor:pointer;transition:all .18s}
.tab:hover{color:var(--text);opacity:1}
.tab.on{background:var(--s2);color:var(--green);border:1px solid var(--b2)}
.panel{display:none}.panel.on{display:block}
.card{background:var(--s1);border:1px solid var(--b1);border-radius:10px;padding:22px;margin-bottom:12px}
.clabel{font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:.15em;text-transform:uppercase;color:var(--dim);margin-bottom:11px}
.row{display:flex;gap:8px}
input[type=text],textarea{flex:1;background:var(--bg);border:1px solid var(--b2);border-radius:7px;color:var(--text);font-family:'JetBrains Mono',monospace;font-size:12px;padding:10px 13px;outline:none;transition:border-color .2s}
textarea{resize:vertical;min-height:120px;font-size:11px;line-height:1.65}
input:focus,textarea:focus{border-color:var(--green)}
input::placeholder,textarea::placeholder{color:var(--dim)}
.modes{display:flex;flex-wrap:wrap;gap:7px;margin-top:10px}
.mpill{font-family:'JetBrains Mono',monospace;font-size:10px;padding:5px 12px;border:1px solid var(--b1);border-radius:20px;color:var(--sub);cursor:pointer;transition:all .18s;user-select:none}
.mpill:hover{border-color:var(--b2);color:var(--text)}
.mpill.on{border-color:var(--green);color:var(--green);background:rgba(34,211,160,.07)}
.btn{background:var(--green);color:#000;border:none;border-radius:7px;font-family:'JetBrains Mono',monospace;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:10px 20px;cursor:pointer;transition:opacity .18s,transform .1s;white-space:nowrap}
.btn:hover{opacity:.8}.btn:active{transform:scale(.97)}.btn:disabled{opacity:.3;cursor:not-allowed}
.btn-sm{font-size:10px;padding:5px 11px;border-radius:5px}
.btn-ghost{background:transparent;color:var(--sub);border:1px solid var(--b2)}
.btn-ghost:hover{border-color:var(--green);color:var(--green);opacity:1}
.btn-blue{background:var(--blue)}
.info,.warn{margin-top:11px;padding:10px 13px;font-size:12px;line-height:1.7;border-radius:0 6px 6px 0}
.info{background:rgba(56,189,248,.06);border-left:2px solid var(--blue);color:#7ab8d4}
.info strong{color:var(--blue)}
.warn{background:rgba(251,191,36,.06);border-left:2px solid var(--amber);color:#c8a050}
.warn strong{color:var(--amber)}
#status{display:none;align-items:center;gap:10px;padding:12px 15px;border-radius:8px;font-family:'JetBrains Mono',monospace;font-size:11px;margin-bottom:12px}
#status.loading{display:flex;background:rgba(34,211,160,.05);border:1px solid rgba(34,211,160,.18);color:var(--green)}
#status.error{display:flex;background:rgba(248,113,113,.07);border:1px solid rgba(248,113,113,.22);color:var(--red)}
.spin{width:14px;height:14px;border-radius:50%;flex-shrink:0;border:2px solid rgba(34,211,160,.2);border-top-color:var(--green);animation:spin .65s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
#results{display:none}#results.on{display:block}
.res-top{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap;gap:8px}
.count{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--sub)}
.count strong{color:var(--green)}
.rmeta{display:flex;align-items:center;gap:8px}
.rchip{font-family:'JetBrains Mono',monospace;font-size:9px;padding:3px 8px;border-radius:4px;color:var(--pink);background:rgba(244,114,182,.07);border:1px solid rgba(244,114,182,.25)}
.ec{background:var(--s1);border:1px solid var(--b1);border-radius:10px;padding:17px 19px;margin-bottom:9px;transition:border-color .18s}
.ec:hover{border-color:var(--b2)}
.ec-top{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;margin-bottom:9px}
.badges{display:flex;gap:5px;flex-wrap:wrap}
.badge{font-family:'JetBrains Mono',monospace;font-size:9px;letter-spacing:.07em;text-transform:uppercase;padding:2px 6px;border-radius:3px;border:1px solid;white-space:nowrap}
.b-n{color:var(--blue);border-color:rgba(56,189,248,.3);background:rgba(56,189,248,.07)}
.b-if{color:var(--green);border-color:rgba(34,211,160,.3);background:rgba(34,211,160,.07)}
.b-gw{color:var(--purple);border-color:rgba(167,139,250,.3);background:rgba(167,139,250,.07)}
.b-jb{color:var(--amber);border-color:rgba(251,191,36,.3);background:rgba(251,191,36,.07)}
.b-si{color:var(--pink);border-color:rgba(244,114,182,.3);background:rgba(244,114,182,.07)}
.b-da{color:var(--sub);border-color:var(--b2);background:transparent}
.b-svc{color:#4dd0e1;border-color:rgba(77,208,225,.3);background:rgba(77,208,225,.07)}
.acts{display:flex;gap:6px;flex-shrink:0}
.ec-url{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--sub);word-break:break-all;line-height:1.65;margin-bottom:7px}
.ec-url a{color:var(--blue);text-decoration:none}.ec-url a:hover{text-decoration:underline}
.ec-attrs{display:flex;flex-wrap:wrap;gap:4px}
.atag{font-family:'JetBrains Mono',monospace;font-size:9px;background:rgba(255,255,255,.03);border:1px solid var(--b1);border-radius:3px;padding:2px 6px;color:var(--dim)}
.atag em{color:#7ab8d4;font-style:normal}
.tgl{margin-top:9px;width:100%;text-align:left;background:none;border:1px dashed var(--b2);border-radius:5px;padding:5px 9px;font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--dim);cursor:pointer;letter-spacing:.05em;transition:all .18s}
.tgl:hover{border-color:var(--sub);color:var(--text);opacity:1}
.raw{display:none;margin-top:7px;background:var(--bg);border:1px solid var(--b1);border-radius:6px;padding:11px;font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--sub);white-space:pre-wrap;word-break:break-all;line-height:1.6;max-height:320px;overflow-y:auto}
.scripts-section{margin-top:20px}
.scripts-hdr{display:flex;align-items:center;justify-content:space-between;cursor:pointer;padding:12px 16px;background:var(--s1);border:1px solid var(--b1);border-radius:10px;transition:border-color .18s;user-select:none}
.scripts-hdr:hover{border-color:var(--b2)}
.scripts-title{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--sub)}
.scripts-body{display:none;margin-top:4px}
.sblock{background:var(--s1);border:1px solid var(--b1);border-radius:8px;padding:14px;margin-bottom:6px}
.snum{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--dim);margin-bottom:6px}
.spre{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--sub);white-space:pre-wrap;word-break:break-all;line-height:1.6;max-height:260px;overflow-y:auto;background:var(--bg);border:1px solid var(--b1);border-radius:5px;padding:10px}
.empty{text-align:center;padding:52px 20px;color:var(--dim)}
.empty .ico{font-size:36px;margin-bottom:12px}
.empty p{color:var(--sub);font-size:13px;line-height:1.8;margin-top:6px}
.how{margin-top:18px;padding:17px 19px;background:rgba(255,255,255,.013);border:1px dashed var(--b1);border-radius:10px}
.how h3{font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:.15em;text-transform:uppercase;color:var(--sub);margin-bottom:11px}
.hg{display:grid;grid-template-columns:24px 1fr;gap:5px 12px;font-size:12px;color:var(--dim);line-height:1.65}
.hn{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--green)}
.hg code{font-family:'JetBrains Mono',monospace;font-size:10px;background:rgba(255,255,255,.06);border-radius:3px;padding:1px 5px;color:var(--text)}
.toast{position:fixed;bottom:26px;left:50%;transform:translateX(-50%) translateY(12px);background:var(--green);color:#000;font-family:'JetBrains Mono',monospace;font-size:11px;font-weight:700;padding:8px 18px;border-radius:100px;opacity:0;transition:opacity .2s,transform .2s;pointer-events:none;z-index:999}
.toast.on{opacity:1;transform:translateX(-50%) translateY(0)}
</style>
</head>
<body>
<div class="w">

<header>
  <div class="eyebrow">Playwright · BeautifulSoup · Flask</div>
  <h1>Frame<span class="g">_</span>Extractor<span class="d">.py</span></h1>
  <p class="sub">Fully renders Google Sites with headless Chromium, then extracts every embedded source — including game iframes, JSON blobs, and script-injected URLs. Also exposes all raw script source.</p>
</header>

<div class="tabs">
  <button class="tab on" onclick="switchTab('url')">↗ Fetch URL</button>
  <button class="tab" onclick="switchTab('html')">⟨/⟩ Paste HTML</button>
</div>

<div id="pan-url" class="panel on">
  <div class="card">
    <div class="clabel">Target URL</div>
    <div class="row">
      <input type="text" id="urlInput"
        placeholder="https://sites.google.com/view/classroom6x/papas-pizzeria" />
      <button class="btn" id="fetchBtn" onclick="doFetch()">Extract</button>
    </div>
    <div class="modes" id="modeOpts">
      <div class="mpill on" onclick="setMode('auto')" data-m="auto">⚡ Auto</div>
      <div class="mpill" onclick="setMode('browser')" data-m="browser">🌐 Force Browser</div>
      <div class="mpill" onclick="setMode('requests')" data-m="requests">🚀 Fast (no JS)</div>
    </div>
    <div class="info">
      <strong>Google Sites:</strong> Auto-mode detects <code>sites.google.com</code> and launches
      headless Chromium — capturing game iframes that only exist after JavaScript renders.
      Raw <code>AF_initDataCallback</code> script blocks are also extracted and displayed below results.
    </div>
  </div>
</div>

<div id="pan-html" class="panel">
  <div class="card">
    <div class="clabel">Paste Page Source</div>
    <textarea id="htmlInput"
      placeholder="Paste full page source (browser → Ctrl+U → Select All → Copy)…"></textarea>
    <div class="row" style="margin-top:10px">
      <input type="text" id="htmlBase"
        placeholder="Base URL for resolving relative links (optional)" />
      <button class="btn" id="parseBtn" onclick="doPaste()">Parse</button>
    </div>
    <div class="warn">
      <strong>Tip:</strong> Open the page in Chrome → <strong>Ctrl+U</strong> → Select All → Copy → paste here.
      This gives the full raw HTML including all <code>AF_initDataCallback</code> script blocks.
    </div>
  </div>
</div>

<div id="status"><div class="spin"></div><span id="stxt"></span></div>

<div id="results">
  <div class="res-top">
    <div class="count">Found <strong id="countNum">0</strong> embedded source(s)</div>
    <div class="rmeta">
      <span class="rchip" id="rchip" style="display:none"></span>
      <button class="btn btn-ghost btn-sm" onclick="dlAll()">↓ Export</button>
    </div>
  </div>
  <div id="frameList"></div>

  <div class="scripts-section" id="scriptsSection" style="display:none">
    <div class="scripts-hdr" onclick="toggleScripts()">
      <span class="scripts-title">📜 Raw &lt;script&gt; source — <span id="scriptCount">0</span> block(s) found (click to expand)</span>
      <span style="font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--dim)" id="schev">▶</span>
    </div>
    <div class="scripts-body" id="scriptsBody"></div>
  </div>
</div>

<div class="how">
  <h3>Detection methods</h3>
  <div class="hg">
    <div class="hn">01</div><div>Headless Chromium renders full JS before parsing</div>
    <div class="hn">02</div><div><code>&lt;iframe src&gt;</code> — standard and lazy-loaded (<code>data-src</code>)</div>
    <div class="hn">03</div><div>Google Sites widget elements with <code>data-embed-url</code> / <code>data-url</code></div>
    <div class="hn">04</div><div><code>AF_initDataCallback</code> JSON — percent-decoded embed URLs (any domain)</div>
    <div class="hn">05</div><div>Inline <code>&lt;script&gt;</code> JSON string values and <code>src=</code> assignments</div>
    <div class="hn">06</div><div><code>&lt;object data&gt;</code>, <code>&lt;embed src&gt;</code>, catch-all <code>data-*</code> attrs</div>
  </div>
</div>

</div>
<div class="toast" id="toast">Copied!</div>

<script>
let frames=[], rawScripts=[], renderMode='auto';

function switchTab(t){
  document.querySelectorAll('.tab').forEach((b,i)=>b.classList.toggle('on',['url','html'][i]===t));
  document.querySelectorAll('.panel').forEach(p=>p.classList.remove('on'));
  document.getElementById('pan-'+t).classList.add('on');
}
function setMode(m){
  renderMode=m;
  document.querySelectorAll('.mpill').forEach(p=>p.classList.toggle('on',p.dataset.m===m));
}

async function doFetch(){
  const url=document.getElementById('urlInput').value.trim();
  if(!url){alert('Enter a URL first.');return;}
  loading(true,'Launching headless browser…');
  try{
    const r=await fetch('/extract',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,mode:renderMode})});
    const d=await r.json();
    if(!r.ok||d.error)throw new Error(d.error||'Server error '+r.status);
    frames=d.frames;rawScripts=d.raw_scripts||[];
    render(d);hideStatus();
  }catch(e){showStatus('error','Error: '+e.message);}
  finally{loading(false);}
}

async function doPaste(){
  const html=document.getElementById('htmlInput').value.trim();
  const base=document.getElementById('htmlBase').value.trim();
  if(!html){alert('Paste some HTML first.');return;}
  loading(true,'Parsing HTML…');
  try{
    const r=await fetch('/extract-html',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({html,base_url:base})});
    const d=await r.json();
    if(!r.ok||d.error)throw new Error(d.error||'Parse error '+r.status);
    frames=d.frames;rawScripts=d.raw_scripts||[];
    render(d);hideStatus();
  }catch(e){showStatus('error','Error: '+e.message);}
  finally{loading(false);}
}

const TYPE={
  iframe:        ['b-if','iframe'],
  gsites_widget: ['b-gw','g-sites'],
  json_blob:     ['b-jb','json blob'],
  script_inject: ['b-si','script-inject'],
  object:        ['b-da','object'],
  embed:         ['b-da','embed'],
  data_attr:     ['b-da','data-attr'],
};

function render(d){
  document.getElementById('countNum').textContent=d.frames.length;
  const chip=document.getElementById('rchip');
  if(d.render_method){chip.textContent='⚙ '+d.render_method;chip.style.display='';}
  const list=document.getElementById('frameList');

  if(!d.frames.length){
    list.innerHTML=`<div class="empty"><div class="ico">🔎</div><strong>No embedded sources found in the rendered DOM</strong><p>If this is a Google Site, make sure it's publicly published.<br>Check the raw scripts section below — the embed URL may be<br>visible there even if it wasn't captured as a frame.</p></div>`;
  }else{
    list.innerHTML=d.frames.map(f=>{
      const hasUrl=f.src&&f.src!=='(no src)';
      const[bc,bl]=TYPE[f.type]||['b-da',f.type];
      const attrs=[
        f.width!=='—'?`<div class="atag">w <em>${esc(f.width)}</em></div>`:'',
        f.height!=='—'?`<div class="atag">h <em>${esc(f.height)}</em></div>`:'',
        f.title!=='—'?`<div class="atag">title <em>${esc(f.title.substring(0,36))}</em></div>`:'',
        f.allow!=='—'?`<div class="atag">allow <em>${esc(f.allow.substring(0,50))}${f.allow.length>50?'…':''}</em></div>`:'',
        f.loading!=='—'?`<div class="atag">loading <em>${esc(f.loading)}</em></div>`:'',
      ].join('');
      return`<div class="ec">
        <div class="ec-top">
          <div class="badges">
            <span class="badge b-n">#${f.index}</span>
            <span class="badge ${bc}">${bl}</span>
            ${f.service?`<span class="badge b-svc">⊕ ${esc(f.service)}</span>`:''}
          </div>
          <div class="acts">
            ${hasUrl?`<button class="btn btn-blue btn-sm" onclick="window.open(${JSON.stringify(f.src)},'_blank')">↗ Open</button>`:''}
            <button class="btn btn-ghost btn-sm" onclick="cp(${JSON.stringify(f.src||'')})">Copy URL</button>
          </div>
        </div>
        <div class="ec-url">${hasUrl?`<a href="${esc(f.src)}" target="_blank" rel="noopener">${esc(f.src)}</a>`:'<em style="color:var(--dim)">(no src)</em>'}</div>
        ${attrs?`<div class="ec-attrs">${attrs}</div>`:''}
        <button class="tgl" onclick="tgl(this)">▶ show raw source tag</button>
        <pre class="raw">${esc(f.raw_html)}</pre>
      </div>`;
    }).join('');
  }

  // Raw scripts
  const ss=document.getElementById('scriptsSection');
  const sb=document.getElementById('scriptsBody');
  if(rawScripts.length){
    ss.style.display='';
    document.getElementById('scriptCount').textContent=rawScripts.length;
    sb.innerHTML=rawScripts.map((s,i)=>`
      <div class="sblock">
        <div class="snum">Script block #${i+1} — ${s.length.toLocaleString()} chars
          <button class="btn btn-ghost btn-sm" style="margin-left:8px" onclick="cp(${JSON.stringify(s)})">Copy</button>
        </div>
        <pre class="spre">${esc(s)}</pre>
      </div>`).join('');
  }else{ss.style.display='none';}

  document.getElementById('results').classList.add('on');
}

function toggleScripts(){
  const b=document.getElementById('scriptsBody');
  const c=document.getElementById('schev');
  const open=b.style.display==='block';
  b.style.display=open?'none':'block';
  c.textContent=open?'▶':'▼';
}

function tgl(btn){
  const pre=btn.nextElementSibling;
  const open=pre.style.display==='block';
  pre.style.display=open?'none':'block';
  btn.textContent=(open?'▶':'▼')+' '+(open?'show':'hide')+' raw source tag';
}

function dlAll(){
  if(!frames.length)return;
  const txt=frames.map(f=>`[#${f.index}] type=${f.type}${f.service?' svc='+f.service:''}\nURL: ${f.src}\n`).join('\n');
  const a=Object.assign(document.createElement('a'),{href:URL.createObjectURL(new Blob([txt],{type:'text/plain'})),download:'extracted-embeds.txt'});
  a.click();
}

function cp(t){
  navigator.clipboard.writeText(t).then(()=>{
    const el=document.getElementById('toast');
    el.classList.add('on');
    setTimeout(()=>el.classList.remove('on'),1800);
  });
}

function loading(on,msg){
  ['fetchBtn','parseBtn'].forEach(id=>{const b=document.getElementById(id);if(b)b.disabled=on;});
  if(on){showStatus('loading',msg);document.getElementById('results').classList.remove('on');}
}
function showStatus(t,m){const e=document.getElementById('status');e.className=t;document.getElementById('stxt').textContent=m;}
function hideStatus(){const e=document.getElementById('status');e.className='';e.style.display='none';}
function esc(s){return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}

document.getElementById('urlInput').addEventListener('keydown',e=>{if(e.key==='Enter')doFetch();});
</script>
</body>
</html>"""

if __name__ == '__main__':
    print('\n  Frame Extractor — Google Sites Edition')
    print('  ➜  http://localhost:5000\n')
    print('  pip install flask requests beautifulsoup4 playwright')
    print('  playwright install chromium\n')
    app.run(debug=True, host='0.0.0.0', port=5000)