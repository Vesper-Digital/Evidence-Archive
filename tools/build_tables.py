#!/usr/bin/env python3
"""Reads the DSX spreadsheets in /Tables and writes tables.json for the site.

Drop an .xlsx or .csv into a top-level `Tables` folder. This pulls the heading
block out of the sheet, keeps the first rows for the on-page preview, and
records the file so the page can offer it for download.

Nothing here is invented: every value comes from the sheet itself.
"""

import csv
import datetime
import json
import os
import sys
import re
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = os.path.join(ROOT, "Tables")
GALLERY = os.path.join(ROOT, "Gallery")
OUT = os.path.join(ROOT, "assets", "tables.json")
GOUT = os.path.join(ROOT, "assets", "gallery.json")
LOGOS = os.path.join(ROOT, "assets", "tablelogos")
SHOTS = os.path.join(ROOT, "assets", "tableshots")

PREVIEW_ROWS = 14      # rows of data kept for the small preview
PREVIEW_COLS = 6


def added_on(path):
    """When this file first appeared in the repo, so the page can sort by newest.

    The checkout gives every file the same timestamp, so the real date comes
    from the commit that added it. A file with no commit yet counts as today.
    """
    rel = os.path.relpath(path, ROOT)
    for args in (["--diff-filter=A", "--format=%cI", "-1", "--", rel],
                 ["--format=%cI", "-1", "--", rel]):
        try:
            r = subprocess.run(["git", "log"] + args, cwd=ROOT,
                               capture_output=True, text=True, timeout=20)
            line = r.stdout.strip().splitlines()
            if line and line[0].strip():
                return line[0].strip()
        except Exception:                                 # noqa: BLE001
            pass
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def ensure_gallery():
    """Make the Gallery folder the first time, so there is somewhere to drop images."""
    if os.path.isdir(GALLERY):
        return
    os.makedirs(GALLERY, exist_ok=True)
    with open(os.path.join(GALLERY, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Gallery\n\nDrop images in this folder. They show up on the "
                "Gallery tab of the site, named after the file.\n")
    print("Made the Gallery folder.")


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:,.0f} {unit}"
        n /= 1024.0


def clean(v):
    if v is None:
        return ""
    s = str(v).strip()
    s = s.replace("▶", "").replace("  ", " ")
    return re.sub(r"\s+", " ", s).strip()


def year_from(text):
    m = re.search(r"(19|20)\d{2}", text or "")
    return m.group(0) if m else ""


def save_logo(path, stem):
    """Pull the sheet's own logo out of the workbook so the page can show it.

    An .xlsx is a zip; its pictures live in xl/media. Reading them there works
    the same on every openpyxl version.
    """
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            media = [n for n in z.namelist()
                     if n.startswith("xl/media/")
                     and n.lower().endswith((".png", ".jpg", ".jpeg", ".gif"))]
            if not media:
                print("    no logo found in the workbook")
                return ""
            media.sort()
            pick = media[0]
            data = z.read(pick)
    except Exception as e:                            # noqa: BLE001
        print(f"    could not read the logo: {e}")
        return ""

    ext = os.path.splitext(pick)[1].lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    os.makedirs(LOGOS, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-") + "." + ext
    out = os.path.join(LOGOS, name)
    old = b""
    if os.path.exists(out):
        with open(out, "rb") as f:
            old = f.read()
    if old != data:
        with open(out, "wb") as f:
            f.write(data)
    return "assets/tablelogos/" + name


def hex_colour(c):
    """An ARGB colour from the sheet as plain #rrggbb, or nothing if it isn't one."""
    try:
        v = c.rgb if c is not None else None
    except Exception:                                     # noqa: BLE001
        return ""
    if not isinstance(v, str) or len(v) != 8:
        return ""
    v = v[2:].upper()
    return "" if v == "000000" and c.type == "theme" else "#" + v


def show_number(v, nf):
    """Write a number the way the sheet writes it: $53,541,000,000 and so on."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    part = (nf or "").split(";")[0].strip()
    if not part or part.lower() == "general":
        return None
    plain = part.replace('"', "").replace("\\", "")
    dec = 0
    if "." in plain:
        after = plain.split(".", 1)[1]
        dec = len(re.match(r"[0#]*", after).group(0))
    pct = "%" in plain
    n = v * 100 if pct else v
    body = "{:,.{d}f}".format(n, d=dec) if "," in plain else "{:.{d}f}".format(n, d=dec)
    money = "$" if "$" in plain else ("€" if "€" in plain else ("£" if "£" in plain else ""))
    return money + body + ("%" if pct else "")


def styled(cell):
    """One preview cell: its text plus the colours the sheet gave it."""
    text = show_number(cell.value, cell.number_format)
    if text is None:
        text = clean(cell.value)
    out = {"t": text}
    fill = cell.fill
    if fill is not None and fill.patternType == "solid":
        bg = hex_colour(fill.start_color)
        if bg:
            out["bg"] = bg
    font = cell.font
    if font is not None:
        if font.bold:
            out["b"] = 1
        fg = hex_colour(font.color)
        if fg:
            out["fg"] = fg
    al = cell.alignment
    if al is not None and al.horizontal in ("center", "right"):
        out["a"] = al.horizontal
    return out


def read_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[wb.sheetnames[0]]

    def cell(r, c=2):
        return clean(ws.cell(r, c).value)

    def row_text(r):
        """The heading sits in column A on some exports and column B on others."""
        for c in range(1, 4):
            v = clean(ws.cell(r, c).value)
            if v:
                return v
        return ""

    def labelled(label):
        """A label like DATE RANGE, whether its value is in the same cell or the next."""
        for r in range(4, 10):
            t = row_text(r)
            if t.upper().startswith(label):
                rest = t[len(label):].strip(" :")
                if rest:
                    return rest
                for c in range(2, 5):
                    v = clean(ws.cell(r, c).value)
                    if v:
                        return v
        return ""

    subject = row_text(2)
    strap = row_text(3)
    kind = strap.split("•")[0].strip() if strap else ""
    date_range = labelled("DATE RANGE")

    # the data grid starts at the first row that has 3+ filled cells after row 8
    start = None
    for r in range(9, min(ws.max_row, 30) + 1):
        filled = sum(1 for c in range(1, ws.max_column + 1)
                     if ws.cell(r, c).value not in (None, ""))
        if filled >= 3:
            start = r
            break
    if start is None:
        return None

    ncols = min(ws.max_column, PREVIEW_COLS)
    head = [styled(ws.cell(start, c)) for c in range(1, ncols + 1)]
    rows = []
    for r in range(start + 1, min(ws.max_row, start + PREVIEW_ROWS) + 1):
        row = [styled(ws.cell(r, c)) for c in range(1, ncols + 1)]
        if any(c["t"] for c in row):
            rows.append(row)

    logo = save_logo(path, os.path.splitext(os.path.basename(path))[0])

    return {
        "logo": logo,
        "shot": "",
        "pdf": False,
        "unit": "rows",
        "subject": subject,
        "kind": kind,
        "date_range": date_range,
        "year": year_from(date_range) or year_from(strap),
        "note": strap,
        "head": head,
        "rows": rows,
        "total_rows": max(ws.max_row - start, 0),
    }


def read_pdf(path):
    """A PDF table: first page becomes the preview, its text gives the title."""
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf
        except ImportError:
            print("    pymupdf is not installed, skipping")
            return None

    doc = pymupdf.open(path)
    try:
        page = doc[0]
        lines = [l.strip() for l in page.get_text().splitlines() if l.strip()]

        # the DSX layout: record line, section line, subject, then a strap
        subject = lines[2] if len(lines) > 2 else os.path.splitext(os.path.basename(path))[0]
        kind = lines[1] if len(lines) > 1 else ""
        strap = lines[3] if len(lines) > 3 else ""
        kind = re.sub(r"\s*\|\s*", " | ", kind).title()

        stem = os.path.splitext(os.path.basename(path))[0]
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-") + ".jpg"
        os.makedirs(SHOTS, exist_ok=True)
        out = os.path.join(SHOTS, name)
        pix = page.get_pixmap(dpi=110)
        data = pix.tobytes("jpeg", jpg_quality=82)
        old = b""
        if os.path.exists(out):
            with open(out, "rb") as f:
                old = f.read()
        if old != data:
            with open(out, "wb") as f:
                f.write(data)

        return {
            "logo": "",
            "shot": "assets/tableshots/" + name,
            "pdf": True,
            "subject": subject,
            "kind": kind,
            "date_range": strap,
            "year": year_from(strap) or year_from(stem),
            "note": strap,
            "head": [],
            "rows": [],
            "total_rows": doc.page_count,
            "unit": "pages",
        }
    finally:
        doc.close()


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = list(csv.reader(f))
    if not reader:
        return None
    head = [clean(c) for c in reader[0][:PREVIEW_COLS]]
    rows = [[clean(c) for c in r[:PREVIEW_COLS]]
            for r in reader[1:PREVIEW_ROWS + 1] if any(r)]
    name = os.path.splitext(os.path.basename(path))[0]
    return {
        "logo": "",
        "shot": "",
        "pdf": False,
        "unit": "rows",
        "subject": name,
        "kind": "",
        "date_range": "",
        "year": year_from(name),
        "note": "",
        "head": head,
        "rows": rows,
        "total_rows": max(len(reader) - 1, 0),
    }


def read_zip(path):
    """A zip is listed, never previewed: a card with an icon and a download."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            n = len([i for i in z.infolist() if not i.is_dir()])
    except Exception:                                # noqa: BLE001
        n = 0
    name = os.path.splitext(os.path.basename(path))[0]
    return {
        "logo": "",
        "shot": "",
        "pdf": False,
        "zip": True,
        "unit": "files" if n != 1 else "file",
        "subject": name,
        "kind": "",
        "date_range": "",
        "year": "",
        "note": "",
        "head": [],
        "rows": [],
        "total_rows": n,
    }


def collect():
    if not os.path.isdir(TABLES):
        return []
    out = []
    for n in sorted(os.listdir(TABLES), key=str.lower):
        if n.startswith(".") or n.lower() in ("readme.md", "index.html"):
            continue
        path = os.path.join(TABLES, n)
        if not os.path.isfile(path):
            continue
        low = n.lower()
        try:
            if low.endswith((".xlsx", ".xlsm")):
                t = read_xlsx(path)
            elif low.endswith(".pdf"):
                t = read_pdf(path)
            elif low.endswith((".csv", ".tsv")):
                t = read_csv(path)
            elif low.endswith(".zip"):
                t = read_zip(path)
            else:
                continue
        except Exception as e:                       # noqa: BLE001
            print(f"  skipped {n}: {e}")
            continue
        if not t:
            print(f"  skipped {n}: no data grid found")
            continue
        t["file"] = n
        # the card is titled after the file itself, underscores read as spaces
        t["title"] = os.path.splitext(n)[0].replace("_", " ").strip()
        t["size"] = human_size(os.path.getsize(path))
        t["added"] = added_on(path)
        out.append(t)
        print(f"  read {n}")
    return out


IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")


def collect_gallery():
    if not os.path.isdir(GALLERY):
        return []
    out = []
    for n in sorted(os.listdir(GALLERY), key=str.lower):
        if n.startswith(".") or not n.lower().endswith(IMAGE_EXT):
            continue
        path = os.path.join(GALLERY, n)
        if os.path.isfile(path):
            out.append({
                "file": n,
                "name": os.path.splitext(n)[0],
                "size": human_size(os.path.getsize(path)),
                "added": added_on(path),
            })
    return out


def write_json(path, payload, label):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = json.dumps(payload, indent=1, ensure_ascii=False)
    old = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = f.read()
    if new != old:
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
        print(f"{label} updated.")
    else:
        print(f"{label} unchanged.")


def make_cards(tables, gallery):
    """A preview image per table and per picture, for links shared off-site."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import share_cards
    except Exception as e:                               # noqa: BLE001
        print(f"  no preview cards: {e}")
        return

    for t in tables:
        name = share_cards.slugify(t.get("title")) + ".png"
        count = f"{t.get('total_rows', 0)} {t.get('unit', 'rows')}"
        try:
            if t.get("zip"):
                continue                                 # a zip has nothing to show
            if t.get("pdf") and t.get("shot"):
                t["card"] = share_cards.card(
                    name, "Tables Archive", t.get("title", ""), count,
                    "source records",
                    picture=os.path.join(ROOT, t["shot"].replace("/", os.sep)))
            else:
                t["card"] = share_cards.card(
                    name, "Tables Archive", t.get("title", ""), count,
                    "source records", table=t)
        except Exception as e:                           # noqa: BLE001
            print(f"  card failed for {t.get('title')}: {e}")

    for g in gallery:
        name = "img-" + share_cards.slugify(g.get("name") or g.get("file")) + ".png"
        try:
            g["card"] = share_cards.card(
                name, "Image Archive", g.get("name") or g.get("file", ""),
                g.get("size", ""), "evidence image",
                picture=os.path.join(ROOT, "Gallery", g.get("file", "")))
        except Exception as e:                           # noqa: BLE001
            print(f"  card failed for {g.get('file')}: {e}")
    share_cards.flush()


def main():
    ensure_gallery()
    tables = collect()
    gallery = collect_gallery()
    make_cards(tables, gallery)
    write_json(OUT, {"tables": tables}, f"tables.json ({len(tables)})")
    write_json(GOUT, {"images": gallery}, f"gallery.json ({len(gallery)})")


if __name__ == "__main__":
    main()
