"""Daily 7:00 email: yesterday's games for the SWNT pool, from the published page's data.

Sends through Gmail SMTP with an app password. Settings come from the environment (GitHub secrets):
GMAIL_ADDRESS (sender), GMAIL_APP_PASSWORD, EMAIL_TO (comma-separated recipients of both emails),
EMAIL_TO_SWNT / EMAIL_TO_CANADIANS (optional: extra recipients of only that email).
Usage: python send_email.py [--dry-run]   (--dry-run writes email.html instead of sending)
"""
import datetime as dt
import html
import json
import os
import re
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
# --site canadians: the Canadian women's tracker's email (docs/canadians/), same layout
CANADIANS = "--site" in sys.argv and sys.argv[sys.argv.index("--site") + 1] == "canadians"
SITE = "https://canada-basketball.github.io/SWNT_Tracker/" + ("canadians/" if CANADIANS else "")
NAME = "Canadians Tracker" if CANADIANS else "SWNT Tracker"


def data():
    page = (ROOT / "docs" / ("canadians/" if CANADIANS else "") / "index.html").read_text()
    start = page.index("const DATA = ") + len("const DATA = ")
    return json.JSONDecoder().raw_decode(page[start:])[0]


def league(s):
    return "NCAA" if s.startswith("NCAA-") else "WNBA" if s.startswith("WNBA-") else s.split("|")[0]


def pct(m, a):
    return f"{100 * m / a:.0f}%" if a else "–"


def eurobasket_status(today):
    """(footer note, warning box or ""). The box goes at the top of the email when Eurobasket did not update."""
    f = ROOT / "data" / "eurobasket_stats" / "status.json"
    st = json.loads(f.read_text()) if f.exists() else None
    if st and st["ok"] and st["at"][:10] == today.isoformat():
        note = f' ({html.escape(st["note"])}.)' if st.get("note") else ""
        return f'Eurobasket updated today at {st["at"][11:16]}.{note}', ""
    last = (st or {}).get("last_ok")
    since = f"The site shows Eurobasket data from {dt.datetime.fromisoformat(last):%a %b %-d}." if last else \
        "The site shows the last Eurobasket data it had."
    if not st or st["at"][:10] != today.isoformat():
        why = "The Eurobasket step did not run today (check the Daily refresh run in the repo's Actions tab)."
    elif st.get("blocked"):
        why = (f"Cloudflare blocked it twice, 15 minutes apart: {html.escape(st['msg'])}. It tries again tomorrow. "
               "If this keeps happening, run <code>python eurobasket.py --login</code> on a computer and tick the box by hand.")
    else:
        why = (f"{html.escape(st['msg'])}. If it mentions a verification click or too many computers, "
               "run <code>python eurobasket.py --login</code> on a computer and sign in by hand.")
    box = ('<div style="background:#fdecef;border-left:4px solid #ba0c2f;padding:10px 12px;margin:0 0 14px">'
           f'<b style="color:#ba0c2f">Eurobasket did not update today.</b> {why} {since}</div>')
    return "Eurobasket did not update today (see above).", box


def build():
    d = data()
    today = dt.datetime.now(ZoneInfo("America/Toronto")).date()
    # "yesterday" = the day before the page was built, exactly as the site's Yesterday view counts it
    day = (dt.date.fromisoformat(d["built"]) - dt.timedelta(days=1)).isoformat()
    current = set(d["current"].values())
    rows = []
    for p in d["players"]:
        team_of = {s["key"]: s.get("short") or s.get("team") for s in p.get("seasons", [])}
        for g in p.get("games", []):
            if g["d"] == day and (g["s"] in current or g["s"].endswith("|" + d["club_season"])):
                rows.append((g["pts"], p["name"], g.get("team") or team_of.get(g["s"], ""), league(g["s"]), g))
    rows.sort(key=lambda r: -r[0])
    # games a player sat out (on the roster, didn't play): listed after the box scores as "DNP"
    dnps = []
    for p in d["players"]:
        team_of = {s["key"]: s.get("short") or s.get("team") for s in p.get("seasons", [])}
        for g in p.get("dnp", []):
            if g["d"] == day and (g["s"] in current or g["s"].endswith("|" + d["club_season"])):
                dnps.append((p["name"], g.get("team") or team_of.get(g["s"], ""), league(g["s"]), g))
    dnps.sort(key=lambda r: r[0])
    th = "padding:7px 6px;background:#85091e;color:#fff;font:600 11px Arial;text-align:right;white-space:nowrap"
    td = "padding:7px 6px;border-bottom:1px solid #eee;font:13px Arial;text-align:right;white-space:nowrap;vertical-align:middle"
    cols = ["Player", "Result", "MIN", "PTS", "REB", "AST", "STL", "BLK", "TO", "FG", "3P", "FT"]
    head = "".join(f'<th style="{th}{";text-align:left" if i < 2 else ""}">{h}</th>' for i, h in enumerate(cols))
    body = ""
    for n, (pts, name, team, lg, g) in enumerate(rows):
        bg = ";background:#faf6f7" if n % 2 else ""
        who = (f'<b style="font:600 13px Arial">{html.escape(name)}</b><br>'
               f'<span style="font:12px Arial;color:#6c6064">{html.escape(team)} · {html.escape(lg)}</span>')
        res = (f'<span style="color:{"#1a7f37" if g["wl"] == "W" else "#ba0c2f"};font-weight:600">{g["wl"]}</span> {g["sc"]}<br>'
               f'<span style="font:12px Arial;color:#6c6064">{"@" if g.get("ha") == "@" else "vs"} {html.escape(str(g["opp"]))}</span>')
        stats = [g["min"], f"<b>{pts}</b>", g["reb"], g["ast"], g["stl"], g["blk"], g["tov"],
                 f'{g["fgm"]}-{g["fga"]}', f'{g["tpm"]}-{g["tpa"]}', f'{g["ftm"]}-{g["fta"]}']
        body += (f'<tr><td style="{td};text-align:left;white-space:normal;min-width:130px{bg}">{who}</td>'
                 f'<td style="{td};text-align:left;white-space:normal;min-width:120px{bg}">{res}</td>'
                 + "".join(f'<td style="{td}{bg}">{c if i == 1 else html.escape(str(c))}</td>' for i, c in enumerate(stats))
                 + "</tr>")
    for n, (name, team, lg, g) in enumerate(dnps, len(rows)):
        bg = ";background:#faf6f7" if n % 2 else ""
        who = (f'<b style="font:600 13px Arial;color:#6c6064">{html.escape(name)}</b><br>'
               f'<span style="font:12px Arial;color:#6c6064">{html.escape(team)} · {html.escape(lg)}</span>')
        res = (f'<span style="color:{"#1a7f37" if g["wl"] == "W" else "#ba0c2f"};font-weight:600">{g["wl"]}</span> {g["sc"]}<br>'
               f'<span style="font:12px Arial;color:#6c6064">{"@" if g.get("ha") == "@" else "vs"} {html.escape(str(g["opp"]))}</span>')
        body += (f'<tr><td style="{td};text-align:left;white-space:normal;min-width:130px{bg}">{who}</td>'
                 f'<td style="{td};text-align:left;white-space:normal;min-width:120px{bg}">{res}</td>'
                 f'<td colspan="{len(cols) - 2}" style="{td};text-align:left;color:#6c6064;font-style:italic{bg}">DNP · did not play</td></tr>')
    st_file = ROOT / "data" / "eurobasket_stats" / "status.json"
    st = json.loads(st_file.read_text()) if st_file.exists() else None
    eb, alert = eurobasket_status(today)
    top = rows[0] if rows else None
    lead = (f"{len(rows)} game{'s' if len(rows) != 1 else ''} yesterday. Top scorer: <b>{html.escape(top[1])}</b>, {top[0]} pts ({html.escape(top[3])})."
            if rows else "None of our players played yesterday.")
    title = f"{'Canadians' if CANADIANS else 'SWNT'} daily · {dt.date.fromisoformat(day):%a %b %-d}" + (" · ⚠ Eurobasket not updated" if alert else "")
    page = f"""<div style="font:14px Arial;color:#1b1517;max-width:900px">
<h2 style="font:700 20px Arial;color:#ba0c2f;margin:0 0 6px">{title}</h2>
{alert}<p style="margin:0 0 12px">{lead}</p>
{f'<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%"><tr>{head}</tr>{body}</table>' if rows or dnps else ''}
<p style="margin:16px 0 4px"><a href="{SITE}#yesterday" style="color:#ba0c2f">See these games on the {NAME}</a>, plus 7-day stats, season averages, game logs and player views.</p>
<p style="margin:0;color:#6c6064;font-size:12px">{eb} Data through {d["data_through"]} (NCAA/WNBA via ESPN; overseas via Hudl InStat and Eurobasket).</p>
<p style="margin:10px 0 0;color:#6c6064;font-size:12px">Statistical information maintained by Jordan Ngo. Please reach out to Nick/Jordan if there are any issues.</p></div>"""
    return title, page


def main():
    title, page = build()
    if "--dry-run" in sys.argv:
        (ROOT / ("email-canadians.html" if CANADIANS else "email.html")).write_text(page)
        print(f"wrote {'email-canadians.html' if CANADIANS else 'email.html'}:", title)
        return
    sender, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
    # EMAIL_TO gets both emails; EMAIL_TO_SWNT / EMAIL_TO_CANADIANS add people who get only that site's email
    extra = os.environ.get("EMAIL_TO_CANADIANS" if CANADIANS else "EMAIL_TO_SWNT", "")
    # addresses may be separated by commas, semicolons, spaces or new lines
    to = [x for x in dict.fromkeys(re.split(r"[,;\s]+", os.environ.get("EMAIL_TO", sender) + "," + extra)) if "@" in x]
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = title, sender, ", ".join(to)
    msg.attach(MIMEText(page, "html"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(sender, pw)
        s.sendmail(sender, to, msg.as_string())
    print("sent:", title, "to", len(to), "recipient(s)")


if __name__ == "__main__":
    main()
