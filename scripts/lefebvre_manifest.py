#!/usr/bin/env python3
"""
Write or check the frozen case manifest of the robust preset "lefebvre".

    python3 scripts/lefebvre_manifest.py --idol-instances DIR [--sources DIR] [--check]

--idol-instances is a copy of idol-instances (https://henrilefebvre.com/idol-instances)
and --sources the checkouts of benchmarks/robust/lefebvre/fetch_sources.sh.
Every case records the checksums of the idol-instances files idol_cl reads
and of the raw file the authors' codes read. With --sources, the raw MKP
files must be those of the authors' MKP code (mkp/data/uncorrelated); the
raw FLP files are those of the public data repository (see the README of
the collection).

Without --check the manifest is (re)written: this freezes the cohort and must
only be done deliberately. With --check every listed file is verified against
its checksum and the exit status is nonzero on any mismatch.
"""

import argparse
import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analysis import lefebvre  # noqa: E402

MANIFEST = Path(__file__).resolve().parent.parent / "benchmarks/robust/lefebvre/manifest.csv"


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def authors_raw_file(case, sources):
    if case["problem"] != "mkp" or not sources:
        return None
    return Path(sources) / "adjustbale_multiple_knapsack/mkp/data/uncorrelated" / (case["instance"] + ".txt")


def write_manifest(idol_instances, sources, manifest):
    rows = []
    smoke = set(lefebvre.SMOKE_INSTANCES)
    for case in lefebvre.discover_cases(idol_instances):
        row = dict(case, smoke="yes" if lefebvre.instance_id(case) in smoke else "")
        for column, path in lefebvre.input_files(case, idol_instances).items():
            row[column] = sha256(path)
        theirs = authors_raw_file(case, sources)
        if theirs is not None and sha256(theirs) != row["sha256_raw"]:
            sys.exit("ERROR: %s differs from the authors' %s" % (lefebvre.raw_file(case, idol_instances), theirs))
        rows.append(row)
    with open(manifest, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=lefebvre.MANIFEST_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("Wrote %d cases to %s" % (len(rows), manifest))


def check_manifest(idol_instances, sources, manifest):
    failures = 0
    rows = lefebvre.read_manifest(manifest)
    for row in rows:
        files = lefebvre.input_files(row, idol_instances)
        theirs = authors_raw_file(row, sources)
        if theirs is not None:
            files["sha256_raw (authors' copy)"] = theirs
        for column, path in files.items():
            if not path.is_file():
                print("MISSING  %s  %s" % (row["case_id"], path))
                failures += 1
            elif sha256(path) != row[column.split(" ")[0]]:
                print("CHANGED  %s  %s" % (row["case_id"], path))
                failures += 1
    print("%d cases, %d problem(s)" % (len(rows), failures))
    return failures == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--idol-instances", required=True)
    parser.add_argument("--sources", default="", help="required to write; optional with --check")
    parser.add_argument("--manifest", default=str(MANIFEST))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        sys.exit(0 if check_manifest(args.idol_instances, args.sources, args.manifest) else 1)
    if not args.sources:
        parser.error("--sources is required to write the manifest")
    write_manifest(args.idol_instances, args.sources, args.manifest)


if __name__ == "__main__":
    main()
