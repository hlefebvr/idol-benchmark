#!/usr/bin/env python3
"""
Write or check the frozen case manifest of the robust preset "flambard".

    python3 scripts/flambard_manifest.py --idol-instances DIR [--author-code DIR] [--check]

--idol-instances is a copy of https://henrilefebvre.com/idol-instances and
--author-code a checkout of the authors' repository at the pinned commit.
Without --check the manifest is (re)written: this freezes the cohort and
must only be done deliberately. With --check every listed file is verified
against its checksum and the exit status is nonzero on any mismatch.
"""

import argparse
import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analysis import flambard  # noqa: E402

MANIFEST = Path(__file__).resolve().parent.parent / "benchmarks/robust/flambard/manifest.csv"


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def case_files(case, idol_instances, author_code):
    files = flambard.input_files(case, idol_instances)
    if author_code:
        files["sha256_author_data"] = Path(author_code) / "data" / case["author_data"]
    return files


def write_manifest(idol_instances, author_code, manifest):
    rows = []
    for case in flambard.discover_cases(idol_instances):
        row = dict(case, smoke="yes" if case["case_id"] in flambard.SMOKE_CASES else "")
        row["sha256_dual_bounds"] = ""
        for column, path in case_files(case, idol_instances, author_code).items():
            row[column] = sha256(path)
        rows.append(row)
    with open(manifest, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=flambard.MANIFEST_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("Wrote %d cases to %s" % (len(rows), manifest))


def check_manifest(idol_instances, author_code, manifest):
    failures = 0
    rows = flambard.read_manifest(manifest)
    for row in rows:
        for column, path in case_files(row, idol_instances, author_code).items():
            if not path.is_file():
                print("MISSING  %s  %s" % (row["case_id"], path))
                failures += 1
            elif sha256(path) != row[column]:
                print("CHANGED  %s  %s" % (row["case_id"], path))
                failures += 1
    print("%d cases, %d problem(s)" % (len(rows), failures))
    return failures == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--idol-instances", required=True)
    parser.add_argument("--author-code", default="",
                        help="required to write; optional with --check (skips the authors' data)")
    parser.add_argument("--manifest", default=str(MANIFEST))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        sys.exit(0 if check_manifest(args.idol_instances, args.author_code, args.manifest) else 1)
    if not args.author_code:
        parser.error("--author-code is required to write the manifest")
    write_manifest(args.idol_instances, args.author_code, args.manifest)


if __name__ == "__main__":
    main()
