"""One-off: find where FIBA's game page gets its shot chart (play-by-play) data."""
import re
import sys

import overseas

gid = int(sys.argv[1])
r = overseas._get(f"https://www.fiba.basketball/en/games/{gid}", allow_redirects=True)
t = r.text
print("page", r.status_code, r.url)
for w in ("shot", "Shot", "actionType", "playByPlay", "pbp", '\\"x\\"', "coordX", "FIBA_CUSTOM"):
    print("HTML count", w, t.count(w))
i = t.find("Shot")
print("HTML first Shot ctx:", t[max(0, i - 200): i + 400].replace("\n", " ") if i >= 0 else "-")
chunks = sorted(set(re.findall(r'/_next/static/chunks/[^"\' ]+\.js', t)))
seen = set()
PAT = re.compile(r"FIBA_CUSTOM_URL|getcustomgateway|shot[Cc]hart|ShotChart")


def scan(js):
    if js in seen:
        return ""
    seen.add(js)
    b = overseas._get("https://www.fiba.basketball" + js).text
    for m in PAT.finditer(b):
        print("JS", js[-34:], m.group(0), "::", b[max(0, m.start() - 300):m.start() + 400].replace("\n", " "))
    return b


for js in chunks:
    scan(js)
for c in [c for c in chunks if "webpack" in c]:
    b = overseas._get("https://www.fiba.basketball" + c).text
    ids = re.findall(r'(\d{2,5}):"([0-9a-f]{16})"', b)
    print("lazy chunks", len(ids))
    for cid, h in ids[:500]:
        scan(f"/_next/static/chunks/{cid}.{h}.js")
