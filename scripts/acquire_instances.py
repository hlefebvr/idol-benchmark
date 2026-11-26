#!/usr/bin/env python3
"""
Instance file verifier for the MILP/Striplib benchmark.

Reads manifest.csv and checks that the expected LP and DEC files are present in
the local instances directory.  Computes SHA256 checksums on first run and writes
them back into manifest.csv.  On subsequent runs, re-verifies checksums.

Usage:
    python3 scripts/acquire_instances.py [--check] [--instances-dir <dir>]

Modes:
    (default): verify present files, compute missing checksums, report summary.
    --check:   exit non-zero if any file is missing or any checksum mismatches.

Expected file layout:
    <instances_dir>/<instance_id>.lp     (LP format, NOT .lp.gz)
    <instances_dir>/<instance_id>.dec    (GCG .dec decomposition)

To obtain the files, download them from https://striplib.or.rwth-aachen.de and
place them here.  Each instance is listed in manifest.csv with its striplib_uuid
and decomp_uuid.  Rename to <instance_id>.lp and <instance_id>.dec respectively.

The lp_file field in the manifest gives the Striplib relative path
(e.g. instances/clp/plain/small/hifi/chen1.lp.gz — decompress to .lp).
"""

import argparse
import csv
import hashlib
import sys
from pathlib import Path

MANIFEST = Path("benchmarks/milp/striplib/manifest.csv")
INSTANCES_DIR = Path("benchmarks/milp/striplib/instances")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true",
                   help="Exit non-zero if any file is missing or checksum fails")
    p.add_argument("--instances-dir", default=str(INSTANCES_DIR))
    args = p.parse_args()

    inst_dir = Path(args.instances_dir)
    inst_dir.mkdir(parents=True, exist_ok=True)

    rows = list(csv.DictReader(MANIFEST.open()))
    fieldnames = list(rows[0].keys()) if rows else []

    missing_lp, missing_dec, bad_sha_lp, bad_sha_dec = [], [], [], []
    updated = False

    for row in rows:
        iid = row["instance_id"]
        lp_path  = inst_dir / f"{iid}.lp"
        dec_path = inst_dir / f"{iid}.dec"

        # ── LP file ───────────────────────────────────────────────────────────
        if not lp_path.exists():
            missing_lp.append(iid)
        else:
            sha = sha256_file(lp_path)
            if not row.get("sha256_lp"):
                row["sha256_lp"] = sha
                updated = True
            elif row["sha256_lp"] != sha:
                bad_sha_lp.append((iid, row["sha256_lp"], sha))

        # ── DEC file ──────────────────────────────────────────────────────────
        if not dec_path.exists():
            missing_dec.append(iid)
        else:
            sha = sha256_file(dec_path)
            if not row.get("sha256_dec"):
                row["sha256_dec"] = sha
                updated = True
            elif row["sha256_dec"] != sha:
                bad_sha_dec.append((iid, row["sha256_dec"], sha))

    n_ok_lp  = len(rows) - len(missing_lp)  - len(bad_sha_lp)
    n_ok_dec = len(rows) - len(missing_dec) - len(bad_sha_dec)
    print(f"Instances:  {len(rows)} in manifest")
    print(f"LP files:   {n_ok_lp}/{len(rows)} OK, "
          f"{len(missing_lp)} missing, {len(bad_sha_lp)} checksum mismatch")
    print(f"DEC files:  {n_ok_dec}/{len(rows)} OK, "
          f"{len(missing_dec)} missing, {len(bad_sha_dec)} checksum mismatch")

    if missing_lp or missing_dec:
        print(f"\nMissing files ({len(missing_lp)+len(missing_dec)} total):")
        for iid in missing_lp:
            print(f"  MISSING LP  {inst_dir}/{iid}.lp")
        for iid in missing_dec:
            print(f"  MISSING DEC {inst_dir}/{iid}.dec")
        print(
            "\nTo obtain files, download from https://striplib.or.rwth-aachen.de/\n"
            "Each row in manifest.csv has 'striplib_uuid' (instance) and\n"
            "'decomp_uuid' (decomposition).  Download and rename:\n"
            "  LP  → <instances_dir>/<instance_id>.lp  (decompress .lp.gz)\n"
            "  DEC → <instances_dir>/<instance_id>.dec\n"
            "Then re-run this script to verify checksums."
        )

    if bad_sha_lp or bad_sha_dec:
        print(f"\nChecksum mismatches ({len(bad_sha_lp)+len(bad_sha_dec)} total):")
        for iid, exp, got in bad_sha_lp:
            print(f"  LP  {iid}: expected {exp[:16]}… got {got[:16]}…")
        for iid, exp, got in bad_sha_dec:
            print(f"  DEC {iid}: expected {exp[:16]}… got {got[:16]}…")

    if updated:
        with MANIFEST.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        n_new = sum(1 for r in rows if r.get("sha256_lp") or r.get("sha256_dec"))
        print(f"\nUpdated manifest.csv with new checksums.")

    n_errors = len(missing_lp) + len(missing_dec) + len(bad_sha_lp) + len(bad_sha_dec)
    if args.check and n_errors:
        sys.exit(1)
    elif n_errors == 0:
        print(f"\nAll {len(rows)} instances verified OK.")


if __name__ == "__main__":
    main()
