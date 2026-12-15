"""One-off helper: list Canada's FIBA women's national-team games (competition, game ids, scores) between two dates,
from FIBA's public data API (the same one overseas.py reads for EuroLeague / EuroCup Women).
Usage: python fiba_lookup.py 2025-06-01 2026-12-31 [team substring, default Canada]
"""
import json
import re
import sys

import overseas


def main():
    d0, d1 = sys.argv[1], sys.argv[2]
    team = sys.argv[3] if len(sys.argv) > 3 else "Canada"
    page = overseas._get("https://www.fiba.basketball/en").text
    m = re.search(r'NEXT_CLIENT_APIM_SUBSCRIPTION_KEY\\*"\s*:\s*\\*"([0-9a-f]{32})', page)
    if not m:
        sys.exit("FIBA key not found")
    H = {"Ocp-Apim-Subscription-Key": m.group(1)}
    import datetime as dt
    games, a, end = [], dt.date.fromisoformat(d0), dt.date.fromisoformat(d1)
    while a <= end:  # one month per request (the API returns nothing for long ranges)
        b = min(end, a + dt.timedelta(days=30))
        r = overseas._get(f"{overseas.FIBA}/getgdapgamesbetweentwodates", headers=H,
                          params={"dateFrom": a.isoformat(), "dateTo": b.isoformat()})
        try:
            games += r.json()
        except ValueError:
            print(f"  {a}..{b}: HTTP {r.status_code}, {r.text[:120]!r}")
        a = b + dt.timedelta(days=1)
    print(f"{len(games)} FIBA games between {d0} and {d1}")
    def nm(t):
        return " ".join(str((t or {}).get(k) or "") for k in ("officialName", "name", "shortName", "code"))
    mine = [g for g in games if team.lower() in (nm(g.get("teamA")) + " " + nm(g.get("teamB"))).lower()]
    comps = {}
    for g in mine:
        c = g.get("competition") or {}
        comps.setdefault((c.get("competitionId"), c.get("name") or c.get("officialName")), []).append(g)
    for (cid, cname), gs in sorted(comps.items(), key=lambda x: x[1][0]["gameDateTime"]):
        print(f"\n== {cid} · {cname} · {len(gs)} games")
        for g in sorted(gs, key=lambda g: g["gameDateTime"]):
            print(" ", g["gameDateTime"][:10], g["gameId"], (g.get("teamA") or {}).get("name"), g.get("teamAScore"), "-",
                  g.get("teamBScore"), (g.get("teamB") or {}).get("name"), "| status", g.get("statusCode"))
    if mine:
        print("\nfirst game, all fields:")
        print(json.dumps(mine[0], indent=1)[:4000])


if __name__ == "__main__":
    main()
