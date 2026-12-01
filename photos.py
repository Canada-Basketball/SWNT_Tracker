"""Save headshots for overseas Canadians from the bio pages found by web search (not Eurobasket).

data/canadians_overseas.json lists, per player without an ESPN headshot, "photo_pages": her university
roster page, FIBA profile, club or news page. For each one, this reads the page's player image (roster
headshot, else the page's share image, og:image) and saves it as data/photos/<slug>.<ext>, which
build.py uses before any other photo. Players who already have a file there are skipped, so a photo
can be replaced by deleting the file (or by dropping a better one in by hand).
Usage: python photos.py [--force]
"""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "photos"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"}
SKIP = re.compile(r"logo|placeholder|default|silhouette|favicon|sprite|icon", re.I)
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def candidates(url, html, name):
    soup = BeautifulSoup(html, "lxml")
    last = name.split()[-1].split("-")[0].lower()
    out = []
    # roster headshots: Sidearm (most university sites) and PrestoSports bios
    for sel in (".sidearm-roster-player-image img", ".s-person-details__bio-image img", "img.player-headshot",
                ".player-headshot img", ".bio-img img", ".headshot img", "img.headshot"):
        for im in soup.select(sel):
            out.append(im.get("data-src") or im.get("src"))
    for im in soup.find_all("img"):  # any image named for her
        if last in (im.get("alt") or "").lower():
            out.append(im.get("data-src") or im.get("src"))
    for prop in ("og:image", "twitter:image"):
        m = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if m and m.get("content"):
            out.append(m["content"])
    seen = []
    for c in out:
        if c and not c.startswith("data:") and not SKIP.search(c):
            c = urljoin(url, c)
            if c not in seen:
                seen.append(c)
    return seen


def fetch(name, pages):
    for page in pages:
        try:
            r = requests.get(page, headers=UA, timeout=30)
            r.raise_for_status()
        except Exception as e:
            print(f"  {name}: {page} -> {type(e).__name__}: {e}")
            continue
        for img in candidates(page, r.text, name):
            try:
                i = requests.get(img, headers={**UA, "Referer": page}, timeout=30)
                ctype = i.headers.get("Content-Type", "").split(";")[0]
                if i.ok and ctype in EXT and len(i.content) > 6000:
                    return i.content, EXT[ctype], img
            except Exception:
                pass
        print(f"  {name}: no usable image on {page}")
    return None


def main():
    force = "--force" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    got, miss = 0, []
    for o in json.loads((ROOT / "data" / "canadians_overseas.json").read_text()):
        if not o.get("photo_pages"):
            continue
        s = slug(o["name"])
        if not force and any(OUT.glob(s + ".*")):
            continue
        res = fetch(o["name"], o["photo_pages"])
        if not res:
            miss.append(o["name"])
            continue
        data, ext, src = res
        for old in OUT.glob(s + ".*"):
            old.unlink()
        (OUT / (s + ext)).write_bytes(data)
        got += 1
        print(f"  {o['name']}: saved {s}{ext} ({len(data)//1024} KB) from {src}")
    print(f"saved {got} photos; none found for {len(miss)}: {', '.join(miss)}")


if __name__ == "__main__":
    main()
