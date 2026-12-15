"""Build the Canada WNT player tracker page.

Pulls ESPN box scores + shot locations for NCAA women's basketball and the WNBA
from SportsDataverse (wehoop) releases, keeps the players in players.json, and
writes a single self-contained HTML page (headshots/logos embedded as data URIs).

    .venv/bin/python build.py            # download fresh data, then build
    .venv/bin/python build.py --offline  # reuse data/raw
"""
import base64, io, json, re, sys, datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from PIL import Image

import instat
import eurobasket
import espn_backfill
import overseas
import scout

ROOT = Path(__file__).parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "site" / "index.html"
REL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"

# (league, espn season, release tag prefix)
SOURCES = [
    ("NCAA", 2026, "espn_womens_college_basketball"),
    ("NCAA", 2027, "espn_womens_college_basketball"),
    ("WNBA", 2026, "espn_wnba"),
]
FIBA_HEADSHOT = ("https://assets.fiba.basketball/image/upload/w_2800/c_pad,ar_12:10/c_pad,ar_10:12/"
                 "ar_10:12,c_crop,g_face,z_0.25/e_trim/c_lpad,ar_1:1/w_2800/w_2200,h_2000,c_crop,x_300/"
                 "w_600,h_437,c_fill,g_north/q_auto/f_png/.headshot--person_{person}--competition_{competition}")
HOOP_Y = 1.0  # ESPN raw coords: x 0-50 across, y feet from rim line (calibrated so 3PA sit at >=22 ft)


def season_label(league, season):
    return f"{season - 1}-{str(season)[2:]}" if league == "NCAA" else str(season)


def fetch(offline, sources=None):
    RAW.mkdir(parents=True, exist_ok=True)
    for league, season, tag in sources or SOURCES:
        pre = league.lower()
        for kind, name in [("player_boxscores", "player_box"), ("shots", "shots")]:
            dest = RAW / f"{pre}_{name}_{season}.parquet"
            if offline and dest.exists():
                continue
            r = requests.get(f"{REL}/{tag}_{kind}/{name}_{season}.parquet", timeout=120)
            r.raise_for_status()
            dest.write_bytes(r.content)
    # games SportsDataverse hasn't added yet (some mornings it's late): take them straight from ESPN
    ncaa = max(season for league, season, _ in SOURCES if league == "NCAA")
    espn_backfill.backfill(RAW / f"ncaa_player_box_{ncaa}.parquet", RAW / f"ncaa_shots_{ncaa}.parquet", ncaa)


def load(sources=None):
    box, shots = [], []
    for league, season, _ in sources or SOURCES:
        pre = league.lower()
        b = pd.read_parquet(RAW / f"{pre}_player_box_{season}.parquet")
        b["league"], b["skey"] = league, f"{league}-{season}"
        box.append(b)
        s = pd.read_parquet(RAW / f"{pre}_shots_{season}.parquet")
        s["skey"] = f"{league}-{season}"
        shots.append(s)
    box = pd.concat(box, ignore_index=True)
    global DNP  # games a player sat out (on the roster, no minutes): shown as "DNP", never counted in stats
    DNP = box[box.did_not_play.fillna(False).astype(bool)]
    box = box[~box.did_not_play.fillna(False).astype(bool) & box.minutes.fillna(0).gt(0)]
    shots = pd.concat(shots, ignore_index=True)
    shots = shots[~shots.type_text.str.contains("Free", na=False)
                  & shots.coordinate_x_raw.between(0, 50)
                  & shots.coordinate_y_raw.between(-6, 40)]
    return box, shots


_img_cache = {}
PHOTO_W, LOGO_W = 800, 160  # px; cards show headshots ~300px wide, so this stays sharp on retina/phone screens


def data_uri(url, width):
    """Download an image, shrink it, return a webp data URI (None if unavailable)."""
    if not url or not isinstance(url, str):
        return None
    if (url, width) in _img_cache:
        return _img_cache[(url, width)]
    out = None
    try:
        r = requests.get(url, timeout=30)
        if r.ok and r.content:
            im = Image.open(io.BytesIO(r.content)).convert("RGBA")
            im.thumbnail((width, width * 2))
            buf = io.BytesIO()
            im.save(buf, "WEBP", quality=88)
            out = "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception as e:  # noqa: BLE001 - a missing photo just falls back to initials
        print("  image failed:", url, e)
    _img_cache[(url, width)] = out
    return out


def local_uri(path, width):
    im = Image.open(path).convert("RGBA")
    im.thumbnail((width, width * 2))
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=88)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def r1(x):
    return None if pd.isna(x) else round(float(x), 1)


def season_summary(g):
    n = len(g)
    s = g[["minutes", "points", "rebounds", "offensive_rebounds", "assists", "steals", "blocks",
           "turnovers", "fouls", "field_goals_made", "field_goals_attempted",
           "three_point_field_goals_made", "three_point_field_goals_attempted",
           "free_throws_made", "free_throws_attempted"]].sum()
    pct = lambda m, a: None if a == 0 else round(100 * m / a, 1)
    tsa = s.field_goals_attempted + 0.44 * s.free_throws_attempted
    return {
        "gp": n, "gs": int(g.starter.fillna(False).sum()),
        "mpg": r1(s.minutes / n), "ppg": r1(s.points / n), "rpg": r1(s.rebounds / n),
        "apg": r1(s.assists / n), "spg": r1(s.steals / n), "bpg": r1(s.blocks / n),
        "tpg": r1(s.turnovers / n),
        "fg": pct(s.field_goals_made, s.field_goals_attempted),
        "tp": pct(s.three_point_field_goals_made, s.three_point_field_goals_attempted),
        "tpa": r1(s.three_point_field_goals_attempted / n),
        "ft": pct(s.free_throws_made, s.free_throws_attempted),
        "ts": None if tsa == 0 else round(100 * s.points / (2 * tsa), 1),
    }


CONF_FILE = ROOT / "data" / "ncaa_conferences.json"  # {ESPN team id: conference}, refreshed each build
CONF_SHORT = {"Atlantic Coast Conference": "ACC", "Southeastern Conference": "SEC", "Big Ten Conference": "Big Ten",
              "Big 12 Conference": "Big 12", "Big East Conference": "Big East", "Pac-12 Conference": "Pac-12",
              "Atlantic 10 Conference": "Atlantic 10", "Mountain West Conference": "Mountain West",
              "Mid-American Conference": "MAC", "Missouri Valley Conference": "Missouri Valley",
              "Mid-Eastern Athletic Conference": "MEAC", "Coastal Athletic Association": "CAA"}


CLASS_RANK = {"Freshman": 1, "Sophomore": 2, "Junior": 3, "Senior": 4}


def roster_classes(sources=None):
    """{skey: {athlete_id: (rank, label)}}: NCAA class year and WNBA years of experience from ESPN's roster files,
    for the comparison page's "class vs level" table (ESPN rosters have almost no birth dates, so no ages)."""
    out = {}
    for league, season, tag in sources or SOURCES:
        try:
            r = requests.get(f"{REL}/{tag}_rosters/rosters_{season}.parquet", timeout=120)
            r.raise_for_status()
            df = pd.read_parquet(io.BytesIO(r.content))
        except Exception as e:  # noqa: BLE001 - the comparison just leaves class out
            print(f"  classes: {league} {season} rosters unavailable ({type(e).__name__})")
            continue
        m = {}
        for row in df.itertuples():
            aid = int(float(row.athlete_id))
            if league == "NCAA" and row.experience_display_value in CLASS_RANK:
                m[aid] = (CLASS_RANK[row.experience_display_value], row.experience_display_value)
            elif league == "WNBA" and str(row.experience_years).isdigit():
                y = int(row.experience_years)
                m[aid] = (y, "Rookie" if y == 0 else f"{y} yr{'s' if y > 1 else ''} exp")
        out[f"{league}-{season}"] = m
    return out


def conferences():
    """D-I team id -> conference, from ESPN's conference list. ESPN lists only 25 conferences (all of the
    Power conferences in full); other teams have no conference here and count as "other conferences".
    If ESPN is unavailable, the last saved list is used."""
    try:
        r = requests.get("https://site.api.espn.com/apis/site/v2/sports/basketball/womens-college-basketball/groups",
                         timeout=30)
        r.raise_for_status()
        out = {}
        for g in r.json()["groups"]:
            for c in g.get("children", []):
                name = CONF_SHORT.get(c["name"], c["name"].removesuffix(" Conference"))
                for t in c.get("teams", []):
                    out[str(t["id"])] = name
        if len(out) > 100:
            CONF_FILE.write_text(json.dumps(out, indent=0, sort_keys=True))
            return out
    except Exception as e:  # noqa: BLE001
        print("  conferences: ESPN unavailable, using the saved list:", e)
    return json.loads(CONF_FILE.read_text()) if CONF_FILE.exists() else {}


CONFS = None


def build_player(p, box, shots, data_date, logos):
    base = {"name": p["name"], "note": p.get("note", ""), "manual_team": p.get("team", ""),
            **{k: p[k] for k in ("level", "hometown", "height") if p.get(k)}}  # Canadians site: for the All players list
    if not p.get("espn_id"):
        return {**base, "covered": False}
    g = box[box.athlete_id == p["espn_id"]].sort_values("game_date_time")
    if g.empty:
        return {**base, "covered": False}
    last = g.iloc[-1]
    seasons = []
    for skey, sg in g.groupby("skey", sort=False):
        lg = sg.iloc[-1]
        seasons.append({
            "key": skey, "league": lg.league, "label": season_label(lg.league, int(lg.season)),
            "team": lg.team_location, "team_full": lg.team_display_name,
            "logo": (lambda u: logos.setdefault(u, u) if u else None)(
                lg.team_logo if isinstance(lg.team_logo, str) else club_logo_override(lg.team_location)),
            "last": str(lg.game_date), **season_summary(sg),
        })
        if lg.league == "NCAA":
            global CONFS
            if CONFS is None:
                CONFS = conferences()
            seasons[-1]["conf"] = CONFS.get(str(int(lg.team_id)), "")
    seasons.sort(key=lambda s: s["last"], reverse=True)
    games = []
    for _, r in g.iloc[::-1].iterrows():
        games.append({
            "d": str(r.game_date), "s": r.skey, "po": int(r.season_type) == 3,
            "opp": r.opponent_team_location, "oppab": r.opponent_team_abbreviation,
            "ha": "vs" if r.home_away == "home" else "@",
            "wl": "W" if r.team_winner else "L", "sc": f"{int(r.team_score)}-{int(r.opponent_team_score)}",
            "st": bool(r.starter), "min": int(r.minutes), "pts": int(r.points), "reb": int(r.rebounds),
            "oreb": int(r.offensive_rebounds), "ast": int(r.assists), "stl": int(r.steals),
            "blk": int(r.blocks), "tov": int(r.turnovers), "pf": int(r.fouls),
            "fgm": int(r.field_goals_made), "fga": int(r.field_goals_attempted),
            "tpm": int(r.three_point_field_goals_made), "tpa": int(r.three_point_field_goals_attempted),
            "ftm": int(r.free_throws_made), "fta": int(r.free_throws_attempted),
        })
    dnp = [{"d": str(r.game_date), "s": r.skey, "opp": r.opponent_team_location, "oppab": r.opponent_team_abbreviation,
            "ha": "vs" if r.home_away == "home" else "@", "wl": "W" if r.team_winner else "L",
            "sc": f"{int(r.team_score)}-{int(r.opponent_team_score)}", "team": r.team_location}
           for r in DNP[(DNP.athlete_id == p["espn_id"]) & DNP.skey.isin(g.skey.unique())]
           .sort_values("game_date", ascending=False).itertuples()]
    sh = shots[shots.athlete_id_1 == p["espn_id"]]
    shot_map = {k: [[round(float(x), 1), round(float(y) - HOOP_Y, 1), int(m)]
                    for x, y, m in zip(v.coordinate_x_raw, v.coordinate_y_raw, v.scoring_play)]
                for k, v in sh.groupby("skey")}
    days_since = (dt.date.today() - last.game_date).days
    return {
        **base, "covered": True, "espn_id": int(p["espn_id"]),
        "jersey": str(last.athlete_jersey or ""), "pos": last.athlete_position_abbreviation or "",
        "photo": data_uri(last.athlete_headshot_href, PHOTO_W),
        "team": last.team_location, "team_full": last.team_display_name,
        "team_color": "#" + (last.team_color or "666666"), "league": last.league,
        "last_game": str(last.game_date), "last_espn": str(last.game_date), "days_since": days_since,
        "seasons": seasons, "games": games, "shots": shot_map, "dnp": dnp,
    }


SHORT = {"Spain LF Challenge": "LF Challenge", "EuroLeague Women": "EuroLeague", "EuroCup Women": "EuroCup",
         "SuperCup Women": "SuperCup", "Spain Liga Femenina": "LF", "Spain LF-2": "LF-2", "Czech ZBL": "ZBL",
         "France LFB": "LFB", "Romania LNBF": "LNBF", "Turkey KBSL": "KBSL",
         "Sweden Damligan": "Damligan", "Germany DBBL": "DBBL", "Baltic WBBL": "WBBL",
         "France Cup": "Coupe", "Spain Supercopa": "Supercopa"}
CLUB_SHORT = {"toulouse metropole basket": "Toulouse", "hozono global jairis": "Jairis",
              "azulmarino mallorca palma": "Mallorca", "acs sepsi sic sfantu gheorghe": "Sepsi",
              "zvvz usk praha": "USK Praha", "zabiny brno": "Brno", "kibirkstis toks": "Kibirkštis",
              "kibirkstis": "Kibirkštis", "alba berlin": "ALBA Berlin", "lulea basket": "Luleå",
              "probelte jairis": "Jairis", "bk basket zabiny brno": "Brno", "vilniaus kibirkstis": "Kibirkštis"}
CLUB_WORDS = {"basket", "basketball", "club", "bc", "cb", "acs", "asc", "sic", "cs", "csm", "csu", "kk", "zkk",
              "bk", "wbc", "association", "metropole", "global", "hozono", "sas", "sasp", "sad", "a", "c", "de",
              "la", "le", "sant", "josep", "sportul", "studentesc", "femxa", "zorka", "union", "feminine", "w",
              "ac", "enea", "azs", "politechnika", "lotto", "umcs"}


def club_short(name):
    """Short club name for the card kicker and last-game line: 'Hozono Global Jairis' -> 'Jairis'."""
    key = re.sub(r"[^a-z ]+", " ", (name or "").lower())
    key = " ".join(key.split())
    if key in CLUB_SHORT:
        return CLUB_SHORT[key]
    words = [w for w in (name or "").replace("-", " ").split() if w.lower().replace(".", "") not in CLUB_WORDS]
    out = " ".join(words[:2]) or (name or "")
    return out if len(out) <= 18 else words[0]


def summarize_games(gs):
    n = len(gs)
    tot = {k: sum(g[k] for g in gs) for k in ("min", "pts", "reb", "ast", "stl", "blk", "tov",
                                              "fgm", "fga", "tpm", "tpa", "ftm", "fta")}
    pct = lambda m, a: None if a == 0 else round(100 * m / a, 1)
    tsa = tot["fga"] + 0.44 * tot["fta"]
    return {
        "gp": n, "gs": sum(1 for g in gs if g["st"]), "gs_known": all(g["st"] is not None for g in gs),
        "mpg": r1(tot["min"] / n), "ppg": r1(tot["pts"] / n), "rpg": r1(tot["reb"] / n),
        "apg": r1(tot["ast"] / n), "spg": r1(tot["stl"] / n), "bpg": r1(tot["blk"] / n),
        "tpg": r1(tot["tov"] / n), "fg": pct(tot["fgm"], tot["fga"]), "tp": pct(tot["tpm"], tot["tpa"]),
        "tpa": r1(tot["tpa"] / n), "ft": pct(tot["ftm"], tot["fta"]),
        "ts": None if tsa == 0 else round(100 * tot["pts"] / (2 * tsa), 1),
    }


LOGOS = {}  # overseas club logo URLs to embed


def club_logo_override(team):
    """data/logos/<club-slug>.(png|jpg|webp|svg) replaces the source logo, e.g. data/logos/lulea-basket.png"""
    folder = ROOT / "data" / "logos"
    if not folder.exists():
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", (team or "").lower()).strip("-")
    hit = next(iter(sorted(folder.glob(slug + ".*"))), None)
    return "local:" + str(hit) if hit else None


def norm_team(name):
    return re.sub(r"[^a-z]", "", (name or "").lower())[:8]


def merge_overseas(pl, games, shots, sources):
    """Add club games from overseas.py: one season per competition plus an all-competitions total."""
    by_comp = {}
    for g in games:
        by_comp.setdefault(g["s"], []).append(g)
    seasons = []
    first_logo = lambda gs: next((g["logo"] for g in gs if g.get("logo") and norm_team(g["team"]) == norm_team(gs[0]["team"])), None)
    for key, gs in by_comp.items():
        comp, label = key.split("|")
        seasons.append({"key": key, "league": comp, "label": label, "team": gs[0]["team"], "short": club_short(gs[0]["team"]),
                        "team_full": gs[0]["team"], "logo": first_logo(gs), "last": gs[0]["d"], **summarize_games(gs)})
    if len(by_comp) > 1:
        comps = sorted(by_comp, key=lambda k: -len(by_comp[k]))
        label = " + ".join(SHORT.get(k.split("|")[0], k.split("|")[0]) for k in comps)
        seasons.append({"key": "All club|" + overseas.SEASON, "league": label, "short": club_short(games[0]["team"]),
                        "label": overseas.SEASON, "team": games[0]["team"], "team_full": games[0]["team"],
                        "logo": first_logo(games) or next((s["logo"] for s in seasons if s["logo"]), None),
                        "last": games[0]["d"], "parts": list(by_comp), **summarize_games(games)})
        shots = {**shots, "All club|" + overseas.SEASON: [s for v in shots.values() for s in v]}
    # the all-competitions row goes first when it exists, then newest competition first
    seasons.sort(key=lambda s: (s["last"], s["key"].startswith("All club")), reverse=True)
    for s in seasons:
        override = club_logo_override(s["team"])
        if override:
            s["logo"] = override
        if s["logo"]:
            LOGOS.setdefault(s["logo"], s["logo"])
    keep = [{k: v for k, v in g.items() if k not in ("comp", "logo", "no")} for g in games]
    for g in keep:
        g["oppab"] = club_short(g["opp"])
    last = games[0]
    pl.update({
        "covered": True,
        "seasons": seasons + pl.get("seasons", []),
        "games": sorted(keep + pl.get("games", []), key=lambda g: g["d"], reverse=True),
        "shots": {**pl.get("shots", {}), **shots},
        "last_game": max(last["d"], pl.get("last_game", "")),
        "sources": sorted(set(pl.get("sources", [])) | set(sources)),
    })
    pl["days_since"] = (dt.date.today() - dt.date.fromisoformat(pl["last_game"])).days
    newest_no = next((g["no"] for g in games if g.get("no")), None)
    if newest_no and (not pl.get("jersey") or games[0]["d"] > (pl.get("last_espn") or "")):
        pl["jersey"] = newest_no  # club number from the latest overseas box score
    pl.setdefault("jersey", "")
    pl.setdefault("pos", "")
    pl.setdefault("photo", None)
    pl["team"], pl["team_full"], pl["league"] = last["team"], last["team"], last["s"].split("|")[0]


PUBLIC = "--public" in sys.argv
# --site canadians: the Canadian women's tracker (every Canadian in D-I, the WNBA and overseas; canadians.py makes
# its list). Same code and template; written to docs/canadians/, with smaller photos to keep the page light.
SITE = sys.argv[sys.argv.index("--site") + 1] if "--site" in sys.argv else "swnt"
if SITE == "canadians":
    PHOTO_W = 300
COMPARE_CTA = '<a class="profile-cta cta2" href="compare.html"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="8" cy="8" r="3.2"/><circle cx="16" cy="8" r="3.2"/><path d="M1.5 20c0-3.6 2.9-6.2 6.5-6.2s6.5 2.6 6.5 6.2z"/><path d="M13.2 14.3c.9-.4 1.8-.5 2.8-.5 3.6 0 6.5 2.6 6.5 6.2h-6.2"/></svg><span>Compare Players</span><b aria-hidden="true">→</b></a>'
SITE_TEXT = {  # (old, new) text swaps in the templates for the Canadians site
    "canadians": [("<title>Canada SWNT Tracker</title>", "<title>Canadian Women's Basketball Tracker</title>"),
                  ('<h1 class="b2">SWNT Tracker<span>Senior Women\'s National Team · 2026-27</span></h1>',
                   '<h1 class="b2">Canadians Tracker<span>Canadian women · D-I · WNBA · overseas · 2026-27</span></h1>'),
                  # Player Watch and the Detailed Player Profile are SWNT-only
                  ('<button data-tab="watch">SWNT Player Watch</button>'
                   '<a class="tab-link" href="canadians/">All Canadians<span aria-hidden="true"> ↗</span></a>',
                   '<a class="tab-link" href="../">Senior Pool<span aria-hidden="true"> ↗</span></a>'),
                  ('<a class="profile-cta" href="profile.html"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="7.5" r="4"/><path d="M4 21c0-4.4 3.6-7.5 8-7.5s8 3.1 8 7.5z"/></svg><span>Detailed Player Profile</span><b aria-hidden="true">→</b></a>\n  ' + COMPARE_CTA, ""),
                  ('<br><a class="report-in" href="profile.html#${p.slug}">Detailed Player Profile →</a>', ""),
                  ('<button data-tab="ncaa">NCAA</button>', '<button data-tab="ncaap4">NCAA P4</button><button data-tab="ncaa">NCAA</button>'),
                  ('<button data-tab="wnba">WNBA</button>', '<button data-tab="wnba">WNBA</button><button data-tab="all">All players</button>'),
                  ('"Canada · Senior Women"', '"Canada"'),
                  ("<span>Canada Basketball · SWNT</span>", "<span>Canada Basketball · Canadians Tracker</span>")],
}


def site_text(html):
    for old, new in SITE_TEXT.get(SITE, []):
        html = html.replace(old, new)
    return html


# comparison page (preview): earlier seasons too, so a player can be compared with her own past seasons
COMPARE_EXTRA = [("NCAA", y, "espn_womens_college_basketball") for y in range(2020, 2026)] + \
                [("WNBA", y, "espn_wnba") for y in (2023, 2024, 2025)]


FIBA_POS = {"Point Guard": "G", "Guard": "G", "Shooting Guard": "G", "Small Forward": "F", "Forward": "F",
            "Power Forward": "F", "Center": "C", "Centre": "C"}


def fiba_events(roster):
    """National-team events saved by fiba_event.py (data/fiba/<id>.json): for each SWNT player who played, a season
    with her games and percentiles against every player at that event. Returns ({name: {"games", "seasons",
    "profile"}}, {skey: [label, short label]})."""
    names = {overseas.norm(p["name"]): p["name"] for p in roster}
    out, labels = {}, {}
    for f in sorted((ROOT / "data" / "fiba").glob("*.json")):
        d = json.loads(f.read_text())
        c = d["competition"]
        skey = f"FIBA-{c['id']}"
        short = "".join(w[0] for w in c["label"].split() if w[0].isalpha() and w[0].isupper()) or "FIBA"
        labels[skey] = [c["label"], c.get("short") or f"{short} {c.get('season') or ''}".strip()]
        rows, games_by = [], {}
        for p in d["players"]:
            for g in p["games"]:
                mins = (g.get("playDurationInSeconds") or 0) / 60
                gm = d["games"].get(str(g["gameId"]))
                if mins <= 0 or not gm:
                    continue
                n = lambda k: float(g.get(k) or 0)
                rows.append({"athlete_id": p["personId"], "game_id": g["gameId"], "team_id": p["teamId"], "skey": skey,
                             "season": c.get("season") or 0, "game_date": dt.date.fromisoformat(gm["date"]),
                             "game_date_time": pd.Timestamp(gm["date"]), "athlete_display_name": p["name"],
                             "team_location": p["team"], "athlete_position_abbreviation": FIBA_POS.get(p["position"], "G"),
                             "minutes": mins, "points": n("points"), "field_goals_made": n("fieldGoalsMade"),
                             "field_goals_attempted": n("fieldGoalsAttempted"), "three_point_field_goals_made": n("threePointsMade"),
                             "three_point_field_goals_attempted": n("threePointsAttempted"), "free_throws_made": n("freeThrowsMade"),
                             "free_throws_attempted": n("freeThrowsAttempted"), "offensive_rebounds": n("offensiveRebounds"),
                             "defensive_rebounds": n("defensiveRebounds"), "rebounds": n("rebounds"), "assists": n("assists"),
                             "steals": n("steals"), "blocks": n("blockedShots"), "turnovers": n("turnovers"), "fouls": n("personalFouls"),
                             "starter": bool(g.get("isStarter") or g.get("starter")), "did_not_play": False})
                if p["teamCode"] == "CAN":
                    home = gm["a"]["teamId"] == p["teamId"]
                    tp, op = (gm["sa"], gm["sb"]) if home else (gm["sb"], gm["sa"])
                    opp = gm["b"] if home else gm["a"]
                    games_by.setdefault(p["personId"], []).append({
                        "d": gm["date"], "s": skey, "po": False, "opp": opp.get("officialName") or opp.get("shortName"),
                        "oppab": opp.get("code"), "ha": "vs", "wl": "W" if tp > op else "L", "sc": f"{tp}-{op}",
                        "st": bool(g.get("isStarter") or g.get("starter")), "min": round(mins), "pts": int(n("points")),
                        "reb": int(n("rebounds")), "oreb": int(n("offensiveRebounds")), "ast": int(n("assists")),
                        "stl": int(n("steals")), "blk": int(n("blockedShots")), "tov": int(n("turnovers")),
                        "pf": int(n("personalFouls")), "fgm": int(n("fieldGoalsMade")), "fga": int(n("fieldGoalsAttempted")),
                        "tpm": int(n("threePointsMade")), "tpa": int(n("threePointsAttempted")),
                        "ftm": int(n("freeThrowsMade")), "fta": int(n("freeThrowsAttempted"))})
        if not rows:
            continue
        fbox = pd.DataFrame(rows)
        can = {p["personId"]: p for p in d["players"] if p["teamCode"] == "CAN"}
        # shots from FIBA's play-by-play: x across (0-280), y out from the baseline, 280/15 units per metre.
        # Converted to the site's frame (x 0-50 ft across, y feet out from the rim); free throws left out.
        U = 280 / 15
        fshots, fmix = {}, {}
        for gid_, lst in (d.get("shots") or {}).items():
            for pid_, _org, ac, made, x, y, txt, _t in lst:
                if ac not in ("P2", "P3") or pid_ not in can:
                    continue
                fshots.setdefault(pid_, []).append([round(x / 280 * 50, 1), round((y / U - 1.575) * 3.281, 1), int(made)])
                cat = "j3" if ac == "P3" else "rim" if re.search(r"layup|dunk|tip|putback|alley", txt or "", re.I) else "j2"
                m_ = fmix.setdefault(pid_, {"rim": [0, 0], "j2": [0, 0], "j3": [0, 0], "games": set()})
                m_[cat][0] += int(made)
                m_[cat][1] += 1
                m_["games"].add(gid_)
        prof = scout.profiles(fbox, list(can))
        for pid, p in can.items():
            name = names.get(overseas.norm(p["name"]))
            if not name or pid not in prof:
                continue
            logo = data_uri(overseas.FIBA_LOGO.format(org=p["org"]), LOGO_W) if p.get("org") else None
            e = out.setdefault(name, {"games": [], "seasons": [], "profile": {}, "shots": {}, "shotmix": {}})
            if pid in fshots:
                e["shots"][skey] = fshots[pid]
                m_ = fmix[pid]
                n_ = sum(m_[k][1] for k in ("rim", "j2", "j3"))
                e["shotmix"][skey] = {"rim": m_["rim"], "j2": m_["j2"], "j3": m_["j3"], "charted": n_, "total": n_,
                                      "games_charted": len(m_["games"]), "games": len(m_["games"])}
            e["games"] += sorted(games_by.get(pid, []), key=lambda g: g["d"], reverse=True)
            e["seasons"].append({"key": skey, "league": "FIBA", "label": c["label"], "team": "Canada", "logo": logo})
            e["profile"].update(prof[pid])
    print(f"  compare: FIBA events {', '.join(v[0] for v in labels.values()) or 'none'}; {len(out)} SWNT players")
    return out, labels


def compare_payload(payload, roster, offline, data_date):
    """The site's payload with each ESPN player's seasons, games, shots and percentile profiles redone over the
    current seasons plus COMPARE_EXTRA (only for the comparison page; the main site keeps its own seasons)."""
    allsrc = SOURCES + [x for x in COMPARE_EXTRA if x not in SOURCES]
    try:
        fetch(offline, allsrc)
        box_x, shots_x = load(allsrc)
    except Exception as e:  # noqa: BLE001 - fall back to the current seasons only
        print(f"  compare: earlier seasons unavailable ({type(e).__name__}: {e}); current seasons only")
        return payload
    ids = [p["espn_id"] for p in roster if p.get("espn_id")]
    prof = scout.profiles(box_x, ids, classes=roster_classes(allsrc))
    pbp = pd.concat([pd.read_parquet(RAW / f"{lg.lower()}_shots_{yr}.parquet").assign(skey=f"{lg}-{yr}")
                     for lg, yr, _ in allsrc], ignore_index=True)
    scout.add_pbp(prof, box_x, pbp)
    # full-season shot mix from every play-by-play shot (ESPN has court locations for only about a quarter of
    # shots, game by game), plus how many shots and games have a location
    fg = pbp[~pbp.type_text.str.contains("Free", na=False) & pbp.athlete_id_1.isin(ids)].copy()
    fg["cat"] = np.where(fg.score_value == 3, "j3", np.where(fg.type_text.str.contains("LayUp|Dunk|Tip", na=False), "rim", "j2"))
    fg["made"] = fg.scoring_play.fillna(False).astype(bool)
    fg["loc"] = fg.coordinate_x_raw.notna()
    mix = {}
    for (aid, skey), g in fg.groupby(["athlete_id_1", "skey"]):
        d = {c: [int(g[g.cat == c].made.sum()), int((g.cat == c).sum())] for c in ("rim", "j2", "j3")}
        d["charted"], d["total"] = int(g["loc"].sum()), len(g)
        d["games_charted"], d["games"] = int(g[g["loc"]].game_id.nunique()), int(g.game_id.nunique())
        mix.setdefault(int(aid), {})[skey] = d
    by_name = {p["name"]: p for p in roster}
    out, logos = [], {}
    for pl in payload["players"]:
        p = by_name.get(pl["name"], {})
        if not p.get("espn_id"):
            out.append(pl)
            continue
        px = build_player(p, box_x, shots_x, data_date, logos)
        if not px.get("covered"):
            out.append(pl)
            continue
        for s in px["seasons"]:
            u = s.get("logo")
            s["logo"] = (local_uri(Path(u[6:]), LOGO_W) if u.startswith("local:") else data_uri(u, LOGO_W)) if u else None
        m = mix.get(p["espn_id"], {})
        full = {k: v for k, v in px["shots"].items() if m.get(k, {}).get("total") and m[k]["charted"] / m[k]["total"] >= 0.95}
        out.append({**pl, "seasons": px["seasons"], "games": px["games"], "shots": full,
                    "profile": prof.get(p["espn_id"], {}), "shotmix": mix.get(p["espn_id"], {})})
    # FIBA national-team events (data/fiba/), percentiles against every player at the event
    fiba, labels = fiba_events(roster)
    for pl in out:
        e = fiba.get(pl["name"])
        if e:
            pl["games"] = (pl.get("games") or []) + e["games"]
            pl["seasons"] = (pl.get("seasons") or []) + e["seasons"]
            pl["profile"] = {**(pl.get("profile") or {}), **e["profile"]}
            pl["shots"] = {**(pl.get("shots") or {}), **e["shots"]}
            pl["shotmix"] = {**(pl.get("shotmix") or {}), **e["shotmix"]}
            pl["covered"] = True
    print(f"  compare: {sum(len(p.get('profile') or {}) for p in out)} player-seasons with percentiles")
    return {**payload, "players": out, "season_labels": labels}


def main():
    offline = "--offline" in sys.argv
    print("fetching SportsDataverse releases..." if not offline else "using cached data")
    fetch(offline)
    box, shots = load()
    data_date = box.game_date.max()
    roster = json.loads((ROOT / ("data/canadians.json" if SITE == "canadians" else "players.json")).read_text())
    logos = {}
    players = []
    for p in roster:
        print(" ", p["name"])
        pl = build_player(p, box, shots, data_date, logos)
        if pl["covered"]:
            pl["sources"] = ["ESPN via SportsDataverse"]
        elif p.get("level") == "NCAA" and p.get("team"):  # no games yet: conference from her roster team
            global CONFS
            if CONFS is None:
                CONFS = conferences()
            tid = box.loc[box.team_display_name == p["team"], "team_id"]
            pl["conf"] = CONFS.get(str(int(tid.iloc[0])), "") if len(tid) else ""
        players.append(pl)
    print("overseas club games...")
    og, osh, osrc = overseas.collect([p["name"] for p in roster],
                                     {p["name"]: p["overseas"] for p in roster if p.get("overseas")})
    # Hudl InStat (org subscription; collected in a logged-in browser with instat_collect.js): full box
    # scores and shot locations for every club game it covers. It replaces the other feeds' rows for the
    # same dates; their logo and jersey number are kept. Matched by InStat id, not by name.
    idata = instat.load()
    for p in roster:
        ig, ish = instat.player(idata, p.get("instat_id"))
        if not ig:
            continue
        name, old = p["name"], og.get(p["name"], [])
        by_date = {g["d"]: g for g in old}
        for g in ig:
            o = by_date.get(g["d"])
            if o:
                g.update(logo=o.get("logo"), no=o.get("no"), st=o.get("st"))
        rest = [g for g in old if g["d"] not in {g["d"] for g in ig}]
        og[name] = sorted(ig + rest, key=lambda g: g["d"], reverse=True)
        osh[name] = {**osh.get(name, {}), **ish}
        osrc[name] = sorted(set(osrc.get(name, [])) | {"Hudl InStat"}) if rest else ["Hudl InStat"]
    # Eurobasket (org subscription; eurobasket.py, run daily on the Mac): fills games no other source has,
    # e.g. the Baltic league. A game already covered on the same date is left alone.
    edata = eurobasket.load()
    for p in roster:
        eg = eurobasket.player(edata, p.get("eurobasket_url"))
        name = p["name"]
        have = {g["d"] for g in og.get(name, [])}
        new = [g for g in eg if g["d"] not in have]
        if new:
            og[name] = sorted(og.get(name, []) + new, key=lambda g: g["d"], reverse=True)
            osrc[name] = sorted(set(osrc.get(name, [])) | {"Eurobasket"})
    for pl in players:
        if og.get(pl["name"]):
            merge_overseas(pl, og[pl["name"]], osh.get(pl["name"], {}), osrc.get(pl["name"], []))
            print(f"  {pl['name']}: {len(og[pl['name']])} club games ({', '.join(osrc[pl['name']])})")
    # photos for players without a current ESPN headshot: data/photos/<slug>.* first, then ESPN college photo
    for p, pl in zip(roster, players):
        meta = overseas.META.get(p["name"], {})
        if not pl.get("jersey") and (meta.get("jersey") or p.get("jersey")):
            pl["jersey"] = meta.get("jersey") or p["jersey"]
        if not pl.get("pos") and (meta.get("pos") or p.get("pos")):
            pl["pos"] = meta.get("pos") or p["pos"]
        if pl.get("photo"):
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", p["name"].lower()).strip("-")
        local = next(iter(sorted((ROOT / "data" / "photos").glob(slug + ".*"))), None) \
            if (ROOT / "data" / "photos").exists() else None
        if local:
            pl["photo"] = local_uri(local, PHOTO_W)
        elif p.get("fiba_photo") and (fp := data_uri(FIBA_HEADSHOT.format(**p["fiba_photo"]), PHOTO_W)):
            pl["photo"] = fp  # Canada national-team headshot from the latest FIBA event
        elif p.get("photo_url") and (pu := data_uri(p["photo_url"], PHOTO_W)):
            pl["photo"] = pu  # ESPN headshot from her college / WNBA years (Canadians tracker overseas players)
        elif p.get("photo_espn_id"):
            pl["photo"] = data_uri("https://a.espncdn.com/i/headshots/womens-college-basketball/players/full/"
                                   f"{p['photo_espn_id']}.png", PHOTO_W)
    # scouting-report numbers (percentiles vs league peers, skills, similar players) for NCAA/WNBA seasons
    prof = scout.profiles(box, [p["espn_id"] for p in roster if p.get("espn_id")], classes=roster_classes())
    # play-by-play: ESPN's shot events incl. free throws (unfiltered), for creation, quarters, clutch and schedule
    pbp = pd.concat([pd.read_parquet(RAW / f"{lg.lower()}_shots_{yr}.parquet").assign(skey=f"{lg}-{yr}")
                     for lg, yr, _ in SOURCES], ignore_index=True)
    scout.add_pbp(prof, box, pbp)
    for pl in players:
        if pl.get("espn_id"):
            pl["profile"] = prof.get(pl["espn_id"], {})
    logos.update(LOGOS)
    logo_uris = {u: (local_uri(Path(u[6:]), LOGO_W) if u.startswith("local:") else data_uri(u, LOGO_W))
                 for u in logos if isinstance(u, str)}
    for pl in players:
        for s in pl.get("seasons", []):
            s["logo"] = logo_uris.get(s["logo"]) if s["logo"] else None
    # which NCAA season is current (has games), so cards can flag players with none yet
    current = {"NCAA": f"NCAA-{box[box.league == 'NCAA'].season.max()}",
               "WNBA": f"WNBA-{box[box.league == 'WNBA'].season.max()}"}
    # a league is in season if any game was played in the last week of data
    in_season = {lg: bool((data_date - box[box.league == lg].game_date.max()).days <= 7) for lg in ("NCAA", "WNBA")}
    payload = {
        "built": dt.datetime.now(ZoneInfo("America/Toronto")).date().isoformat(),  # Toronto date: "yesterday" = built - 1 on the page and in the email
        "data_through": str(data_date),
        "site": SITE, "current": current, "in_season": in_season, "club_season": overseas.SEASON, "players": players,
    }
    logo_svg = (ROOT / "data" / "brand" / "cb-logo.svg").read_bytes()
    html = site_text((ROOT / "template.html").read_text()).replace(
        "/*__DATA__*/null", json.dumps(payload, separators=(",", ":"))).replace(
        "/*__CB_LOGO__*/", "data:image/svg+xml;base64," + base64.b64encode(logo_svg).decode())
    # scouting-report demo page: same data, its own template
    if (ROOT / "profile.html").exists() and SITE != "canadians":
        tpl = (ROOT / "template.html").read_text()
        chart = tpl[tpl.index("/* ---- shot chart"):tpl.index("/* ---- cards ---- */")]  # one shot-chart source
        page = site_text((ROOT / "profile.html").read_text()).replace("/*__SHOTCHART__*/", chart).replace(
            "/*__DATA__*/null", json.dumps(payload, separators=(",", ":"))).replace(
            "/*__CB_LOGO__*/", "data:image/svg+xml;base64," + base64.b64encode(logo_svg).decode())
        sub = "canadians/" if SITE == "canadians" else ""
        for dest in ([ROOT / "docs" / sub / "profile.html"] if PUBLIC else [OUT.parent / sub / "profile.html"]):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(page)
            print(f"wrote {dest}")
    # player comparison page (SWNT site only): compare.html, with earlier seasons too
    if (ROOT / "compare.html").exists() and SITE != "canadians":
        cpay = compare_payload(payload, roster, offline, data_date)
        tpl = (ROOT / "template.html").read_text()
        chart = tpl[tpl.index("/* ---- shot chart"):tpl.index("/* ---- cards ---- */")]
        page = (ROOT / "compare.html").read_text().replace("/*__SHOTCHART__*/", chart).replace(
            "/*__DATA__*/null", json.dumps(cpay, separators=(",", ":"))).replace(
            "/*__CB_LOGO__*/", "data:image/svg+xml;base64," + base64.b64encode(logo_svg).decode())
        dest = ROOT / "docs" / "compare.html" if PUBLIC else OUT.parent / "compare.html"
        dest.write_text(page)
        print(f"wrote {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
    out = OUT.parent / "canadians" / "index.html" if SITE == "canadians" else OUT
    if PUBLIC:  # same content as the private build, written to docs/ for GitHub Pages
        out = ROOT / "docs" / ("canadians/" if SITE == "canadians" else "") / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB), data through {data_date}")


if __name__ == "__main__":
    main()
