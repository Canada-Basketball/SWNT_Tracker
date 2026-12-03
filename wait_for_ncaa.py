"""Wait until the NCAA box-score file has yesterday's games, so the morning email includes them.

The NCAA stats come from SportsDataverse's ESPN files, which update once each morning (Dec 1, 2026: 7:07 a.m.
Toronto). The daily run checks the newest game date in this season's file:
  - it has yesterday (Toronto date)     -> go now
  - newest game is 4+ days old          -> NCAA off (offseason, holiday break): go now, nothing to wait for
  - otherwise                           -> check again every 5 minutes, for up to 75 minutes, then go anyway
    (build.py then fills in the missing games from ESPN: espn_backfill.py)
Always exits 0: a late or unreachable file never stops the daily run, it just means older NCAA data.
Usage: python wait_for_ncaa.py [--max-minutes 75] [--every 5]
"""
import datetime as dt
import io
import sys
import time
from zoneinfo import ZoneInfo

import pandas as pd
import requests

URL = ("https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
       "espn_womens_college_basketball_player_boxscores/player_box_{season}.parquet")


def season(today):
    """ESPN labels a college season by the year it ends: Nov 2026 -> 2027."""
    return today.year + 1 if today.month >= 7 else today.year


def newest_game(today):
    r = requests.get(URL.format(season=season(today)), timeout=120)
    r.raise_for_status()
    df = pd.read_parquet(io.BytesIO(r.content), columns=["game_date"])
    return pd.to_datetime(df["game_date"]).max().date(), r.headers.get("Last-Modified", "?")


def main():
    args = sys.argv[1:]
    max_min = int(args[args.index("--max-minutes") + 1]) if "--max-minutes" in args else 75
    every = int(args[args.index("--every") + 1]) if "--every" in args else 5
    today = dt.datetime.now(ZoneInfo("America/Toronto")).date()
    yesterday = today - dt.timedelta(days=1)
    deadline = time.time() + max_min * 60
    while True:
        try:
            newest, modified = newest_game(today)
            print(f"NCAA file: newest game {newest} (file updated {modified}); yesterday was {yesterday}", flush=True)
            if newest >= yesterday:
                print("Yesterday's NCAA games are in. Going ahead.")
                return
            if (yesterday - newest).days >= 4:
                print("No NCAA games in the last few days (offseason or a break). Going ahead.")
                return
        except Exception as e:  # network hiccup: keep trying until the deadline
            print(f"Could not read the NCAA file ({type(e).__name__}: {e})", flush=True)
        if time.time() + every * 60 > deadline:
            print(f"::warning::Yesterday's NCAA games were not in the file after {max_min} minutes; "
                  "the build will take them from ESPN instead.")
            return
        print(f"Not there yet; checking again in {every} minutes.", flush=True)
        time.sleep(every * 60)


if __name__ == "__main__":
    main()
