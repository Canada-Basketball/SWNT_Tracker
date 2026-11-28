"""Daily stats report: box-score tables for the SWNT pool, split into International (club), NCAA and WNBA.

Reads the player data embedded in docs/index.html (so run build.py first) and writes docs/report.html,
one self-contained page. Each section has tabs:
  Last 7 Days        every game in the 7 days up to the data date, grouped by date
  Last 7 Days Avg    per-player averages over those games
  Season Averages    per player and league, sorted by league or by points (International only)
  Game Logs          every game this season, grouped by date
PTS, TRB and AST cells are shaded by value within each table.
Usage: python report.py
"""
import datetime as dt
import html
import json
from pathlib import Path

ROOT = Path(__file__).parent
SRC = ROOT / "docs" / "index.html"
OUT = ROOT / "docs" / "report.html"
SHADE = {"PTS": (200, 16, 46), "TRB": (30, 110, 200), "AST": (30, 140, 70)}
DAYS = 7


def load():
    page = SRC.read_text()
    start = page.index("const DATA = ") + len("const DATA = ")
    return json.JSONDecoder().raw_decode(page[start:])[0]


def pct(m, a):
    return round(100 * m / a, 1) if a else None


def stat_line(gs):
    """Totals -> the derived columns shared by game rows and averages."""
    t = {k: sum(g.get(k) or 0 for g in gs) for k in
         ("min", "pts", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "oreb", "reb", "ast", "pf", "tov", "stl", "blk")}
    t["p2m"], t["p2a"] = t["fgm"] - t["tpm"], t["fga"] - t["tpa"]
    t["dreb"] = t["reb"] - t["oreb"]
    return t


def row_cells(gs, per_game):
    t, n = stat_line(gs), max(len(gs), 1)
    v = (lambda k: round(t[k] / n, 1)) if per_game else (lambda k: t[k])
    tsa = 2 * (t["fga"] + 0.44 * t["fta"])
    return {"GP": len(gs), "MIN": v("min"), "PTS": v("pts"),
            "FGM": v("fgm"), "FGA": v("fga"), "FG%": pct(t["fgm"], t["fga"]),
            "2PM": v("p2m"), "2PA": v("p2a"), "2P%": pct(t["p2m"], t["p2a"]),
            "3PM": v("tpm"), "3PA": v("tpa"), "3P%": pct(t["tpm"], t["tpa"]),
            "FTM": v("ftm"), "FTA": v("fta"), "FT%": pct(t["ftm"], t["fta"]),
            "ORB": v("oreb"), "DRB": v("dreb"), "TRB": v("reb"), "AST": v("ast"),
            "STL": v("stl"), "BLK": v("blk"), "TO": v("tov"), "PF": v("pf"),
            "eFG%": pct(t["fgm"] + 0.5 * t["tpm"], t["fga"]), "TS%": round(100 * t["pts"] / tsa, 1) if tsa else None}


STATS = ["GP", "MIN", "PTS", "FGM", "FGA", "FG%", "2PM", "2PA", "2P%", "3PM", "3PA", "3P%", "FTM", "FTA", "FT%",
         "ORB", "DRB", "TRB", "AST", "STL", "BLK", "TO", "PF", "eFG%", "TS%"]


def fmt(v):
    if v is None:
        return '<span class="na">–</span>'
    return f"{v:.1f}" if isinstance(v, float) else str(v)


def table(lead, rows, groups=None, empty="No games."):
    """lead: leading text columns; rows: [(lead values, stats dict)]; groups: optional [(label, rows)]."""
    if not rows and not groups:
        return f'<p class="empty">{html.escape(empty)}</p>'
    all_rows = [r for _, rs in groups for r in rs] if groups else rows
    top = {k: max([r[1][k] or 0 for r in all_rows] + [0]) for k in SHADE}
    head = "".join(f'<th class="t">{h}</th>' for h in lead) + "".join(
        f'<th{" class=key" if s in SHADE else ""}>{s}</th>' for s in STATS)

    def tr(r):
        cells = "".join(f'<td class="t{" nm" if i == 0 else ""}">{html.escape(str(x))}</td>' for i, x in enumerate(r[0]))
        for s in STATS:
            v = r[1][s]
            if s in SHADE and v and top[s]:
                a = 0.12 + 0.88 * (v / top[s]) ** 1.3
                rgb = ",".join(map(str, SHADE[s]))
                fg = "#fff" if a > 0.55 else "inherit"
                cells += f'<td class="key" style="background:rgba({rgb},{a:.2f});color:{fg}">{fmt(v)}</td>'
            else:
                cells += f'<td{" class=key" if s in SHADE else ""}>{fmt(v)}</td>'
        return f"<tr>{cells}</tr>"

    span = len(lead) + len(STATS)
    if groups:
        body = "".join(f'<tbody><tr class="grp"><th colspan="{span}">{html.escape(label)}</th></tr>'
                       + "".join(tr(r) for r in rs) + "</tbody>" for label, rs in groups)
    else:
        body = "<tbody>" + "".join(tr(r) for r in rows) + "</tbody>"
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead>{body}</table></div>'


def nice_date(d):
    return dt.date.fromisoformat(d).strftime("%a %b %-d, %Y")


def section(name, games, since, extra_league_sort=False):
    """games: [(player, team, league, game)] for this section's current season."""
    lead_g = ["Name", "Team", "Opponent", "League", "Result"]

    def game_row(p, team, lg, g):
        res = f'{g["wl"]} {g["sc"]}' if g.get("sc") else g.get("wl", "")
        opp = ("@ " if g.get("ha") == "@" else "") + (g.get("oppab") or g.get("opp") or "")
        return ([p, team, opp, lg, res], row_cells([g], per_game=False))

    def by_date(items):
        out = {}
        for it in sorted(items, key=lambda x: (x[3]["d"], x[3]["pts"]), reverse=True):
            out.setdefault(it[3]["d"], []).append(game_row(*it))
        return [(nice_date(d), rs) for d, rs in out.items()]

    def averages(items):
        agg = {}
        for p, team, lg, g in items:
            a = agg.setdefault((p, lg), {"team": team, "games": []})
            a["games"].append(g)
        return [([p, a["team"], lg], row_cells(a["games"], per_game=True)) for (p, lg), a in agg.items()]

    recent = [x for x in games if x[3]["d"] >= since]
    by_pts = lambda rs: sorted(rs, key=lambda r: -(r[1]["PTS"] or 0))
    tabs = [("Last 7 Days", table(lead_g, None, by_date(recent), f"No {name} games in the last {DAYS} days.")),
            ("Last 7 Days Avg", table(["Name", "Team", "League"], by_pts(averages(recent)),
                                      empty=f"No {name} games in the last {DAYS} days."))]
    season = averages(games)
    if extra_league_sort:
        leagues = {}
        for r in by_pts(season):
            leagues.setdefault(r[0][2], []).append(r)
        tabs.append(("Season Averages (by League)", table(["Name", "Team", "League"], None, sorted(leagues.items()))))
        tabs.append(("Season Averages (by Points)", table(["Name", "Team", "League"], by_pts(season))))
    else:
        tabs.append(("Season Averages", table(["Name", "Team", "League"], by_pts(season))))
    tabs.append(("Game Logs", table(lead_g, None, by_date(games), "No games this season.")))
    return tabs


def collect(d):
    sections = {"International": [], "NCAA": [], "WNBA": []}
    club = "|" + d["club_season"]
    for p in d["players"]:
        short = {s["key"]: s.get("short") or s.get("team") for s in p.get("seasons", [])}
        for g in p.get("games", []):
            s = g["s"]
            if s.endswith(club):
                sec, lg = "International", s.split("|")[0]
            elif s == d["current"].get("NCAA"):
                sec, lg = "NCAA", "NCAA"
            elif s == d["current"].get("WNBA"):
                sec, lg = "WNBA", "WNBA"
            else:
                continue
            team = short.get(s) or g.get("team") or p.get("team") or ""
            sections[sec].append((p["name"], team, lg, g))
    return sections


def render(d):
    through = d["data_through"]
    since = (dt.date.fromisoformat(through) - dt.timedelta(days=DAYS - 1)).isoformat()
    secs = collect(d)
    logo = (ROOT / "data" / "brand" / "cb-logo.svg").read_text()
    nav, panes = "", ""
    for i, (name, games) in enumerate(secs.items()):
        tabs = section(name, games, since, extra_league_sort=(name == "International"))
        note = ""
        if name == "WNBA" and not d.get("in_season", {}).get("WNBA"):
            note = '<p class="note">WNBA offseason: season tabs show the 2026 regular season.</p>'
        n_recent = len({(g[0], g[3]["d"]) for g in games if g[3]["d"] >= since})
        nav += (f'<button class="sec{" on" if i == 0 else ""}" data-sec="{i}">{name}'
                f'<span class="ct">{n_recent}</span></button>')
        sub = "".join(f'<button class="tab{" on" if j == 0 else ""}" data-tab="{j}">{t}</button>' for j, (t, _) in enumerate(tabs))
        body = "".join(f'<section class="pane{" on" if j == 0 else ""}" data-tab="{j}">{h}</section>' for j, (_, h) in enumerate(tabs))
        panes += f'<div class="secpane{" on" if i == 0 else ""}" data-sec="{i}">{note}<nav class="tabs">{sub}</nav>{body}</div>'
    return TEMPLATE.replace("__LOGO__", logo).replace("__NAV__", nav).replace("__PANES__", panes).replace(
        "__THROUGH__", nice_date(through)).replace("__SINCE__", nice_date(since)).replace("__BUILT__", d["built"])


TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SWNT Daily Stats</title>
<style>
:root{--red:#c8102e;--ink:#1d1f24;--muted:#6b7079;--line:#e3e5e8;--band:#eef0f2;--bg:#fff;--head:#22252b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
header{display:flex;align-items:center;gap:14px;padding:18px 20px 10px;flex-wrap:wrap}
header svg{width:44px;height:44px;flex:none}
h1{margin:0;font-size:26px;letter-spacing:-.02em}
.sub{color:var(--muted);font-size:13px}
.sub a{color:var(--red)}
.secs{display:flex;gap:6px;padding:0 20px;border-bottom:2px solid var(--ink);overflow-x:auto}
.sec{border:0;background:none;font:600 15px inherit;font-family:inherit;padding:10px 14px;cursor:pointer;color:var(--muted);border-radius:6px 6px 0 0;white-space:nowrap}
.sec.on{background:var(--ink);color:#fff}
.ct{display:inline-block;margin-left:7px;padding:0 6px;border-radius:9px;background:var(--red);color:#fff;font-size:11px;line-height:17px;vertical-align:1px}
.tabs{display:flex;gap:4px;padding:12px 20px 0;overflow-x:auto}
.tab{border:1px solid var(--line);background:#fff;font:500 13px inherit;font-family:inherit;padding:6px 12px;border-radius:16px;cursor:pointer;color:var(--ink);white-space:nowrap}
.tab.on{background:var(--red);border-color:var(--red);color:#fff}
.secpane,.pane{display:none}.secpane.on,.pane.on{display:block}
.pane{padding:12px 20px 30px}
.note{margin:12px 20px 0;color:var(--muted)}
.empty{color:var(--muted);padding:20px 0}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:6px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:6px 7px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--line)}
thead th{position:sticky;top:0;background:var(--head);color:#fff;font-size:12px;font-weight:600;z-index:2}
.t{text-align:left}
td.nm,thead th:first-child{position:sticky;left:0;z-index:1}
td.nm{background:#fff;font-weight:600}
thead th:first-child{z-index:3}
tr.grp th{background:var(--band);text-align:left;font-size:13px;font-weight:600;color:var(--ink);padding:7px 8px;position:sticky;left:0}
tbody tr:hover td{background-image:linear-gradient(rgba(0,0,0,.035),rgba(0,0,0,.035))}
td.key{font-weight:600;min-width:42px}
.na{color:#b4b8be}
footer{padding:0 20px 24px;color:var(--muted);font-size:12px}
@media (max-width:600px){header{padding:14px 16px 8px}h1{font-size:21px}.secs,.tabs{padding-left:16px;padding-right:16px}.pane{padding:10px 16px 24px}}
</style></head><body>
<header>__LOGO__<div><h1>SWNT Daily Stats</h1>
<div class="sub">Data through __THROUGH__ &middot; last 7 days = __SINCE__ onward &middot; <a href="./">Player Watch</a></div></div></header>
<nav class="secs">__NAV__</nav>
__PANES__
<footer>Built __BUILT__ from the Player Watch data (InStat, Eurobasket, FIBA, LiveStats, FEB, ESPN). Averages are per game; percentages from totals. Shading: PTS red, TRB blue, AST green, darker = higher within the table.</footer>
<script>
document.querySelectorAll('.sec').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('.sec,.secpane').forEach(e=>e.classList.toggle('on',e.dataset.sec===b.dataset.sec));
});
document.querySelectorAll('.secpane').forEach(p=>p.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{
  p.querySelectorAll('.tab,.pane').forEach(e=>e.classList.toggle('on',e.dataset.tab===b.dataset.tab));
}));
</script>
</body></html>
"""


if __name__ == "__main__":
    OUT.write_text(render(load()))
    print(f"wrote {OUT}")
