"""Fetch one FIBA national-team event (every team, every player's box scores) from FIBA's public data API and save
it as data/fiba/<competition id>.json for the comparison page. Events are fetched once (they don't change after
they end); re-running replaces the file.
Usage: python fiba_event.py <competition id> <date from> <date to> "<label>" ["<short label>"]
  e.g. python fiba_event.py 209090 2026-08-10 2026-08-30 "2026 Olympic Pre-Qualifier" "OPQT 2026"
"""
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import overseas

OUT = Path(__file__).parent / "data" / "fiba"


def main():
    comp, d0, d1, label = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    short = sys.argv[5] if len(sys.argv) > 5 else ""
    page = overseas._get("https://www.fiba.basketball/en").text
    m = re.search(r'NEXT_CLIENT_APIM_SUBSCRIPTION_KEY\\*"\s*:\s*\\*"([0-9a-f]{32})', page)
    if not m:
        sys.exit("FIBA key not found")
    H = {"Ocp-Apim-Subscription-Key": m.group(1)}
    fj = lambda method, **q: overseas._get(f"{overseas.FIBA}/{method}", headers=H, params=q).json()
    games, a, end = {}, dt.date.fromisoformat(d0), dt.date.fromisoformat(d1)
    while a <= end:
        b = min(end, a + dt.timedelta(days=30))
        for g in fj("getgdapgamesbetweentwodates", dateFrom=a.isoformat(), dateTo=b.isoformat()):
            if (g.get("competition") or {}).get("competitionId") == comp and g.get("teamA") and g.get("teamB"):
                games[g["gameId"]] = g
        a = b + dt.timedelta(days=1)
    if not games:
        sys.exit(f"no games for competition {comp} between {d0} and {d1}")
    c = next(iter(games.values()))["competition"]
    teams = {t["teamId"]: t for g in games.values() for t in (g["teamA"], g["teamB"])}
    print(f"{c.get('officialName')}: {len(games)} games, {len(teams)} teams")
    players = []
    for tid, t in teams.items():
        roster = fj("getgdapcompetitionteamlatestrosterbyteamid", gdapTeamId=tid).get("players", [])
        for p in roster:
            body = fj("getgdapplayergamestatisticsbyplayerid", gdapPlayerId=p["personId"], gdapCompetitionId=comp)
            rows = [r for r in body.get("gameStatistics") or [] if r.get("gameId") in games]
            if not rows:
                continue
            players.append({
                "personId": p["personId"], "name": f"{p.get('firstName', '')} {p.get('lastName', '')}".strip(),
                "nationality": p.get("nationality"), "jersey": str(p.get("uniformNumber") or ""),
                "position": p.get("position") or "", "teamId": tid, "team": t.get("officialName") or t.get("shortName"),
                "teamCode": t.get("code"), "org": t.get("organisationId"),
                "games": [{k: r.get(k) for k in (
                    "gameId", "teamId", "teamName", "versusTeamName", "playDurationInSeconds", "points", "rebounds",
                    "offensiveRebounds", "defensiveRebounds", "assists", "steals", "blockedShots", "turnovers",
                    "personalFouls", "fieldGoalsMade", "fieldGoalsAttempted", "threePointsMade", "threePointsAttempted",
                    "freeThrowsMade", "freeThrowsAttempted", "isStarter", "starter")} for r in rows]})
        print(f"  {t.get('officialName')}: {sum(1 for x in players if x['teamId'] == tid)} players")
    # every shot, from the play-by-play built into FIBA's game page (the page's own shot chart uses it):
    # {"act": "shot", "ac": "P2"/"P3", "txt", "oId" (team org), "pId" (player), "made", "x", "y"}
    shots = {}
    for gid in games:
        # FIBA serves a page without the play-by-play to quick repeat requests: go slowly, retry a few times
        for attempt in range(4):
            time.sleep(8 if attempt == 0 else 30)
            r = overseas._get(f"https://www.fiba.basketball/en/games/{gid}")
            text = r.text.replace('\\"', '"')  # the data sits inside escaped JS strings in the page
            if '{"act":"shot"' in text:
                break
        acts = []
        for m_ in re.finditer(r'\{"act":"shot"[^{}]*\}', text):
            try:
                a_ = json.loads(m_.group(0))
            except ValueError:
                continue
            if a_.get("x") is None or a_.get("y") is None:
                continue
            acts.append([a_.get("pId"), a_.get("oId"), a_.get("ac"), bool(a_.get("made")), a_.get("x"), a_.get("y"),
                         a_.get("txt", ""), a_.get("Time", "")])
        if not acts:
            print(f"  game {gid}: page {r.status_code}, {len(r.text)} chars, {r.text.count('act')} 'act', "
                  f"{text.count('{\"act\":\"shot\"')} shot objects, url {r.url[:140]}")
        # the page repeats the play-by-play; keep each shot once
        shots[str(gid)] = [list(x) for x in dict.fromkeys(tuple(x) for x in acts)]
        print(f"  game {gid}: {len(shots[str(gid)])} shots")
    allxy = [(s_[4], s_[5]) for v in shots.values() for s_ in v]
    if allxy:
        xs, ys = [a for a, _ in allxy], [b for _, b in allxy]
        print(f"  shot coords: x {min(xs)}..{max(xs)}, y {min(ys)}..{max(ys)}")
    OUT.mkdir(parents=True, exist_ok=True)
    data = {"competition": {"id": comp, "name": c.get("officialName"), "label": label, "short": short, "season": c.get("season"),
                            "start": c.get("start"), "end": c.get("end")},
            "games": {str(k): {"date": g["gameDateTime"][:10], "a": g["teamA"], "b": g["teamB"],
                               "sa": g.get("teamAScore"), "sb": g.get("teamBScore")} for k, g in games.items()},
            "players": players, "shots": shots}
    (OUT / f"{comp}.json").write_text(json.dumps(data, indent=0, ensure_ascii=False))
    print(f"wrote data/fiba/{comp}.json: {len(players)} players")


if __name__ == "__main__":
    main()
