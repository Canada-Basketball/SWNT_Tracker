"""Save club/school logos for teams whose stats feed has none, from each club's Wikipedia article.

data/club_logos.json maps a team name as it appears on the page to a Wikipedia search and the language
wikis to try. For each team without a file in data/logos/, this finds the article and saves its lead image
(the club crest on club pages) as data/logos/<team-slug>.png, which build.py already uses as the team's
logo. Only images whose file name looks like a logo are kept. Delete a file to re-fetch it.
Usage: python logos.py
"""
import io
import json
import re
import time
from pathlib import Path

import requests
from PIL import Image

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "logos"
UA = {"User-Agent": "SWNT-Tracker logo fetch (github.com/Canada-Basketball/SWNT_Tracker)"}
LOGOISH = re.compile(r"logo|crest|emblem|badge|escudo|wappen|emblema|grb|stemma|blason|ecusson|herb|\.svg", re.I)


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def words(s):
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 3}


def lead_image(query, lang, keys):
    api = f"https://{lang}.wikipedia.org/w/api.php"
    for wait in (0, 30, 90):  # Wikipedia answers 429 when asked too fast: back off and retry
        time.sleep(wait or 3)
        r = requests.get(api, headers=UA, timeout=30, params={
        "action": "query", "format": "json", "generator": "search", "gsrsearch": query, "gsrlimit": 3,
        "prop": "pageimages", "piprop": "thumbnail|name", "pithumbsize": 300, "pilicense": "any"})
        if r.status_code != 429:
            break
    r.raise_for_status()
    pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    for p in pages:
        name, thumb = p.get("pageimage", ""), (p.get("thumbnail") or {}).get("source")
        # a crest, on an article about this club (not the league's or the town's page)
        if thumb and LOGOISH.search(name) and not re.search(r"flag|coat_of_arms", name, re.I) \
                and words(p["title"]) & keys:
            return p["title"], name, thumb
    return None


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    got, miss = 0, []
    for team, (query, *langs) in json.loads((ROOT / "data" / "club_logos.json").read_text()).items():
        if team.startswith("_") or any(OUT.glob(slug(team) + ".*")):
            continue
        hit = None
        for lang in langs:
            try:
                hit = lead_image(query, lang, words(query + " " + team) - {"basketball", "women", "club", "damen"})
            except Exception as e:
                print(f"  {team}: {lang} wiki -> {type(e).__name__}: {e}")
            if hit:
                break
        if not hit:
            miss.append(team)
            continue
        title, name, url = hit
        try:
            im = Image.open(io.BytesIO(requests.get(url, headers=UA, timeout=30).content)).convert("RGBA")
        except Exception as e:
            print(f"  {team}: could not read {url}: {e}")
            miss.append(team)
            continue
        im.save(OUT / (slug(team) + ".png"))
        got += 1
        print(f"  {team}: saved {slug(team)}.png from {lang}:{title} ({name})")
    print(f"saved {got} logos; none found for {len(miss)}: {', '.join(miss)}")


if __name__ == "__main__":
    main()
