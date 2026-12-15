"""One-off: find FIBA shot data for a game (page payload / Next.js RSC)."""
import re
import sys

import overseas

gid = int(sys.argv[1])
r = overseas._get(f"https://www.fiba.basketball/en/games/{gid}", allow_redirects=True)
url, t = r.url.split(",")[0], r.text
print("page", r.status_code, url, len(t))
for m in list(re.finditer(r"shot", t))[:16]:
    print("ctx shot:", t[max(0, m.start() - 120):m.start() + 160].replace("\n", " "))
for m in list(re.finditer(r'\\"x\\"', t))[:3]:
    print("ctx x:", t[max(0, m.start() - 200):m.start() + 300].replace("\n", " "))
# Next.js tabs: try the RSC payload for the shot chart tab
for u, h in ((url + "?tab=shotChart", {}), (url, {"RSC": "1"}), (url + "/shot-chart", {}), (url + "?view=shotChart", {"RSC": "1"})):
    rr = overseas._get(u, headers=h)
    tt = rr.text
    n = tt.count("shot") + tt.count("Shot")
    print("TRY", u[-60:], h, rr.status_code, len(tt), "shot mentions", n)
    for m in list(re.finditer(r'"(?:x|posX|coordX|shotX)"\s*:', tt))[:2]:
        print("   coords ctx:", tt[max(0, m.start() - 200):m.start() + 300].replace("\n", " "))
# scripts loaded for this route (game page chunks) and any URLs they fetch
chunks = sorted(set(re.findall(r'/_next/static/chunks/[^"\' ]+\.js', t)))
for js in chunks:
    if "games" not in js and "page" not in js:
        continue
    b = overseas._get("https://www.fiba.basketball" + js).text
    urls = sorted(set(re.findall(r'https?://[a-z0-9.-]+\.[a-z]{2,}[^"\'` ]{0,80}', b)))
    fns = sorted(set(re.findall(r'"(get[a-zA-Z]{6,})"', b)))
    print("PAGE JS", js[-60:], "urls:", urls[:12], "fns:", fns[:30])
    for m in list(re.finditer(r"[Ss]hot", b))[:6]:
        print("   shot ctx:", b[max(0, m.start() - 150):m.start() + 250].replace("\n", " "))
