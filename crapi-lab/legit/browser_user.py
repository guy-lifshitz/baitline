#!/usr/bin/env python3
"""A real browser user of the crAPI web UI, driven by Playwright, through the router.

  browser_user.py <router_base> <tag> [--variant N]

One user: sign up, log in, dashboard, add a vehicle (VIN and PIN from the mail catcher, read directly,
not through the router), refresh location, shop and buy, past orders, forum post and comment, profile,
contact a mechanic, reload a few pages (deep links), log out. Variant 1 changes order and data and adds
an apostrophe, a semicolon and a typo URL, like real users do.

Writes <tag>.json: user email, every request URL the browser made (with status), and timings.
legit_check.py reads the router log for this session. Needs playwright (pip install playwright; playwright install chromium).
"""
import json, os, random, re, string, sys, time, urllib.request
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
TAG = sys.argv[2]
VAR = int(sys.argv[sys.argv.index("--variant") + 1]) if "--variant" in sys.argv else 0
# Mail catcher of crAPI (MailHog), read directly, not through the router.
MAIL = os.environ.get("CRAPI_MAIL", "http://127.0.0.1:8025/api/v2/messages")

def rnd(n=6):
    return "".join(random.choice(string.ascii_lowercase) for _ in range(n))

def vin_pin(email, tries=20):
    for _ in range(tries):
        d = json.load(urllib.request.urlopen(MAIL + "?limit=50"))
        for m in d.get("items", []):
            to = " ".join(t["Mailbox"] + "@" + t["Domain"] for t in m["To"])
            if email in to:
                body = m["Content"]["Body"] or m["Raw"]["Data"]
                body = re.sub(r"=\r?\n", "", body).replace("=3D", "=")
                v = re.search(r"VIN:?\s*(?:</?[^>]+>\s*)*([A-Z0-9]{17})", body)
                p = re.search(r"Pincode:?\s*(?:</?[^>]+>\s*)*(\d{4})", body, re.I)
                if v and p:
                    return v.group(1), p.group(1)
        time.sleep(1.5)
    return None, None

def main():
    name = ("Sean OBrien" if VAR else "Dana Levi") + " " + rnd(3).capitalize()
    # Realistic address: real users do not sign up on RFC 2606 reserved domains (example.com / *.test), and a
    # reserved-domain rule would flag a legitimate user who did. The tag is recorded in <tag>.json, not in the address.
    # No dots in the local part: the crAPI web UI email check rejects them (login button never submits).
    email = (name.lower().replace(" ", "") + str(random.randint(10, 99)) + "@"
             + random.choice(["gmail.com", "outlook.com", "yahoo.com", "icloud.com"]))
    phone = "9" + "".join(random.choice(string.digits) for _ in range(9))
    pw = "Pw" + rnd(6) + "#A1x"
    log = {"tag": TAG, "email": email, "variant": VAR, "steps": [], "requests": []}
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1366, "height": 900})
        page = ctx.new_page()
        page.on("response", lambda r: log["requests"].append(
            {"url": r.url, "method": r.request.method, "status": r.status}))

        def step(label, fn):
            t = time.time()
            try:
                fn()
                ok = True
            except Exception as e:
                ok = False
                log["steps"].append({"step": label, "ok": False, "err": str(e)[:200]})
            if ok:
                log["steps"].append({"step": label, "ok": True, "s": round(time.time() - t, 2)})
            page.wait_for_timeout(random.randint(300, 900))

        def signup():
            page.goto(BASE + "/signup")
            page.get_by_placeholder("Full Name").fill(name)
            page.get_by_placeholder("Email").fill(email)
            page.get_by_placeholder("Phone No.").fill(phone)
            page.get_by_placeholder("Password", exact=True).fill(pw)
            page.get_by_placeholder("Re-enter Password").fill(pw)
            page.locator("button[type=submit]").click()
            page.wait_for_timeout(2500)

        def login():
            # The crAPI login form sometimes stays under an ant-spin overlay after load (~1 in 3 runs), which
            # intercepts the click. A real user waits or reloads: wait for the overlay, reload once if it sticks.
            for attempt in range(2):
                page.goto(BASE + "/login")
                try:
                    page.wait_for_selector(".ant-spin-spinning", state="detached", timeout=10000)
                except Exception:
                    if attempt == 0:
                        continue
                page.get_by_placeholder("Email").fill(email)
                page.get_by_placeholder("Password").fill(pw)
                page.locator("button[type=submit]").click()
                page.wait_for_url(re.compile(r"/dashboard"), timeout=15000)
                return

        def add_vehicle():
            vin, pin = vin_pin(email)
            if not vin:
                raise RuntimeError("no VIN mail")
            page.goto(BASE + "/verify-vehicle")
            page.get_by_placeholder("Pin Code").fill(pin)
            page.get_by_placeholder("Vehicle No.").fill(vin)
            page.locator("button[type=submit]").click()
            page.wait_for_timeout(2500)

        def dashboard():
            page.goto(BASE + "/dashboard")
            page.wait_for_load_state("networkidle")
            btn = page.get_by_role("button", name=re.compile("Refresh Location", re.I))
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(1500)

        def shop():
            page.goto(BASE + "/shop")
            page.wait_for_load_state("networkidle")
            buy = page.get_by_role("button", name=re.compile("Buy", re.I))
            if buy.count():
                buy.first.click()
                page.wait_for_timeout(1000)
                ok = page.get_by_role("button", name=re.compile("^OK$|Yes", re.I))
                if ok.count():
                    ok.first.click()
                page.wait_for_timeout(1500)

        def orders():
            page.goto(BASE + "/past-orders")
            page.wait_for_load_state("networkidle")
            link = page.get_by_role("button", name=re.compile("Order Details", re.I))
            if link.count():
                link.first.click()
                page.wait_for_load_state("networkidle")

        def forum():
            page.goto(BASE + "/new-post")
            title = ("Brakes squeal; any idea?" if VAR else "First service went fine") + " " + rnd(3)
            page.get_by_placeholder("Post Title").fill(title)
            page.locator("textarea").first.fill("Car's brakes make noise when it's cold. Dealer's quote: 300$." if VAR
                                                 else "Booked through the app, quick and easy.")
            page.locator("button[type=submit]").click()
            page.wait_for_timeout(2000)
            page.goto(BASE + "/forum")
            page.wait_for_load_state("networkidle")
            first = page.locator(".ant-card, .ant-list-item").first
            if first.count():
                first.click()
                page.wait_for_load_state("networkidle")
                c = page.get_by_role("button", name=re.compile("Add Comment", re.I))
                if c.count():
                    c.first.click()
                    page.get_by_placeholder("Share your thoughts...").fill("Thanks, same here. Didn't expect it to be that easy!")
                    page.locator(".ant-modal button[type=submit]").click()
                    page.wait_for_timeout(1500)

        def profile():
            page.goto(BASE + "/my-profile")
            page.wait_for_load_state("networkidle")

        def mechanic():
            page.goto(BASE + "/dashboard")
            page.wait_for_load_state("networkidle")
            c = page.get_by_role("button", name=re.compile("Contact Mechanic", re.I))
            if c.count():
                c.first.click()
                page.wait_for_load_state("networkidle")
                sel = page.locator(".ant-select").first
                if sel.count():
                    sel.click()
                    page.locator(".ant-select-item-option").first.click()
                page.locator("textarea").first.fill("Engine light on since Tuesday; it's intermittent.")
                page.locator("button[type=submit]").click()
                page.wait_for_timeout(2000)

        def noise():
            page.goto(BASE + "/shopp")             # typo
            page.goto(BASE + "/forum?page=2")       # deep link with query
            page.reload()
            page.go_back()

        def logout():
            lo = page.get_by_text(re.compile("Logout", re.I))
            if lo.count():
                lo.first.click()
            page.wait_for_timeout(1000)

        flow = [("signup", signup), ("login", login), ("dashboard", dashboard), ("add_vehicle", add_vehicle),
                ("shop", shop), ("orders", orders), ("forum", forum), ("profile", profile),
                ("mechanic", mechanic), ("logout", logout)]
        if VAR:
            mid = flow[3:9]
            random.shuffle(mid)
            flow = flow[:3] + mid + [("noise", noise)] + flow[9:]
        for label, fn in flow:
            step(label, fn)
        b.close()
    json.dump(log, open(f"{TAG}.json", "w"), indent=1)
    print(TAG, email, " ".join(f"{s['step']}:{'ok' if s['ok'] else 'FAIL'}" for s in log["steps"]),
          "requests", len(log["requests"]))

if __name__ == "__main__":
    main()
