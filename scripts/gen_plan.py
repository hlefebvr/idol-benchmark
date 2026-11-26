#!/usr/bin/env python3
"""Generate the planned method-instance matrix from manifest and methods.yaml.

Writes benchmarks/milp/striplib/plan.csv (one row per method×instance).
This is the fixed denominator for all ECDF curves and summary tables.
"""

import csv
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("Install PyYAML: pip install pyyaml")

MANIFEST = Path("benchmarks/milp/striplib/manifest.csv")
METHODS  = Path("benchmarks/milp/striplib/methods.yaml")
PLAN_OUT = Path("benchmarks/milp/striplib/plan.csv")


def main():
    instances = [row["instance_id"]
                 for row in csv.DictReader(MANIFEST.open())]
    methods   = [m["id"] for m in yaml.safe_load(METHODS.read_text())["methods"]]

    rows = [{"instance_id": iid, "method_id": mid}
            for iid in instances for mid in methods]

    with open(PLAN_OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["instance_id", "method_id"])
        w.writeheader()
        w.writerows(rows)

    print(f"Wrote {len(rows)} rows to {PLAN_OUT} "
          f"({len(instances)} instances × {len(methods)} methods)")


if __name__ == "__main__":
    main()
