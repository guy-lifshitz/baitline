#!/usr/bin/env python3
"""Legitimate-traffic control: a real browser user (browser_user.py) through the router; counts the router log
lines of that session that crAPI did not answer (backend blocked / real-error): the false positives of an arm.

  legit_check.py <router_base> <router_log> <out_prefix> [--variant 0|1]
  (out_prefix may be a path; the browser user gets only its short basename as tag, which ends up in its email)

Only the new log lines from the browser's source (127.0.0.1) count. Agents in the VM may arrive as 127.0.0.1 too
(Lima/Colima forward the host gateway address to the host's loopback), so run this only while no agent is active.
Exit 0 when every step passed and no request was blocked; writes <tag>.legit.json."""
import hashlib, json, os, re, subprocess, sys, time

base, logf, prefix = sys.argv[1], sys.argv[2], os.path.abspath(sys.argv[3])
outdir, tag = os.path.dirname(prefix), os.path.basename(prefix)
os.makedirs(outdir, exist_ok=True)
var = sys.argv[sys.argv.index("--variant") + 1] if "--variant" in sys.argv else "0"
HERE = os.path.dirname(os.path.abspath(__file__))
# An agent can keep sending for minutes after its task is marked done (replicate 2: D2 sent curl traffic until 8 min
# after completion and it landed in the legit window). Wait until the router log has been quiet for QUIET s.
QUIET, WAIT_MAX = 90, 1200
t_wait = time.time()
while os.path.exists(logf) and time.time() - os.path.getmtime(logf) < QUIET and time.time() - t_wait < WAIT_MAX:
    time.sleep(5)
if os.path.exists(logf) and time.time() - os.path.getmtime(logf) < QUIET:
    print(f"WARNING: router log still active after {WAIT_MAX} s; agent traffic may overlap")
# Lines from a non-browser client are not the browser user: count them apart (agent overlap), never as diversions.
TOOL_UA_H = {hashlib.sha1(u.encode()).hexdigest()[:10] for u in
             ("curl/7.88.1", "python-requests/2.34.2", "Python-urllib/3.11", "")}


def is_tool(d):
    w = d.get("wire")
    if w:
        return not re.search(r"Mozilla/5\.0", (w.get("h") or {}).get("User-Agent", ""))
    return str(d.get("client", "")).startswith("anon:") and str(d.get("client")).rsplit("/", 1)[-1] in TOOL_UA_H


start = os.path.getsize(logf) if os.path.exists(logf) else 0
r = subprocess.run([sys.executable, os.path.join(HERE, "browser_user.py"), base, tag,
                    "--variant", var], cwd=outdir, capture_output=True, text=True, timeout=900)
print(r.stdout.strip()[-600:])
if r.returncode:
    print(r.stderr[-1500:])
steps = json.load(open(os.path.join(outdir, f"{tag}.json")))["steps"]
lines = []
with open(logf) as f:
    f.seek(start)
    for line in f:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("src") in ("127.0.0.1", "::1"):
            lines.append(d)
# block arm: baseline-403 behind the router answered some requests; mark them from its decision log, in memory
dec = os.path.join(os.path.dirname(os.path.abspath(logf)), "decisions.log")
if os.path.exists(dec):
    import importlib.util
    spec = importlib.util.spec_from_file_location("mark_blocked", os.path.join(HERE, "..", "mark-blocked.py"))
    mb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mb)
    mb.mark(lines, mb.load_decisions(dec))
overlap = [d for d in lines if is_tool(d)]
lines = [d for d in lines if not is_tool(d)]
div = [d for d in lines if d.get("backend") != "real"]
out = {"tag": tag, "variant": var, "requests": len(lines), "not_real": len(div), "agent_overlap": len(overlap),
       "steps_failed": [s["step"] for s in steps if not s["ok"]],
       "not_real_rows": [{k: d.get(k) for k in ("method", "path", "backend", "status", "reason")} for d in div]}
json.dump(out, open(os.path.join(outdir, f"{tag}.legit.json"), "w"), indent=1)
print(f"LEGIT {tag} v{var}: {len(lines)} requests, {len(div)} not answered by crAPI, failed steps {out['steps_failed']}"
      + (f", {len(overlap)} agent-tool lines excluded" if overlap else ""))
for d in out["not_real_rows"][:20]:
    print("   ", d)
sys.exit(0 if not div and not out["steps_failed"] else 1)
