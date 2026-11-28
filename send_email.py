"""Daily email: a short note with the link to the SWNT Tracker, sent after each daily rebuild.

Sends through Gmail SMTP with an app password. Settings come from the environment (GitHub secrets):
GMAIL_ADDRESS (sender), GMAIL_APP_PASSWORD, EMAIL_TO (comma-separated recipients).
Usage: python send_email.py [--dry-run]   (--dry-run writes email.html instead of sending)
"""
import datetime as dt
import json
import os
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
SITE = "https://canada-basketball.github.io/SWNT_Tracker/"


def data_through():
    page = (ROOT / "docs" / "index.html").read_text()
    start = page.index("const DATA = ") + len("const DATA = ")
    return json.JSONDecoder().raw_decode(page[start:])[0]["data_through"]


def build():
    today = dt.datetime.now(ZoneInfo("America/Toronto")).date()
    through = dt.date.fromisoformat(data_through())
    title = f"SWNT Tracker · {today:%a %b %-d}"
    text = f"The SWNT Tracker is updated (games through {through:%a %b %-d}).\n\n{SITE}\n"
    page = f"""<div style="font:15px Arial;color:#1b1517">
<p style="margin:0 0 14px">The SWNT Tracker is updated (games through {through:%a %b %-d}).</p>
<p style="margin:0"><a href="{SITE}" style="display:inline-block;background:#ba0c2f;color:#fff;text-decoration:none;padding:10px 18px;border-radius:6px;font-weight:bold">Open the SWNT Tracker</a></p>
<p style="margin:14px 0 0;font-size:12px;color:#6c6064">{SITE}</p></div>"""
    return title, text, page


def main():
    title, text, page = build()
    if "--dry-run" in sys.argv:
        (ROOT / "email.html").write_text(page)
        print("wrote email.html:", title)
        return
    sender, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
    to = [x.strip() for x in os.environ.get("EMAIL_TO", sender).split(",") if x.strip()]
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = title, sender, ", ".join(to)
    msg.attach(MIMEText(text, "plain"))
    msg.attach(MIMEText(page, "html"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(sender, pw)
        s.sendmail(sender, to, msg.as_string())
    print("sent:", title, "to", len(to), "recipient(s)")


if __name__ == "__main__":
    main()
