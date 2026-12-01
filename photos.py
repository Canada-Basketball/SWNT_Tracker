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
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "photos"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"}
SKIP = re.compile(r"logo|placeholder|default|silhouette|favicon|sprite|icon|ixnotudf6nlodgl1l3c5", re.I)  # last: FIBA stock image
FIBA = ("https://assets.fiba.basketball/image/upload/w_2800/c_pad,ar_12:10/c_pad,ar_10:12/"
        "ar_10:12,c_crop,g_face,z_0.25/e_trim/c_lpad,ar_1:1/w_2800/q_auto/f_png/"
        ".headshot--person_{person}--competition_{competition}")
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def srcs(im):
    """An <img>'s image urls, lazy-loaded and srcset ones included (largest srcset entry first)."""
    out = [im.get(a) for a in ("data-lazy-src", "data-src", "src") if im.get(a)]
    for a in ("data-lazy-srcset", "data-srcset", "srcset"):
        if im.get(a):
            out.insert(0, im[a].split(",")[-1].strip().split(" ")[0])
    return out


def candidates(url, html, name):
    soup = BeautifulSoup(html, "lxml")
    last = name.split()[-1].split("-")[0].lower()
    out = []
    # FIBA profiles: the page names the player's Canada headshot by person and competition id
    m = re.search(r"headshot--person_(\d+)--competition_(\d+)", html)
    if "fiba.basketball" in url and m:
        out.append(FIBA.format(person=m.group(1), competition=m.group(2)))
    # roster headshots: Sidearm (most university sites) and PrestoSports bios
    for sel in (".sidearm-roster-player-image img", ".s-person-details__bio-image img", "img.player-headshot",
                ".player-headshot img", ".bio-img img", ".headshot img", "img.headshot"):
        for im in soup.select(sel):
            out += srcs(im)
    for im in soup.find_all("img"):  # any image named for her
        if last in ((im.get("alt") or "") + " " + " ".join(srcs(im))).lower():
            out += srcs(im)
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
            for attempt in range(3):  # some team sites (PrestoSports) refuse a request now and then
                r = requests.get(page, headers=UA, timeout=30)
                if r.status_code not in (403, 405, 429):
                    break
                time.sleep(20)
            r.raise_for_status()
            ctype = r.headers.get("Content-Type", "").split(";")[0]
            if ctype in EXT and len(r.content) > 6000:  # a direct link to the photo
                return r.content, EXT[ctype], page
        except Exception as e:
            print(f"  {name}: {page} -> {type(e).__name__}: {e}")
            continue
        cands = candidates(page, r.text, name)
        for img in cands:
            try:
                i = requests.get(img, headers={**UA, "Referer": page}, timeout=30)
                ctype = i.headers.get("Content-Type", "").split(";")[0]
                if i.ok and ctype in EXT and len(i.content) > 6000:
                    return i.content, EXT[ctype], img
            except Exception:
                pass
        print(f"  {name}: no usable image on {page} (tried {len(cands)}: {cands[:6]})")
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
