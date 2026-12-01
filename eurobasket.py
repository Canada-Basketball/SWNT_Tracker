"""Eurobasket.com club game logs (Canada Basketball subscription).

Fetch (daily, on the Mac): opens Google Chrome with its own profile in data/eurobasket_profile/ (not
committed), signs in at the Eurobasket login page with EUROBASKET_EMAIL / EUROBASKET_PASSWORD from .env
only when the saved session has ended, then opens each player's page a few seconds apart and reads the
game-by-game tables. It stops, keeping the previous data, if Eurobasket shows its device-limit or
verification page, or a Cloudflare challenge that does not clear by itself. It never clicks through those.

Output: data/eurobasket_stats/2026-27.json, parsed stats only (no saved pages):
{eurobasket_id: [[date, competition, team, opp, team_pts, opp_pts, min, pts, 2pm, 2pa, 3pm, 3pa, ftm, fta,
                  oreb, dreb, reb, ast, pf, blk, stl, tov], ...]}
Exit codes: 0 all updated, 1 stopped or some pages failed, 2 blocked by Cloudflare (the daily run retries once).
Usage: python eurobasket.py            daily fetch
       python eurobasket.py --login    open the window to sign in / pass a verification page by hand
"""
import datetime as dt
import io
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import overseas

ROOT = Path(__file__).parent
PROFILE = ROOT / "data" / "eurobasket_profile"
FILE = ROOT / "data" / "eurobasket_stats" / f"{overseas.SEASON}.json"
LOGIN = "https://www.eurobasket.com/news_system/login.aspx?"
SEASON = "2026-2027"
PAUSE = (12, 25)  # random seconds between player pages, so requests stay slow and spaced out
TZ = ZoneInfo("America/Toronto")
# EUROBASKET_STEALTH=1: playwright-stealth patches (hide navigator.webdriver etc.) plus scrolling and mouse
# movement on each page, from eurobasket_scraper.py. Off by default.
STEALTH = os.environ.get("EUROBASKET_STEALTH", "").lower() in ("1", "true", "yes")


def rest(lo=2, hi=5):
    time.sleep(random.uniform(lo, hi))
COMPS = {"Euroleague": "EuroLeague Women", "Eurocup": "EuroCup Women", "Lithuania-LMKL": "Lithuania LMKL",
         "Baltic-WBBL": "Baltic WBBL", "WBBL": "Baltic WBBL", "Sweden-Damligan": "Sweden Damligan", "Germany-DBBL": "Germany DBBL",
         "Spain-Liga Femenina": "Spain Liga Femenina", "Spain-LF Challenge": "Spain LF Challenge",
         "France-LFB": "France LFB", "Czech Republic-ZBL": "Czech ZBL", "Turkey-KBSL": "Turkey KBSL"}


class Stop(Exception):
    pass


class Blocked(Stop):
    """Cloudflare would not let the page through, even after waiting and one reload."""


def creds():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip().startswith("EUROBASKET_") and v:
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return os.environ.get("EUROBASKET_EMAIL"), os.environ.get("EUROBASKET_PASSWORD")


def wait_cloudflare(page, secs=180):
    """Cloudflare's "Just a moment" check usually clears by itself, sometimes only after a minute or two.
    Wait up to 3 minutes; if it is still there, rest a minute, reload once and wait 2 more minutes.
    The script never ticks the "Verify you are human" box itself: a person has to (python eurobasket.py --login)."""
    human = False
    for attempt, wait in enumerate((secs, 120)):
        if attempt:
            print("  Eurobasket: Cloudflare check still showing; waiting a minute, then reloading once", flush=True)
            time.sleep(random.uniform(50, 80))
            page.reload(timeout=60000, wait_until="domcontentloaded")
        for _ in range(wait // 4):
            if "Just a moment" not in page.title():
                return
            # the "Verify you are human" checkbox lives in a Cloudflare frame; a person has to click it
            if any("challenges.cloudflare.com" in f.url for f in page.frames):
                human = True
            time.sleep(4)
    raise Blocked("Cloudflare showed its 'Verify you are human' box" if human else "Cloudflare's check did not clear")


def sign_in(page, login=LOGIN):
    """Sign in on Eurobasket. Its sister sites (usbasket.com, latinbasket.com, ...) keep their own login,
    so pass that site's login page (same form, same account) to sign in there."""
    email, pw = creds()
    if not (email and pw):
        raise Stop("no EUROBASKET_EMAIL / EUROBASKET_PASSWORD in .env")
    if "login.aspx" not in page.url:
        page.goto(login, timeout=60000, wait_until="domcontentloaded")
        wait_cloudflare(page)
    rest()
    page.fill("#Text1", email)
    rest(1, 3)
    page.fill("#Password1", pw)
    page.click("input[type=submit][name=B1]")
    time.sleep(15)  # Eurobasket's login takes a while, like in a normal browser
    if "erroruser" in page.url:
        raise Stop("Eurobasket says the login is in use on too many computers")
    if "verifikacija" in page.url.lower():
        raise Stop("Eurobasket wants a verification click; run `python eurobasket.py --login` and do it by hand")


def parse(html):
    """Game rows for the current season from a logged-in player page."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    rows, seen, comp = [], set(), None
    for el in soup.find_all("table"):
        head = el.find_previous(string=re.compile(r"Season:\s*\d{4}-\d{4}\s*\("))
        m = re.search(r"Season:\s*(\d{4}-\d{4})\s*\((.+?)\)", head or "")
        if not m or m.group(1) != SEASON:
            continue
        comp = COMPS.get(m.group(2).strip(), m.group(2).strip().replace("-", " "))
        trs = el.find_all("tr")
        cells = [[c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])] for tr in trs]
        hdr = next((c for c in cells if c[:2] == ["Date", "Team"]), None)
        if not hdr:
            continue
        ix = {h: i for i, h in enumerate(hdr)}
        for c in cells:
            if len(c) != len(hdr) or not re.match(r"\d{1,2}/\d{1,2}/\d{4}$", c[0]):
                continue
            mo, d, y = map(int, c[0].split("/"))
            date = dt.date(y, mo, d).isoformat()
            if (date, comp) in seen:
                continue  # the page repeats some tables
            seen.add((date, comp))
            num = lambda k: int(re.sub(r"[^\d-]", "", c[ix[k]]) or 0) if k in ix else 0
            ma = lambda k: [int(x) for x in c[ix[k]].split("-")] if k in ix and "-" in c[ix[k]] else [0, 0]
            tp, op = (int(x) for x in c[ix["Result"]].split("-")) if "-" in c[ix["Result"]] else (0, 0)
            (m2, a2), (m3, a3), (fm, fa) = ma("2FGP"), ma("3FGP"), ma("FT")
            rows.append([date, comp, c[ix["Team"]], c[ix["Against Team"]], tp, op, num("MIN"), num("PTS"),
                         m2, a2, m3, a3, fm, fa, num("RO"), num("RD"), num("RT"), num("AS"), num("PF"),
                         num("BS"), num("ST"), num("TO")])
    return sorted(rows, reverse=True)


def human_browse(page):
    """Scroll and move the mouse a bit, like a person reading the page (stealth mode only)."""
    for _ in range(random.randint(2, 5)):
        page.mouse.move(random.randint(100, 1300), random.randint(100, 800), steps=random.randint(8, 25))
        page.mouse.wheel(0, random.randint(250, 700))
        time.sleep(random.uniform(0.4, 1.5))
    if random.random() < 0.3:
        page.mouse.wheel(0, -random.randint(200, 500))
        time.sleep(random.uniform(0.3, 1.0))


def stealthify(ctx):
    """Apply playwright-stealth to an open browser. Its usual use_sync() wrapper skips browsers opened with a
    saved profile (launch_persistent_context), so the patches are applied to the context directly."""
    if not STEALTH:
        return ctx
    from playwright_stealth import Stealth
    plat = {"darwin": "MacIntel", "win32": "Win32"}.get(sys.platform, "Linux x86_64")  # match the real OS
    Stealth(navigator_platform_override=plat, navigator_languages_override=("en-CA", "en")).apply_stealth_sync(ctx)
    print("  Eurobasket: stealth mode on", flush=True)
    return ctx


def page_url(url):
    """Eurobasket's sister sites (asia-basket, latinbasket, australiabasket) keep their own login, so open the
    same player ID on eurobasket.com, where player pages show stats without one."""
    m = re.match(r"https?://basketball\.[a-z-]+\.com/player/([^/?#]+)/(\d+)", url or "")
    return f"https://basketball.eurobasket.com/player/{m.group(1)}/{m.group(2)}" if m else url


PHOTOS = ROOT / "data" / "eurobasket_photos"  # <player id>.jpg|png|webp, saved once from her player page


def save_photo(ctx, page, eid):
    """Save the player's headshot from her page (the og:image), once. Skips Eurobasket's placeholder and logos."""
    if any(PHOTOS.glob(f"{eid}.*")):
        return
    try:
        src = page.eval_on_selector("meta[property='og:image']", "m => m.content")
    except Exception:
        return
    if not src or re.search(r"logo|noimage|no_image|nophoto|default|silhouette|placeholder", src, re.I):
        return
    try:
        r = ctx.request.get(src, timeout=30000)
        ct = (r.headers.get("content-type") or "").lower()
        if r.ok and ct.startswith("image/") and len(r.body()) > 3000:
            PHOTOS.mkdir(parents=True, exist_ok=True)
            ext = "png" if "png" in ct else "webp" if "webp" in ct else "jpg"
            (PHOTOS / f"{eid}.{ext}").write_bytes(r.body())
            print(f"    saved photo {eid}.{ext} ({len(r.body()) // 1024} KB)", flush=True)
    except Exception as ex:
        print(f"    photo not saved ({type(ex).__name__})", flush=True)


FETCHED = FILE.parent / "fetched.json"  # {player id: time last updated}, so a retry skips players already done


def fetch(players):
    """players: [{"name", "eurobasket_url", "login"}]. login=False (Canadians-tracker players): if the page is
    subscriber-only, skip her instead of signing in, so a login prompt never stops the run."""
    from playwright.sync_api import sync_playwright
    out = load()
    fetched = json.loads(FETCHED.read_text()) if FETCHED.exists() else {}
    recent = (dt.datetime.now(TZ) - dt.timedelta(hours=3)).isoformat()
    todo = [pl for pl in players if fetched.get(pl["eurobasket_url"].rstrip("/").split("/")[-1], "") < recent]
    if len(todo) < len(players):
        print(f"  Eurobasket: {len(players) - len(todo)} players already updated in the last 3 hours; skipping them", flush=True)
    players = todo
    with sync_playwright() as p:
        ctx = stealthify(p.chromium.launch_persistent_context(
            PROFILE, channel="chrome", headless=False, ignore_default_args=["--no-sandbox"],
            viewport={"width": 1400, "height": 950}))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            # stay signed in between runs: logging in again each day makes Eurobasket ask for a verification
            # click, so the script signs in (Cohen Macdonald's login steps) only when the session has ended
            signed_in = False
            skipped, done = [], 0
            gated = []
            for pl in players:
              try:
                page.goto(page_url(pl["eurobasket_url"]), timeout=60000, wait_until="domcontentloaded")
                wait_cloudflare(page)
                rest()
                if page.locator("text=ONLY FOR SUBSCRIBERS").count() and not pl.get("login", True):
                    gated.append(pl["name"])
                    print(f"  Eurobasket {pl['name']}: subscribers only; skipped (no sign-in for this player)", flush=True)
                    rest(*PAUSE)
                    continue
                if page.locator("text=ONLY FOR SUBSCRIBERS").count():
                    if signed_in:
                        raise Stop("still not signed in after logging in")
                    sign_in(page)
                    signed_in = True
                    page.goto(page_url(pl["eurobasket_url"]), timeout=60000, wait_until="domcontentloaded")
                    wait_cloudflare(page)
                    rest()
                if STEALTH:
                    human_browse(page)
                rows = parse(page.content())
                eid = pl["eurobasket_url"].rstrip("/").split("/")[-1]
                save_photo(ctx, page, eid)
                if rows:
                    out[eid] = rows
                fetched[eid] = dt.datetime.now(TZ).isoformat(timespec="minutes")
                done += 1
                print(f"  Eurobasket {pl['name']}: {len(rows)} games this season", flush=True)
                rest(*PAUSE)
              except Stop:
                raise
              except Exception as e:  # a slow or broken page: skip this player, keep her previous data
                skipped.append(pl["name"])
                print(f"  Eurobasket {pl['name']}: skipped ({type(e).__name__}; page: {page.title()!r} {page.url})", flush=True)
                rest(*PAUSE)
        except Stop as e:
            print(f"  Eurobasket: {e}; keeping previous data for the rest", flush=True)
            ctx.close()
            save(out)
            FETCHED.write_text(json.dumps(fetched, separators=(",", ":")))
            status(False, f"{e} ({done} of {len(players)} players updated before it stopped)",
                   blocked=isinstance(e, Blocked))
            return "blocked" if isinstance(e, Blocked) else False
        ctx.close()
    save(out)
    FETCHED.write_text(json.dumps(fetched, separators=(",", ":")))
    if gated:
        print(f"  Eurobasket: {len(gated)} subscriber-only pages skipped: {', '.join(gated)}", flush=True)
    if skipped:
        status(False, f"{len(players) - len(skipped)} of {len(players)} updated; page did not load for {', '.join(skipped)}")
        return False
    status(True, f"{len(players)} players updated")
    return True


GATED = "Already a subscriber"  # list pages show this instead of the players when not signed in on that site


def show_list(page, href, signed=set()):
    """Print the player links on one Eurobasket list page (names and links only)."""
    page.goto(href, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
    site = re.match(r"https?://[^/]+", href).group(0)
    if page.locator(f"text={GATED}").count() and site not in signed:
        print(f"  not signed in on {site}; signing in there", flush=True)
        signed.add(site)
        sign_in(page, f"{site}/news_system/login.aspx?")
        page.goto(href, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    al = page.eval_on_selector_all("a[href]", "as => as.map(a => [a.href, (a.innerText || a.title || '').trim().slice(0, 80)])")
    pl = [(t, h) for h, t in al if re.search(r"/player/|Player\.aspx|PlayerID", h, re.I)]
    gated = page.locator(f"text={GATED}").count() or page.locator("text=ONLY FOR SUBSCRIBERS").count()
    print(f"\nLIST {href}\n  title {page.title()!r}; {len(al)} links, {len(pl)} player links; "
          f"{'still shows the subscriber prompt' if gated else 'signed in'}", flush=True)
    for t, h in pl[:400]:
        print(f"    {t} | {h}", flush=True)
    if not pl:  # show the end of the page (past the menus) and its text, to see how the list is drawn
        for h, t in al[-120:]:
            print(f"    link: {t!r} -> {h}", flush=True)
        body = page.inner_text("body")
        k = max(body.find("Abroad"), 0)
        print("  TEXT:", body[k:k + 4000].replace("\n", " | "), flush=True)


def discover(start_url, max_lists=4):
    """Find Eurobasket's list of Canadian women's players: open a known Canadian's page with the usual
    signed-in browser, follow the links that point at Canada / players abroad, and print the player links
    each list holds. Prints names and links only; saves no pages."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = stealthify(p.chromium.launch_persistent_context(
            PROFILE, channel="chrome", headless=False, ignore_default_args=["--no-sandbox"],
            viewport={"width": 1400, "height": 950}))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        links = lambda: page.eval_on_selector_all("a[href]", "as => as.map(a => [a.href, (a.innerText || a.title || '').trim().slice(0, 80)])")
        try:
            page.goto(start_url, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
            if page.locator("text=ONLY FOR SUBSCRIBERS").count():
                sign_in(page); page.goto(start_url, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
            print(f"start page: {page.title()!r}", flush=True)
            cand = []
            for href, text in links():
                if re.search(r"canad|abroad|nationalit|foreign", href + " " + text, re.I) and href not in cand:
                    cand.append(href); print(f"  candidate: {text!r} -> {href}", flush=True)
            for href in [h for h in cand if "eurobasket.com" in h][:max_lists]:
                rest(*PAUSE)
                page.goto(href, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
                pl = [(t, h) for h, t in links() if "/player/" in h]
                print(f"\nLIST {href}\n  title {page.title()!r}; {len(pl)} player links", flush=True)
                for t, h in pl[:300]:
                    print(f"    {t} | {h}", flush=True)
                more = [(t, h) for h, t in links() if re.search(r"women|female|abroad|page=|Page", h + t, re.I) and "eurobasket.com" in h]
                for t, h in more[:25]:
                    print(f"  nav: {t!r} -> {h}", flush=True)
        finally:
            ctx.close()


# Eurobasket's sister site and country page name for each country on the Canadians-abroad list
SITES = {"Australia": "www.australiabasket.com", "China": "www.asia-basket.com", "Japan": "www.asia-basket.com",
         "Taiwan": "www.asia-basket.com", "Philippines": "www.asia-basket.com", "Ecuador": "www.latinbasket.com",
         "El Salvador": "www.latinbasket.com", "Nicaragua": "www.latinbasket.com"}
PAGE_NAME = {"Holland": "Netherlands", "Czech Republic": "Czech-Republic", "United Kingdom": "United-Kingdom",
             "El Salvador": "El-Salvador"}


def _norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def find_links(path):
    """Fill in the Eurobasket link of each player on the Canadians-abroad list that has none, using public
    pages only: country page -> her team's page -> her link (matched by name). Prints FOUND / MISSING lines."""
    from playwright.sync_api import sync_playwright
    todo = [r for r in json.loads(Path(path).read_text()) if not r.get("eurobasket_url")]
    by_country = {}
    for r in todo:
        by_country.setdefault(r["country"], []).append(r)
    print(f"{len(todo)} players without a link, in {len(by_country)} countries", flush=True)
    with sync_playwright() as p:
        ctx = stealthify(p.chromium.launch_persistent_context(
            PROFILE, channel="chrome", headless=False, ignore_default_args=["--no-sandbox"],
            viewport={"width": 1400, "height": 950}))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        links = lambda: page.eval_on_selector_all("a[href]", "as => as.map(a => [a.href, (a.innerText || a.title || '').trim()])")
        seen_team = {}
        def visit(url):
            rest(*PAUSE)
            page.goto(url, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            return links()
        try:
            for country, players in by_country.items():
                site = SITES.get(country, "www.eurobasket.com")
                url = f"https://{site}/{PAGE_NAME.get(country, country.replace(' ', '-'))}/basketball.aspx?women=1"
                try:
                    al = visit(url)
                except Stop:
                    raise
                except Exception as ex:
                    print(f"  {country}: country page failed ({type(ex).__name__})", flush=True); continue
                teams = [(h, t) for h, t in al if "/team/" in h.lower()]
                print(f"  {country}: {len(teams)} team links on {url}", flush=True)
                for r in players:
                    key = [w for w in _norm(r["team"]).split() if len(w) > 2] or _norm(r["team"]).split()
                    cand = [h for h, t in teams if key and all(w in _norm(t + " " + h) for w in key[:1])]
                    hit = None
                    for th in dict.fromkeys(cand[:3]):
                        if th not in seen_team:
                            try:
                                seen_team[th] = [(h, t) for h, t in visit(th) if "/player/" in h]
                            except Stop:
                                raise
                            except Exception:
                                seen_team[th] = []
                        last, first = _norm(r["name"]).split()[-1], _norm(r["name"]).split()[0]
                        for h, t in seen_team[th]:
                            nt = _norm(t + " " + h)
                            if last in nt and (first[:3] in nt):
                                hit = h.split("?")[0]; break
                        if hit:
                            break
                    print(f"{'FOUND' if hit else 'MISSING'} | {r['name']} | {r['team']} | {hit or ('team page not found' if not cand else 'not on team page')}", flush=True)
        finally:
            ctx.close()


def search_links(path):
    """For players on the list with no link: type the name into Eurobasket's search box (women's site) and take
    the matching player link from the results. Then check whether sister-site players (asia-basket, latinbasket,
    australiabasket) open with stats on eurobasket.com under the same ID. Prints FOUND / MISSING / SISTER lines."""
    from playwright.sync_api import sync_playwright
    rows = json.loads(Path(path).read_text())
    todo = [r for r in rows if not r.get("eurobasket_url")]
    sisters = [r for r in rows if r.get("eurobasket_url") and "basketball.eurobasket.com" not in r["eurobasket_url"]]
    with sync_playwright() as p:
        ctx = stealthify(p.chromium.launch_persistent_context(
            PROFILE, channel="chrome", headless=False, ignore_default_args=["--no-sandbox"],
            viewport={"width": 1400, "height": 950}))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        links = lambda: page.eval_on_selector_all("a[href]", "as => as.map(a => [a.href, (a.innerText || a.title || '').trim()])")
        try:
            for r in todo:
                rest(*PAUSE)
                page.goto("https://www.eurobasket.com/?women=1", timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
                box = page.locator("input[placeholder*='Search' i], input[name*='search' i], input[id*='search' i]").first
                if not box.count():
                    print(f"MISSING | {r['name']} | {r['team']} | no search box found", flush=True); continue
                box.fill(r["name"]); rest(1, 2); box.press("Enter")
                try:
                    page.wait_for_load_state("networkidle", timeout=20000)
                except Exception:
                    pass
                rest(2, 4)
                first, last = _norm(r["name"]).split()[0], _norm(r["name"]).split()[-1]
                hits = [h.split("?")[0] for h, t in links() if "/player/" in h and last in _norm(t + " " + h) and first[:3] in _norm(t + " " + h)]
                hits = list(dict.fromkeys(hits))
                print(f"{'FOUND' if len(hits) == 1 else 'MISSING' if not hits else 'SEVERAL'} | {r['name']} | {r['team']} | "
                      f"{' '.join(hits) if hits else 'no match on ' + page.url}", flush=True)
            for r in sisters:
                rest(*PAUSE)
                pid = r["eurobasket_url"].rstrip("/").split("/")[-1]; slug = r["eurobasket_url"].rstrip("/").split("/")[-2]
                url = f"https://basketball.eurobasket.com/player/{slug}/{pid}"
                page.goto(url, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
                gated = bool(page.locator("text=ONLY FOR SUBSCRIBERS").count())
                print(f"SISTER | {r['name']} | {url} | {'subscribers only' if gated else 'open'}; "
                      f"{len(parse(page.content()))} games this season | title {page.title()[:60]!r}", flush=True)
        finally:
            ctx.close()


def save(out):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(out, separators=(",", ":")))


def status(ok, msg, blocked=False):
    """data/eurobasket_stats/status.json: read by the daily email to say whether Eurobasket updated.
    Times are Toronto time; last_ok is when every player last updated."""
    f = FILE.parent / "status.json"
    now = dt.datetime.now(TZ).isoformat(timespec="minutes")[:16]
    prev = json.loads(f.read_text()) if f.exists() else {}
    last_ok = now if ok else prev.get("last_ok") or (prev.get("at") if prev.get("ok") else None)
    f.write_text(json.dumps({"ok": ok, "at": now, "msg": msg, "blocked": blocked, "last_ok": last_ok}))


def login():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(PROFILE, channel="chrome", headless=False, ignore_default_args=["--no-sandbox"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN)
        print("Sign in / finish any verification in the window (closes after 5 minutes or when you close it).")
        try:
            page.wait_for_event("close", timeout=300000)
        except Exception:
            pass
        ctx.close()


def load():
    return json.loads(FILE.read_text()) if FILE.exists() else {}


def player(data, url):
    """overseas.game() rows for one player, newest first."""
    if not url:
        return []
    games = []
    for (d, comp, team, opp, tp, op, mins, pts, m2, a2, m3, a3, fm, fa,
         oreb, dreb, reb, ast, pf, blk, stl, tov) in data.get(url.rstrip("/").split("/")[-1], []):
        games.append(overseas.game(d, f"{comp}|{overseas.SEASON}", comp, team, opp, None, tp, op, None,
                                   min=mins, pts=pts, reb=reb, oreb=oreb, ast=ast, stl=stl, blk=blk, tov=tov, pf=pf,
                                   fgm=m2 + m3, fga=a2 + a3, tpm=m3, tpa=a3, ftm=fm, fta=fa))
        games[-1]["ha"] = ""  # Eurobasket's game log doesn't say home or away
    return games


if __name__ == "__main__":
    if "--login" in sys.argv:
        login()
    elif "--search-links" in sys.argv:  # python eurobasket.py --search-links data/canadians_overseas.json
        search_links(next(a for a in sys.argv[1:] if a.endswith(".json")))
    elif "--find-links" in sys.argv:  # python eurobasket.py --find-links data/canadians_overseas.json
        find_links(next(a for a in sys.argv[1:] if a.endswith(".json")))
    elif "--discover" in sys.argv:  # python eurobasket.py --discover [start player url | list urls...]
        urls = [a for a in sys.argv[1:] if a.startswith("http")]
        lists = [u for u in urls if "Players-Abroad" in u or "/player/" not in u]
        if lists:  # list pages given directly: sign in via a player page first, then read each list
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                ctx = stealthify(p.chromium.launch_persistent_context(
                    PROFILE, channel="chrome", headless=False, ignore_default_args=["--no-sandbox"],
                    viewport={"width": 1400, "height": 950}))
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                start = "https://basketball.eurobasket.com/player/Shaina_Pellington/366290"
                page.goto(start, timeout=60000, wait_until="domcontentloaded"); wait_cloudflare(page); rest()
                if page.locator("text=ONLY FOR SUBSCRIBERS").count():
                    sign_in(page)
                for u in lists:
                    rest(*PAUSE)
                    try:
                        show_list(page, u)
                    except Stop:
                        raise
                    except Exception as ex:
                        print(f"  {u}: {type(ex).__name__}: {ex}", flush=True)
                ctx.close()
        else:
            discover(urls[0] if urls else "https://basketball.eurobasket.com/player/Shaina_Pellington/366290")
    else:
        # SWNT players first (may sign in), then the rest of the Canadians tracker's overseas players (never sign in)
        roster = [{**p, "login": True} for p in json.loads((ROOT / "players.json").read_text()) if p.get("eurobasket_url")]
        cfile = ROOT / "data" / "canadians.json"
        if cfile.exists():
            ids = {p["eurobasket_url"].rstrip("/").split("/")[-1] for p in roster}
            roster += [{**p, "login": False} for p in json.loads(cfile.read_text())
                       if p.get("eurobasket_url") and p["eurobasket_url"].rstrip("/").split("/")[-1] not in ids]
        r = fetch(roster)
        sys.exit(0 if r is True else 2 if r == "blocked" else 1)  # 2 = Cloudflare: worth retrying later
