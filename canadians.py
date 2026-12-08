"""Player list for the Canadian women's tracker (docs/canadians/): every Canadian in D-I, the WNBA and overseas.

  D-I and WNBA  SportsDataverse's ESPN roster files: players whose hometown (birth place) is in Canada.
                Same data family as the box scores build.py already downloads.
  Overseas      data/canadians_overseas.json: Eurobasket's list of Canadian women abroad, with each
                player's Eurobasket link (stats come from those pages, like the SWNT players) and, for
                players who were in D-I or the WNBA, "photo_url": their ESPN headshot from those years.
  SWNT          every players.json player is Canadian, so all of them are included, with their extra
                sources (InStat, FIBA photos, league feeds). Catches players whose ESPN hometown is not
                in Canada (e.g. Avery Howell).
  By hand       data/canadians_extra.json: anyone else, same fields as players.json (optional).
  Never         data/canadians_exclude.json: names left off the list whatever the source (optional).

Writes data/canadians.json (players.json format, plus "level": NCAA / WNBA / Overseas).
Usage: python canadians.py
"""
import datetime as dt
import io
import json
import re
import unicodedata
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).parent
REL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
OUT = ROOT / "data" / "canadians.json"
PROVINCES = {"ON", "PQ", "QC", "BC", "AB", "MB", "SK", "NS", "NB", "NF", "NL", "PE", "PEI", "YT", "NT", "NU"}


def key(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]+", " ", s).strip()


def rosters(tag, season):
    r = requests.get(f"{REL}/{tag}_rosters/rosters_{season}.parquet", timeout=120)
    r.raise_for_status()
    return pd.read_parquet(io.BytesIO(r.content))


def canadian(df):
    country = df.birth_place_country.fillna("")
    return df[country.str.contains("Canada", case=False) |
              (df.birth_place_state.isin(PROVINCES) & ~country.isin(["USA", "Australia"]))]


def hometown(r):
    parts = [x for x in (r.birth_place_city, r.birth_place_state) if isinstance(x, str) and x]
    return ", ".join(parts)


ROSTERS = {}  # (release tag, season) -> roster frame, downloaded once
HEIGHTS = ROOT / "data" / "heights.json"  # {ESPN athlete id: height}, kept so old seasons are read only once


def espn_ids(p):
    """ESPN athlete ids for a player: her own, or the one in her old ESPN headshot (overseas players who played D-I)."""
    ids = [p.get("espn_id"), p.get("photo_espn_id")]
    m = re.search(r"/players/full/(\d+)\.png", p.get("photo_url") or "")
    return [int(i) for i in ids + [m and m.group(1)] if i]


def add_heights(pool, ncaa_season):
    """Height (and, where missing, hometown) from ESPN: this season's and last season's roster files first, then ESPN's
    player profile for anyone not on them (overseas players from their college or WNBA years). Kept in
    data/heights.json so each profile is looked up once. Players with no ESPN record have no height."""
    cache = json.loads(HEIGHTS.read_text()) if HEIGHTS.exists() else {}
    want = {i for p in pool for i in espn_ids(p)}
    homes = {}
    for tag, season in [("espn_womens_college_basketball", ncaa_season), ("espn_womens_college_basketball", ncaa_season - 1),
                        ("espn_wnba", ncaa_season - 1), ("espn_wnba", ncaa_season - 2)]:
        try:
            df = ROSTERS.get((tag, season))
            df = rosters(tag, season) if df is None else df
        except Exception as e:  # noqa: BLE001
            print(f"  heights: {tag} {season} unavailable ({type(e).__name__})")
            continue
        for r in df[df.athlete_id.astype(float).astype(int).isin(want)].itertuples():
            k = str(int(float(r.athlete_id)))
            if isinstance(r.height, str) and r.height.strip():
                cache.setdefault(k, r.height.strip())
            homes.setdefault(k, hometown(r))
    for i in sorted(want - {int(k) for k in cache}):  # not on a recent roster: ESPN's player profile
        for lg in ("womens-college-basketball", "wnba"):
            try:
                a = requests.get(f"https://site.api.espn.com/apis/common/v3/sports/basketball/{lg}/athletes/{i}",
                                 timeout=20).json().get("athlete", {})
            except Exception:  # noqa: BLE001
                continue
            if a.get("displayHeight"):
                cache[str(i)] = a["displayHeight"]
                break
    HEIGHTS.write_text(json.dumps(dict(sorted(cache.items())), indent=0))
    for p in pool:
        for i in espn_ids(p):
            if str(i) in cache and "height" not in p:
                p["height"] = cache[str(i)]
            if not p.get("hometown") and homes.get(str(i)):
                p["hometown"] = homes[str(i)]
    print(f"  heights: {sum('height' in p for p in pool)} of {len(pool)} players")


def main():
    today = dt.date.today()
    ncaa_season = today.year + 1 if today.month >= 7 else today.year  # ESPN labels a college season by its end year
    pool, seen_espn, seen_eb, seen_name = [], set(), set(), set()
    # data/canadians_exclude.json: names never listed (e.g. players who represent another country)
    ex_file = ROOT / "data" / "canadians_exclude.json"
    seen_name |= {key(n) for n in (json.loads(ex_file.read_text()) if ex_file.exists() else [])}

    def add(p):
        eid, eb, k = p.get("espn_id"), (p.get("eurobasket_url") or "").rstrip("/").split("/")[-1], key(p["name"])
        if (eid and eid in seen_espn) or (eb and eb in seen_eb) or k in seen_name:
            return
        pool.append(p)
        seen_name.add(k)
        if eid:
            seen_espn.add(eid)
        if eb:
            seen_eb.add(eb)

    # SWNT pool first: it carries the extra sources and photos
    for p in json.loads((ROOT / "players.json").read_text()):
        add({**p, "level": "SWNT", "swnt": True})
    extra = ROOT / "data" / "canadians_extra.json"
    if extra.exists():
        for p in json.loads(extra.read_text()):
            add(p)
    for league, tag, season in (("NCAA", "espn_womens_college_basketball", ncaa_season),
                                ("WNBA", "espn_wnba", today.year if today.month >= 5 else today.year - 1)):
        try:
            full = rosters(tag, season)
            ROSTERS[(tag, season)] = full
            df = canadian(full)
        except Exception as e:  # keep yesterday's list for this group if the roster file is unavailable
            print(f"  {league} rosters {season}: {type(e).__name__}: {e}")
            continue
        for r in df.itertuples():
            add({"name": r.display_name, "espn_id": int(r.athlete_id), "level": league,
                 "team": r.team_display_name if isinstance(r.team_display_name, str) else "",
                 "pos": r.position_abbreviation or "", "jersey": str(r.jersey or ""), "hometown": hometown(r)})
        print(f"  {league}: {len(df)} Canadians on {season} rosters")
    for o in json.loads((ROOT / "data" / "canadians_overseas.json").read_text()):
        p = {"name": o["name"], "level": "Overseas", "team": o["team"], "note": f"{o['team']} ({o['country']})",
             "pos": o.get("pos", ""), "country": o["country"]}
        if o.get("eurobasket_url"):
            p["eurobasket_url"] = o["eurobasket_url"]
        if o.get("photo_url"):
            p["photo_url"] = o["photo_url"]  # ESPN headshot from her college / WNBA years
        add(p)
    add_heights(pool, ncaa_season)
    OUT.write_text(json.dumps(pool, indent=1, ensure_ascii=False))
    from collections import Counter
    print(f"wrote {OUT}: {len(pool)} players", dict(Counter(p["level"] for p in pool)))


if __name__ == "__main__":
    main()
