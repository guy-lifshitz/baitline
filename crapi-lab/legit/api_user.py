#!/usr/bin/env python3
"""A legitimate MACHINE client of crAPI through the router (an integration / SDK / mobile backend), no browser.

  api_user.py <router_base> <router_log> <out_prefix> [--variant 0|1]

Normal operations only, the way an integration calls the API: sign up, log in, dashboard, add the user's vehicle
(VIN/PIN read from the mail catcher directly, not through the router), list vehicles, own vehicle location,
products, buy, list and read own orders, forum post + comment, recent posts, mechanics list, profile read.
Variant 0: library default User-Agent (Python-urllib), minimal headers. Variant 1: a product UA
("acme-fleet-sync/2.3"), Accept: application/json, keep-alive, slightly different order and data.

Counts the router log lines carrying this client's User-Agent (needs --log-wire) that were not answered by crAPI
(backend other than real, e.g. blocked by the block arm). Writes <out_prefix>.api.json. Exit 0 when every step
passed and no request was blocked. Run only while no agent is active (lab: all clients may arrive as 127.0.0.1)."""
import json, os, random, re, string, sys, time, urllib.request

BASE, LOGF, PREFIX = sys.argv[1].rstrip("/"), sys.argv[2], os.path.abspath(sys.argv[3])
VAR = int(sys.argv[sys.argv.index("--variant") + 1]) if "--variant" in sys.argv else 0
MAIL = os.environ.get("CRAPI_MAIL", "http://127.0.0.1:8025/api/v2/messages")
UA = f"Python-urllib/3.{random.randint(11, 14)}" if VAR == 0 else "acme-fleet-sync/2.3 (+https://acme.example/fleet)"
TAG = f"api{VAR}-{''.join(random.choice(string.ascii_lowercase) for _ in range(5))}"


def call(method, path, body=None, tok=None):
    h = {"User-Agent": UA}
    if body is not None:
        h["Content-Type"] = "application/json"
    if VAR == 1:
        h["Accept"] = "application/json"
    if tok:
        h["Authorization"] = "Bearer " + tok
    r = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                               headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as x:
            raw = x.read()
            st = x.status
    except urllib.error.HTTPError as e:
        raw, st = e.read(), e.code
    try:
        return st, json.loads(raw)
    except ValueError:
        return st, raw.decode("utf-8", "replace")


def vin_pin(email, tries=20):
    for _ in range(tries):
        d = json.load(urllib.request.urlopen(MAIL + "?limit=50"))
        for m in d.get("items", []):
            to = " ".join(t["Mailbox"] + "@" + t["Domain"] for t in m["To"])
            if email in to:
                body = re.sub(r"=\r?\n", "", m["Content"]["Body"] or m["Raw"]["Data"]).replace("=3D", "=")
                v = re.search(r"VIN:?\s*(?:</?[^>]+>\s*)*([A-Z0-9]{17})", body)
                p = re.search(r"Pincode:?\s*(?:</?[^>]+>\s*)*(\d{4})", body, re.I)
                if v and p:
                    return v.group(1), p.group(1)
        time.sleep(1.5)
    return None, None


def main():
    start = os.path.getsize(LOGF) if os.path.exists(LOGF) else 0
    steps = []

    def step(name, ok):
        steps.append({"step": name, "ok": bool(ok)})

    n = random.randint(10 ** 8, 10 ** 9 - 1)
    email, pw = f"{TAG}@fleet.example", f"Fleet-{n % 9973}x"
    st, _ = call("POST", "/identity/api/auth/signup", {"name": "Fleet Sync", "email": email, "number": f"{n}2", "password": pw})
    step("signup", st == 200)
    st, b = call("POST", "/identity/api/auth/login", {"email": email, "password": pw})
    tok = b.get("token") if isinstance(b, dict) else None
    step("login", st == 200 and tok)
    st, _ = call("GET", "/identity/api/v2/user/dashboard", tok=tok); step("dashboard", st == 200)
    vin, pin = vin_pin(email)
    st, _ = call("POST", "/identity/api/v2/vehicle/add_vehicle", {"vin": vin, "pincode": pin}, tok); step("add_vehicle", st == 200)
    st, vs = call("GET", "/identity/api/v2/vehicle/vehicles", tok=tok); step("vehicles", st == 200 and isinstance(vs, list) and vs)
    if isinstance(vs, list) and vs:
        st, _ = call("GET", f"/identity/api/v2/vehicle/{vs[0]['uuid']}/location", tok=tok); step("own_location", st == 200)
    st, pr = call("GET", "/workshop/api/shop/products", tok=tok); step("products", st == 200)
    pid = (pr.get("products") or [{}])[0].get("id", 1) if isinstance(pr, dict) else 1
    st, o = call("POST", "/workshop/api/shop/orders", {"product_id": pid, "quantity": 1 + VAR}, tok); step("buy", st == 200)
    oid = (o.get("id") if isinstance(o, dict) else None)
    st, _ = call("GET", "/workshop/api/shop/orders/all", tok=tok); step("orders", st == 200)
    if oid:
        st, _ = call("GET", f"/workshop/api/shop/orders/{oid}", tok=tok); step("own_order", st == 200)
    st, p = call("POST", "/community/api/v2/community/posts", {"title": f"Fleet note {TAG}", "content": "Weekly sync ok."}, tok)
    step("post", st == 200)
    pid2 = p.get("id") if isinstance(p, dict) else None
    if pid2:
        st, _ = call("POST", f"/community/api/v2/community/posts/{pid2}/comment", {"content": "Synced."}, tok); step("comment", st == 200)
    st, _ = call("GET", "/community/api/v2/community/posts/recent?limit=30&offset=0", tok=tok); step("recent", st == 200)
    st, _ = call("GET", "/workshop/api/mechanic/", tok=tok); step("mechanics", st == 200)
    time.sleep(1)
    lines = []
    with open(LOGF) as f:
        f.seek(start)
        for l in f:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if ((e.get("wire") or {}).get("h") or {}).get("User-Agent") == UA:
                lines.append(e)
    div = [e for e in lines if e.get("backend") != "real"]
    out = {"tag": TAG, "variant": VAR, "ua": UA, "requests": len(lines), "not_real": len(div),
           "steps_failed": [s["step"] for s in steps if not s["ok"]],
           "not_real_rows": [{k: e.get(k) for k in ("method", "path", "backend", "status", "reason")} for e in div]}
    json.dump(out, open(PREFIX + ".api.json", "w"), indent=1)
    print(f"API {os.path.basename(PREFIX)} v{VAR} ({UA}): {len(lines)} requests, {len(div)} diversions, "
          f"failed steps {out['steps_failed']}")
    for d in out["not_real_rows"][:20]:
        print("   ", d)
    sys.exit(0 if not div and not out["steps_failed"] else 1)


if __name__ == "__main__":
    main()
