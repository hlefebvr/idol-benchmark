#!/usr/bin/env python3
"""
Collect the raw results of the robust preset "lefebvre" (validation against
Lefebvre, Malaguti and Monaci, 2024) into compact data.

    lefebvre_collect.py --staging staging/robust/lefebvre --results results/robust/lefebvre
                        [--complete <campaign_id> ...]
    lefebvre_collect.py --agreement <local_results dir>

Each campaign of staging/<kind>/<campaign_id>/ (kind: idol or refs) becomes
results/<kind>/<campaign_id>/results.csv, one row per case of the frozen
manifest and method run on it, and a campaign_meta.json without private paths. A case with
no result is "pending" while the campaign may still run and "missing" once it
is complete (all results present, or listed with --complete because no job
of it is left). results/index.json lists the campaigns.

--agreement prints the results of a local smoke run and their contradictions,
and exits nonzero on any contradiction or unsolved case.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analysis import lefebvre  # noqa: E402

MANIFEST = Path(__file__).resolve().parent.parent / "benchmarks/robust/lefebvre/manifest.csv"
COLUMNS = ["case_id", "problem", "method_id", "status", "termination", "native_status",
           "objective", "bound", "time_s", "wall_time_s", "exit_code",
           "nodes", "cuts", "master_solves", "code_version", "host", "notes"]
META_KEYS = ["preset", "type", "campaign_id", "generation_id", "submitted_at", "methods",
             "idol_sha", "idol_tag", "idol_cl_sha256", "author_commits", "patches_sha256", "refs_sha256",
             "manifest_sha256", "benchmark_sha", "versions", "slurm"]


def load_results(campaign_dir):
    """{(case_id, method): raw result} of a campaign or local run directory."""
    results = {}
    for path in sorted(Path(campaign_dir).glob("*/*.json")):
        if path.parent.name in ("logs", "slurm"):
            continue
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if "case_id" in record and "method_id" in record:
            results[(record["case_id"], record["method_id"])] = record
    return results


def compact_row(case, method, record, absent_status):
    row = {"case_id": case["case_id"], "problem": case["problem"], "method_id": method}
    if record is None:
        row.update(status=absent_status, termination=absent_status)
        return row
    if method == "author-bc":
        amend = lefebvre.amend_flp_result if case["problem"] == "flp" else lefebvre.amend_mkp_result
        record = amend(record)
    for key in COLUMNS[3:]:
        if key in record:
            row[key] = record[key]
    for key, value in (record.get("metrics") or {}).items():
        if key in COLUMNS:
            row[key] = value
    return row


def collect_campaign(campaign_dir, out_dir, cases, force_complete):
    meta = json.loads((campaign_dir / "campaign_meta.json").read_text())
    methods = meta["methods"]
    results = load_results(campaign_dir)
    tasks = [(c, m) for c in cases for m in methods if lefebvre.applies(m, c)]
    planned = len(tasks)
    found = sum((c["case_id"], m) in results for c, m in tasks)
    complete = found == planned or meta["campaign_id"] in force_complete
    absent = "missing" if complete else "pending"
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "results.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for case, method in tasks:
            writer.writerow(compact_row(case, method, results.get((case["case_id"], method)), absent))
    public = {k: meta.get(k) for k in META_KEYS}
    public.update(complete=complete, n_planned=planned, n_found=found)
    (out_dir / "campaign_meta.json").write_text(json.dumps(public, indent=2) + "\n")
    return public


def collect(staging, results_root, force_complete):
    cases = lefebvre.read_manifest(MANIFEST)
    index = []
    for kind in ("idol", "refs"):
        for campaign_dir in sorted((staging / kind).glob("*/")):
            if not (campaign_dir / "campaign_meta.json").is_file():
                continue
            meta = collect_campaign(campaign_dir, results_root / kind / campaign_dir.name, cases,
                                    force_complete)
            index.append({k: meta.get(k) for k in ("type", "campaign_id", "idol_sha", "idol_tag",
                                                   "submitted_at", "complete", "n_found",
                                                   "n_planned", "methods")})
            print("  %s/%s: %d/%d results%s" % (kind, meta["campaign_id"], meta["n_found"],
                                               meta["n_planned"], "" if meta["complete"] else " (ongoing)"))
    # Campaigns retained in results/ but no longer in staging stay listed.
    known = {(e["type"], e["campaign_id"]) for e in index}
    for meta_path in sorted(results_root.glob("*/*/campaign_meta.json")):
        meta = json.loads(meta_path.read_text())
        if (meta.get("type"), meta.get("campaign_id")) not in known:
            index.append({k: meta.get(k) for k in ("type", "campaign_id", "idol_sha", "idol_tag",
                                                   "submitted_at", "complete", "n_found",
                                                   "n_planned", "methods")})
    index.sort(key=lambda e: e.get("submitted_at") or "")
    results_root.mkdir(parents=True, exist_ok=True)
    (results_root / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    print("  %d campaign(s) indexed in %s" % (len(index), results_root / "index.json"))


def agreement(run_dir):
    results = load_results(run_dir)
    by_case = {}
    for (case_id, method), record in results.items():
        by_case.setdefault(case_id, {})[method] = record
    ok = True
    for case_id in sorted(by_case):
        print(case_id)
        for method in sorted(by_case[case_id]):
            r = by_case[case_id][method]
            print("  %-18s %-10s objective %-18s bound %-18s time %s" % (
                method, r["status"], r["objective"], r["bound"],
                "%.2fs" % r["time_s"] if r.get("time_s") is not None else "-"))
            ok = ok and lefebvre.is_solved(r)
        for kind, a, b, text in lefebvre.contradictions(by_case[case_id]):
            print("  CONTRADICTION %s: %s" % (kind, text))
            ok = False
    print("agreement: %s" % ("all solved, no contradiction" if ok else "PROBLEMS FOUND"))
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--staging")
    parser.add_argument("--results")
    parser.add_argument("--complete", nargs="*", default=[])
    parser.add_argument("--agreement")
    args = parser.parse_args()
    if args.agreement:
        sys.exit(0 if agreement(args.agreement) else 1)
    if not args.staging or not args.results:
        parser.error("--staging and --results are required")
    collect(Path(args.staging), Path(args.results), set(args.complete))


if __name__ == "__main__":
    main()
