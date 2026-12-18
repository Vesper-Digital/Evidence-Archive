#!/usr/bin/env python3
"""Builds the 1200x675 preview picture X and Facebook show for a shared link.

One card per table, case and gallery picture, written to assets/shares/.
The frame is the banner across the top, then the item's own name and its real
preview underneath, drawn by a headless browser from the same markup and
stylesheet the site itself uses, so the picture matches the page.

Cards are only redrawn when the item behind them changes: each one keeps a
small fingerprint beside it in assets/shares/.sigs.
"""

import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

W, H = 1200, 675
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(ROOT, "assets", "shares")
SIGDIR = os.path.join(OUTDIR, ".sigs")
BANNER = os.path.join(ROOT, "assets", "share-banner.png")
FONTS = os.path.join(ROOT, "assets", "fonts")
SITE = "vesper-digital.github.io"

MAX_COLS, MAX_ROWS = 3, 6

_queue = []          # cards waiting to be drawn, so the browser starts once


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "item"


def esc(v):
    return html.escape("" if v is None else str(v), quote=True)


def cell_style(c):
    if not isinstance(c, dict):
        return ""
    s = ""
    if c.get("bg"):
        s += f"background:{c['bg']};"
    if c.get("fg"):
        s += f"color:{c['fg']};"
    if c.get("b"):
        s += "font-weight:700;"
    if c.get("a"):
        s += f"text-align:{c['a']};"
    return f' style="{s}"' if s else ""


def cell_text(c):
    return c.get("t", "") if isinstance(c, dict) else ("" if c is None else c)


def sheet_html(entry):
    """The same table the page draws, trimmed to what fits on a card."""
    head = (entry.get("head") or [])[:MAX_COLS]
    rows = [(r or [])[:MAX_COLS] for r in (entry.get("rows") or [])[:MAX_ROWS]]
    cols = len(head) or 1
    out = ['<table class="sheet">']
    if entry.get("date_range"):
        out.append(f'<tr class="meta"><td colspan="{cols}">'
                   f'{esc(entry["date_range"])}</td></tr>')
    out.append('<tr class="hd">')
    for h in head:
        out.append(f"<td{cell_style(h)}>{esc(cell_text(h))}</td>")
    out.append("</tr>")
    for r in rows:
        out.append("<tr>")
        for c in r:
            out.append(f"<td{cell_style(c)}>{esc(cell_text(c))}</td>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def head_html(entry):
    logo = entry.get("logo")
    img = f'<img src="{esc(file_url(logo))}" alt="">' if logo else ""
    note = (f'<div class="s">{esc(entry["note"])}</div>'
            if entry.get("note") else "")
    return ('<div class="vw-head">' + img +
            f'<div><div class="t">{esc(entry.get("subject", ""))}</div>'
            f"{note}</div></div>")


def file_url(rel):
    if not rel:
        return ""
    p = os.path.join(ROOT, rel.replace("/", os.sep))
    return "file://" + p.replace(os.sep, "/")


CSS = """
@font-face{font-family:'VDHead';src:url('FONTS/Anton-Regular.ttf')}
@font-face{font-family:'VDBody';src:url('FONTS/FiraSans-Bold.ttf')}
@font-face{font-family:'VDSheet';src:url('FONTS/LiberationSans-Regular.ttf');font-weight:400}
@font-face{font-family:'VDSheet';src:url('FONTS/LiberationSans-Bold.ttf');font-weight:700}
*{margin:0;padding:0;box-sizing:border-box}
body{width:1200px;height:675px;background:#000;font-family:'VDBody',sans-serif;overflow:hidden}
.band{height:188px;border-bottom:3px solid #ff1f2d}
.band img{display:block;width:1200px;height:188px}
.body{height:484px;display:flex;align-items:center;gap:34px;padding:0 40px}
.left{width:392px;flex:none;display:flex;flex-direction:column}
.chip{position:relative;display:inline-flex;align-items:center;align-self:flex-start;
  background:#000;border:2px solid #fff;height:46px;padding:0 18px 0 22px;
  clip-path:polygon(15px 0,100% 0,100% calc(100% - 15px),calc(100% - 15px) 100%,0 100%,0 15px)}
.chip:before{content:"";position:absolute;left:0;top:13px;bottom:0;width:7px;background:#ff1f2d}
.chip:after{content:"";position:absolute;inset:0;
  background:repeating-linear-gradient(180deg,rgba(255,255,255,.10) 0 1px,transparent 1px 3px)}
.chip span{font-family:'VDHead';font-size:21px;letter-spacing:.22em;color:#fff;position:relative;z-index:2;
  text-shadow:-2px 0 rgba(255,31,45,.85),2px 0 rgba(25,214,232,.85)}
h1{font-family:'VDHead';color:#fff;font-size:50px;line-height:1.04;margin-top:18px;
  text-transform:uppercase;overflow-wrap:anywhere}
.meta{margin-top:14px;font-size:19px;letter-spacing:.1em;text-transform:uppercase;color:#fff}
.meta i{color:#6e6e6e;font-style:normal}
.meta b{color:#ff1f2d}
.url{margin-top:30px;color:#fff;font-size:21px;letter-spacing:.06em}
.panel{flex:1;align-self:center;border:2px solid #ff1f2d;background:#fff;overflow:hidden;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 22px),calc(100% - 22px) 100%,0 100%)}
.panel img.pic{display:block;width:100%;height:404px;object-fit:cover;object-position:top center}

/* the sheet, exactly as the site styles it */
.sheet{border-collapse:collapse;font-family:'VDSheet',Helvetica,Arial,sans-serif;background:#fff;color:#111;
  width:100%;table-layout:fixed}
.sheet .hd td{background:#193b65;color:#fff;font-weight:700;font-size:17px;
  padding:11px 14px;white-space:nowrap}
.sheet .meta td{background:#e6eff8;color:#000;font-size:15px;padding:9px 14px;font-weight:700}
.sheet td{border:1px solid #d7e2ee;font-size:17px;padding:11px 14px;vertical-align:middle;
  color:#173b68;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sheet tr:not([class]):nth-child(even) td{background:#f6f9fc}
.vw-head{display:flex;align-items:center;gap:20px;background:#193b65;padding:16px 20px;
  box-sizing:border-box;width:100%}
.vw-head img{width:110px;height:auto;flex:none}
.vw-head>div{min-width:0}
.vw-head .t{color:#fff;font-size:28px;font-weight:700;letter-spacing:.03em;
  font-family:'VDSheet',Helvetica,Arial,sans-serif}
.vw-head .s{color:#bad6f2;font-size:13px;letter-spacing:.04em;margin-top:4px;
  font-family:'VDSheet',Helvetica,Arial,sans-serif;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
"""


def page_html(label, title, count, kind, inner):
    meta = f"{esc(count).upper()}"
    if kind:
        meta += f" <i>·</i> <b>{esc(kind).upper()}</b>"
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{CSS.replace('FONTS', 'file://' + FONTS.replace(os.sep, '/'))}
</style></head><body>
<div class="band"><img src="{esc(file_url('assets/share-banner.png'))}"></div>
<div class="body">
  <div class="left">
    <div class="chip"><span>{esc(label).upper()}</span></div>
    <h1>{esc(title)}</h1>
    <div class="meta">{meta}</div>
    <div class="url">{SITE}</div>
  </div>
  <div class="panel">{inner}</div>
</div></body></html>"""


def banner_sig():
    """Change the banner and every card should be redrawn with it."""
    try:
        with open(BANNER, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:8]
    except Exception:                                    # noqa: BLE001
        return "nobanner"


def fingerprint(*parts):
    parts = (hashlib.sha256(CSS.encode()).hexdigest()[:8], banner_sig()) + parts
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def card(out_name, label, title, count, kind, picture=None, table=None):
    """Queue one card. Nothing is drawn until flush() runs."""
    if table:
        sig = fingerprint(label, title, count, kind,
                          json.dumps(table.get("head"), sort_keys=True),
                          json.dumps(table.get("rows")[:MAX_ROWS]
                                     if table.get("rows") else None, sort_keys=True),
                          table.get("subject"), table.get("note"),
                          table.get("date_range"), table.get("logo"))
        inner = head_html(table) + sheet_html(table)
    else:
        stamp = ""
        if picture and os.path.isfile(picture):
            # by content, not timestamp: a fresh checkout resets every mtime,
            # which would redraw every card on every build
            h = hashlib.sha256()
            with open(picture, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            stamp = h.hexdigest()[:16]
        sig = fingerprint(label, title, count, kind, picture, stamp)
        inner = (f'<img class="pic" src="{esc("file://" + picture.replace(os.sep, "/"))}">'
                 if picture else "")

    rel = "assets/shares/" + out_name
    _queue.append({"name": out_name, "sig": sig,
                   "html": page_html(label, title, count, kind, inner)})
    return rel


RUNNER = r"""
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const jobs = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const b = await chromium.launch({ args: ['--allow-file-access-from-files'] });
  const p = await b.newPage({ viewport: { width: 1200, height: 675 },
                              deviceScaleFactor: 1 });
  for (const j of jobs) {
    await p.goto('file://' + j.page, { waitUntil: 'networkidle' });
    await p.screenshot({ path: j.out });
  }
  await b.close();
})().catch(e => { console.error(String(e)); process.exit(1); });
"""


# the browser lives outside the repo, so it never lands in a commit
BROWSER_HOME = os.path.join(os.path.expanduser("~"), ".vd-cards")


def node_env():
    """Point node at wherever playwright was installed."""
    env = dict(os.environ)
    paths = [os.path.join(d, "node_modules")
             for d in (BROWSER_HOME, ROOT)
             if os.path.isdir(os.path.join(d, "node_modules"))]
    if paths:
        env["NODE_PATH"] = os.pathsep.join(paths + [env.get("NODE_PATH", "")])
    return env


def have_browser():
    if not shutil.which("node"):
        return False
    try:
        subprocess.run(["node", "-e", "require('playwright')"], cwd=ROOT,
                       env=node_env(), check=True, capture_output=True, timeout=60)
        return True
    except Exception:                                    # noqa: BLE001
        return False


def ensure_browser():
    """Fetch the browser, but only the first time a card actually needs drawing."""
    if have_browser():
        return True
    if not shutil.which("npm"):
        return False
    os.makedirs(BROWSER_HOME, exist_ok=True)
    print("  fetching the card browser (first time only)")
    subprocess.run(["npm", "install", "--no-save", "--silent", "playwright@1.49.1"],
                   cwd=BROWSER_HOME, capture_output=True, text=True)
    cli = os.path.join(BROWSER_HOME, "node_modules", ".bin", "playwright")
    if os.path.isfile(cli):
        subprocess.run([cli, "install", "chromium"], cwd=BROWSER_HOME,
                       capture_output=True, text=True)
    return have_browser()


def run_render(runner, spec):
    r = subprocess.run(["node", runner, spec], cwd=ROOT, env=node_env(),
                       capture_output=True, text=True)
    if r.returncode != 0 and "Executable doesn" in (r.stderr or ""):
        cli = os.path.join(BROWSER_HOME, "node_modules", ".bin", "playwright")
        if os.path.isfile(cli):                          # missing system libraries
            subprocess.run([cli, "install", "--with-deps", "chromium"],
                           cwd=BROWSER_HOME, capture_output=True, text=True)
            r = subprocess.run(["node", runner, spec], cwd=ROOT, env=node_env(),
                               capture_output=True, text=True)
    return r


def flush():
    """Draw every queued card whose fingerprint changed. Returns how many."""
    if not _queue:
        return 0
    os.makedirs(OUTDIR, exist_ok=True)
    os.makedirs(SIGDIR, exist_ok=True)

    todo = []
    for job in _queue:
        out = os.path.join(OUTDIR, job["name"])
        sigf = os.path.join(SIGDIR, job["name"] + ".sig")
        old = ""
        if os.path.isfile(sigf):
            with open(sigf, encoding="utf-8") as f:
                old = f.read().strip()
        if old == job["sig"] and os.path.isfile(out):
            continue
        todo.append((job, out, sigf))

    _queue.clear()
    if not todo:
        print("preview cards: all current")
        return 0
    if not ensure_browser():
        print(f"preview cards: skipped {len(todo)}, no browser on this machine")
        return 0

    tmp = tempfile.mkdtemp(prefix="vdcards-")
    try:
        jobs = []
        for i, (job, out, _s) in enumerate(todo):
            page = os.path.join(tmp, f"card{i}.html")
            with open(page, "w", encoding="utf-8") as f:
                f.write(job["html"])
            jobs.append({"page": page.replace(os.sep, "/"),
                         "out": out.replace(os.sep, "/")})
        spec = os.path.join(tmp, "jobs.json")
        with open(spec, "w", encoding="utf-8") as f:
            json.dump(jobs, f)
        runner = os.path.join(tmp, "render.js")
        with open(runner, "w", encoding="utf-8") as f:
            f.write(RUNNER)

        r = run_render(runner, spec)
        if r.returncode != 0:
            print("preview cards failed:", (r.stderr or "").strip()[:300])
            return 0
        for job, out, sigf in todo:
            if os.path.isfile(out):
                with open(sigf, "w", encoding="utf-8") as f:
                    f.write(job["sig"])
        print(f"preview cards: {len(todo)} drawn")
        return len(todo)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
