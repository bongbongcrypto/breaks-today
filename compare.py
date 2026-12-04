#!/usr/bin/env python3
"""Compare downloaded run artifacts across SDK versions.

Usage: python -I compare.py RUNS_DIR [--baseline 11.3.8] [--json]

RUNS_DIR holds one folder per run (any depth) with the `results.jsonl` and
`env.json` that `probe.py run` wrote. Standard library only; it reads the
files as data and never imports the SDK.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROLES = ("flagged", "control")
STATUSES = ("ok", "red", "absent", "grey")


def load_runs(root: str) -> list:
    runs = []
    for folder, _dirs, files in os.walk(root):
        if "results.jsonl" not in files or "env.json" not in files:
            continue
        with open(os.path.join(folder, "env.json"), encoding="utf-8") as fh:
            env = json.load(fh)
        rows = []
        with open(os.path.join(folder, "results.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rows.append(json.loads(line))
        extra = {}
        for name in ("wheel-sha256.txt", "pip-freeze.txt"):
            if name in files:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    extra[name] = fh.read()
        runs.append({"folder": os.path.relpath(folder, root).replace(os.sep, "/"),
                     "env": env, "rows": rows, "extra": extra})
    runs.sort(key=lambda r: r["env"].get("started") or "")
    return runs


def bad_at_b(row: dict):
    raw = row.get("raw") or {}
    return raw.get("bad_count") if raw.get("status") == "ok" else None


def describe(run: dict) -> dict:
    env, rows = run["env"], run["rows"]
    counts = {role: {s: 0 for s in STATUSES} for role in ROLES}
    other = {}
    for row in rows:
        status = row.get("status")
        if status in STATUSES and row.get("role") in ROLES:
            counts[row["role"]][status] += 1
        else:
            other[f"{row.get('role')}:{status}"] = other.get(f"{row.get('role')}:{status}", 0) + 1
    reds, greys = {}, {}
    for row in rows:
        if row.get("status") == "red":
            key = (row.get("exc_type"), row.get("sdk_frame"), row.get("raise_frame"), row.get("stage"), row["role"])
            reds[key] = reds.get(key, 0) + 1
        elif row.get("status") == "grey":
            key = (row.get("grey_reason"), row.get("stage"), row.get("exc_type"), (row.get("message") or "")[:200])
            greys[key] = greys.get(key, 0) + 1
    blocks = {}
    for row in rows:
        if row.get("block") is not None:
            lo, hi = blocks.get(row["network"], (row["block"], row["block"]))
            blocks[row["network"]] = (min(lo, row["block"]), max(hi, row["block"]))
    flagged = [r for r in rows if r.get("role") == "flagged"]
    controls = [r for r in rows if r.get("role") == "control"]
    rendered = []
    for row in rows:
        for item in row.get("sdk_rendered_bad") or []:
            rendered.append({"network": row["network"], "netuid": row["netuid"], **item})
    freeze = run["extra"].get("pip-freeze.txt", "")
    return {
        "folder": run["folder"],
        "version": (env.get("dist_versions") or {}).get("bittensor"),
        "run_id": (env.get("runner") or {}).get("GITHUB_RUN_ID"),
        "commit": (env.get("runner") or {}).get("GITHUB_SHA"),
        "python": env.get("python"),
        "dist_versions": env.get("dist_versions"),
        "api": env.get("api"),
        "started": env.get("started"),
        "finished": env.get("finished"),
        "targets_sha256": env.get("targets_sha256"),
        "files_match_expected": env.get("files_match_expected"),
        "wheel_sha256": run["extra"].get("wheel-sha256.txt", "").split(" ")[0] or None,
        "pip_freeze_lines": len([ln for ln in freeze.splitlines() if ln.strip()]) or None,
        "networks": [{k: n.get(k) for k in ("network", "endpoint", "spec_version", "head_at_start",
                                           "connect_error", "spec_version_error") if n.get(k) is not None}
                     for n in env.get("networks", [])],
        "rows": len(rows),
        "counts": counts,
        "other_status": other,
        "reds": [{"n": n, "exc_type": k[0], "sdk_frame": k[1], "raise_frame": k[2], "stage": k[3], "role": k[4]}
                 for k, n in sorted(reds.items(), key=lambda kv: -kv[1])],
        "greys": [{"n": n, "grey_reason": k[0], "stage": k[1], "exc_type": k[2], "message": k[3]}
                  for k, n in sorted(greys.items(), key=lambda kv: -kv[1])],
        "retried_cells": sum(1 for r in rows if r.get("retries")),
        "block_range": {net: {"min": lo, "max": hi} for net, (lo, hi) in sorted(blocks.items())},
        "flagged_with_bad_axon_at_B": sum(1 for r in flagged if (bad_at_b(r) or 0) > 0),
        "flagged_raw_unknown": [r["netuid"] for r in flagged if bad_at_b(r) is None],
        "flagged_bad_axons_total": sum(bad_at_b(r) or 0 for r in flagged),
        "flagged_neurons_total": sum((r.get("raw") or {}).get("neurons") or 0 for r in flagged),
        "controls_with_bad_axon_at_B": sum(1 for r in controls if (bad_at_b(r) or 0) > 0),
        "raw_errors": [{"network": r["network"], "netuid": r["netuid"], **{k: (r.get("raw") or {}).get(k)
                                                                             for k in ("status", "kind", "exc_type", "message")}}
                       for r in rows if (r.get("raw") or {}).get("status") not in ("ok",)],
        "sdk_rendered_examples": rendered[:6],
        "sdk_rendered_total": len(rendered),
        "sdk_rendered_same_ip_type_as_raw": sum(1 for x in rendered if x.get("sdk_ip_type") == x.get("raw_ip_type")),
        "sdk_rendered_ipv6_text": sum(1 for x in rendered if ":" in str(x.get("sdk_ip") or "")),
    }


def differences(base: dict, other: dict) -> list:
    index = {(r["network"], r["netuid"]): r for r in base["rows"]}
    out = []
    for row in other["rows"]:
        ref = index.get((row["network"], row["netuid"]))
        if ref is None:
            out.append({"network": row["network"], "netuid": row["netuid"], "role": row["role"],
                        "baseline": None, "this": row.get("status")})
        elif ref.get("status") != row.get("status"):
            out.append({"network": row["network"], "netuid": row["netuid"], "role": row["role"],
                        "baseline": ref.get("status"), "this": row.get("status"),
                        "baseline_bad_at_B": bad_at_b(ref), "this_bad_at_B": bad_at_b(row),
                        "baseline_block": ref.get("block"), "this_block": row.get("block")})
    seen = {(r["network"], r["netuid"]) for r in other["rows"]}
    for key, ref in index.items():
        if key not in seen:
            out.append({"network": key[0], "netuid": key[1], "role": ref["role"],
                        "baseline": ref.get("status"), "this": None})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs_dir")
    ap.add_argument("--baseline", default="11.3.8")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    runs = load_runs(args.runs_dir)
    if not runs:
        print("no run folders with results.jsonl and env.json", file=sys.stderr)
        return 1
    base = None
    for run in runs:  # the latest baseline run wins
        if (run["env"].get("dist_versions") or {}).get("bittensor") == args.baseline:
            base = run
    report = []
    for run in runs:
        item = describe(run)
        if base is not None and run is not base:
            item["baseline_run_id"] = (base["env"].get("runner") or {}).get("GITHUB_RUN_ID")
            item["differs_from_baseline"] = differences(base, run)
        report.append(item)
    if args.json:
        json.dump(report, sys.stdout, indent=1)
        print()
        return 0
    for item in report:
        print(f"== bittensor {item['version']}  run {item['run_id']}  commit {str(item['commit'])[:7]}  "
              f"python {item['python']}  ({item['folder']})")
        print(f"   call: {item['api']}  rows: {item['rows']}  started {item['started']}  finished {item['finished']}")
        print(f"   wheel sha256: {item['wheel_sha256']}  targets sha256: {item['targets_sha256']}")
        print(f"   installed: {item['dist_versions']}")
        for net in item["networks"]:
            print(f"   network: {net}")
        for role in ROLES:
            print(f"   {role:8}", "  ".join(f"{s} {item['counts'][role][s]}" for s in STATUSES))
        if item["other_status"]:
            print(f"   other statuses: {item['other_status']}")
        print(f"   block range: {item['block_range']}  cells retried after a grey: {item['retried_cells']}")
        print(f"   raw at B: {item['flagged_with_bad_axon_at_B']} flagged subnets hold an out-of-range IPv4 axon "
              f"({item['flagged_bad_axons_total']} axons on {item['flagged_neurons_total']} neurons); "
              f"controls with one: {item['controls_with_bad_axon_at_B']}; raw unknown: {item['flagged_raw_unknown']}")
        for red in item["reds"]:
            print(f"   red x{red['n']} ({red['role']}, stage {red['stage']}): {red['exc_type']} | first SDK frame "
                  f"{red['sdk_frame']} | raised at {red['raise_frame']}")
        for grey in item["greys"]:
            print(f"   grey x{grey['n']}: {grey['grey_reason']} at {grey['stage']}: {grey['exc_type']}: {grey['message']}")
        for err in item["raw_errors"]:
            print(f"   raw check not ok: {err}")
        if item["sdk_rendered_total"]:
            print(f"   SDK values for out-of-range axons: {item['sdk_rendered_total']} recorded, "
                  f"{item['sdk_rendered_ipv6_text']} as IPv6 text, "
                  f"{item['sdk_rendered_same_ip_type_as_raw']} keep the raw ip_type")
            for example in item["sdk_rendered_examples"][:3]:
                print(f"     {example}")
        if "differs_from_baseline" in item:
            diffs = item["differs_from_baseline"]
            print(f"   cells differing from {args.baseline} run {item['baseline_run_id']}: {len(diffs)}")
            groups = {}
            for d in diffs:
                key = (d["role"], d["baseline"], d["this"])
                groups.setdefault(key, []).append(f"{d['network']}/{d['netuid']}")
            for (role, was, now), cells in sorted(groups.items(), key=lambda kv: str(kv[0])):
                print(f"     {role}: {was} -> {now}: {len(cells)} cells: {', '.join(cells)}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
