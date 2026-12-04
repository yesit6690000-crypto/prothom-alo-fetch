#!/usr/bin/env python3
"""Probe GetAllpages for all 4 Prothom Alo editions, two rounds ~2 min apart.
REHEARSAL copy of the live VM probe.py (same BASE/UA/EDITIONS, same URLs).
Writes probe_out/probe_probe<N>.json + pages_ed<id>_probe<N>.json (raw lists),
probe_out/summary.json (per-call TTFB + stability verdict) and
probe_out/stable.txt ("true"/"false").
Exit 0 only when the list is STABLE (same count + same PageIds, both rounds)
and non-empty for every edition.
Usage: probe_run.py <DD/MM/YYYY> <outdir>
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "https://epaper.prothomalo.com"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
EDITIONS = [("dhaka", "1"), ("chattogram", "3"), ("sylhet", "2"), ("rajshahi", "22")]


def one_round(edate, rnd, outdir):
    summary = {}
    for name, eid in EDITIONS:
        url = f"{BASE}/Home/GetAllpages?editionid={eid}&editiondate={edate}"
        entry = {"edition": eid, "http": None, "count": 0, "ids": [], "error": None,
                 "ttfb_s": None}
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                entry["http"] = str(r.status)
                entry["ttfb_s"] = round(time.time() - t0, 3)
                data = json.loads(r.read().decode("utf-8"))
            entry["count"] = len(data)
            entry["ids"] = [str(p["PageId"]) for p in data]
            with open(f"{outdir}/pages_ed{eid}_probe{rnd}.json", "w") as f:
                json.dump(data, f, ensure_ascii=False)
        except urllib.error.HTTPError as e:
            entry["http"] = str(e.code)
            entry["error"] = f"HTTP {e.code}"
        except Exception as e:  # noqa: BLE001 - probe must report, not crash
            entry["error"] = f"{type(e).__name__}: {e}"
        summary[name] = entry
        print(f"{name} ed{eid}: http={entry['http']} count={entry['count']} "
              f"ttfb={entry['ttfb_s']} err={entry['error']}", flush=True)
    with open(f"{outdir}/probe_probe{rnd}.json", "w") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    return summary


def main():
    edate, outdir = sys.argv[1], sys.argv[2]
    os.makedirs(outdir, exist_ok=True)
    t_start = time.time()
    print(f"PROBE round 1 {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}", flush=True)
    r1 = one_round(edate, 1, outdir)
    print("PROBE stability wait 120s", flush=True)
    time.sleep(120)
    print(f"PROBE round 2 {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}", flush=True)
    r2 = one_round(edate, 2, outdir)
    stable = True
    reasons = []
    for name, _eid in EDITIONS:
        a, b = r1[name], r2[name]
        if a["error"] or b["error"] or a["count"] == 0 or b["count"] == 0:
            stable = False
            reasons.append(f"{name}: empty/error")
        elif a["count"] != b["count"] or a["ids"] != b["ids"]:
            stable = False
            reasons.append(f"{name}: {a['count']}->{b['count']} pages / ids changed")
    total = round(time.time() - t_start, 1)
    summary = {"date": edate, "stable": stable, "reasons": reasons,
               "total_s": total,
               "counts": {n: (r1[n]["count"], r2[n]["count"]) for n, _ in EDITIONS},
               "ttfb_s": {n: (r1[n]["ttfb_s"], r2[n]["ttfb_s"]) for n, _ in EDITIONS}}
    with open(f"{outdir}/summary.json", "w") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    with open(f"{outdir}/stable.txt", "w") as f:
        f.write("true" if stable else "false")
    print(f"PROBE stable={stable} total_s={total} reasons={reasons}", flush=True)
    return 0 if stable else 2


if __name__ == "__main__":
    sys.exit(main())
