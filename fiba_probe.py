"""One-off: print every field of one FIBA game and try the FIBA LiveStats (Genius) feed for it."""
import json, re, sys
import overseas
gid = int(sys.argv[1]); d0, d1 = sys.argv[2], sys.argv[3]
page = overseas._get("https://www.fiba.basketball/en").text
k = re.search(r'NEXT_CLIENT_APIM_SUBSCRIPTION_KEY\\*"\s*:\s*\\*"([0-9a-f]{32})', page).group(1)
H = {"Ocp-Apim-Subscription-Key": k}
games = overseas._get(f"{overseas.FIBA}/getgdapgamesbetweentwodates", headers=H, params={"dateFrom": d0, "dateTo": d1}).json()
g = next(x for x in games if x.get("gameId") == gid)
print(json.dumps({kk: vv for kk, vv in g.items() if kk not in ("competition", "round")}, indent=1))
for cand in sorted({str(gid)} | {str(v) for kk, v in g.items() if isinstance(v, (int, str)) and re.fullmatch(r"\d{6,8}", str(v))}):
    r = overseas._get(f"{overseas.GENIUS}/data/{cand}/data.json")
    print("genius", cand, r.status_code, r.text[:150].replace("\n", " "))
full = overseas._get(f"{overseas.FIBA}/getgdapgamebyid", headers=H, params={"gdapGameId": gid}).json()
def walk(o, path=""):
    if isinstance(o, dict):
        for kk, vv in o.items(): walk(vv, f"{path}.{kk}")
    elif isinstance(o, list):
        print(f"{path}: list[{len(o)}]", json.dumps(o[:1])[:300] if o else "")
        for i, vv in enumerate(o[:1]): walk(vv, f"{path}[{i}]")
    else:
        print(f"{path} = {str(o)[:120]}")
walk(full)
for m in ("getgdapgamebyid", "getgdapgameboxscorebygameid", "getgdapgameplaybyplaybygameid", "getgdapgameshotchartbygameid"):
    try:
        r = overseas._get(f"{overseas.FIBA}/{m}", headers=H, params={"gdapGameId": gid, "gameId": gid})
        print(m, r.status_code, r.text[:300].replace("\n", " "))
    except Exception as e:
        print(m, "error", e)

# FIBA's own game page: how does it call hapi/getcustomgateway (play-by-play / shot chart)?
r = overseas._get(f"https://www.fiba.basketball/en/games/{gid}", allow_redirects=True)
t = r.text
for m_ in re.finditer(r"getcustomgateway", t):
    print("HTML ctx:", t[max(0, m_.start() - 300):m_.start() + 300].replace("\n", " "))
chunks = sorted(set(re.findall(r'/_next/static/chunks/[^"\' ]+\.js', t)))
print(len(chunks), "chunks")
for js in chunks:
    b = overseas._get("https://www.fiba.basketball" + js).text
    for m_ in re.finditer(r"getcustomgateway|shotChart|shotchart|playByPlay|livestats|fibalivestats|actions\.json|data\.json", b):
        print("JS", js[-30:], m_.group(0), "::", b[max(0, m_.start() - 250):m_.start() + 250].replace("\n", " "))
