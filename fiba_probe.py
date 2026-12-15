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
ALL = []
PAT = re.compile(r"fibaCustomFetch\(")


def scan(js):
    if js in seen:
        return ""
    seen.add(js)
    b = overseas._get("https://www.fiba.basketball" + js).text
    ALL.append(b)
    for m in PAT.finditer(b):
        print("JS", js[-34:], "::", b[max(0, m.start() - 80):m.start() + 220].replace("\n", " "))
    return b


for js in chunks:
    scan(js)
for c in [c for c in chunks if "webpack" in c]:
    b = overseas._get("https://www.fiba.basketball" + c).text
    ids = re.findall(r'(\d{2,5}):"([0-9a-f]{16})"', b)
    print("lazy chunks", len(ids))
    for cid, h in ids[:500]:
        scan(f"/_next/static/chunks/{cid}.{h}.js")

H = {"Ocp-Apim-Subscription-Key": re.search(r'NEXT_CLIENT_APIM_SUBSCRIPTION_KEY\\?"\s*:\s*\\?"([0-9a-f]{32})', t).group(1)}
names = sorted(set(re.findall(r'fibaCustomFetch\("([A-Za-z0-9_]+)"', " ".join(ALL))))
print("custom functions:", names)
for nm in names:
    for q in ({"gameId": gid}, {"gdapGameId": gid}, {"id": gid}):
        rr = overseas._get("https://digital-api.fiba.basketball/hapi/getcustomgateway", headers=H, params={**q, "fibaFunction": nm})
        print("TRY", nm, q, rr.status_code, rr.text[:300].replace("\n", " "))
        if rr.status_code == 200 and len(rr.text) > 50:
            break
