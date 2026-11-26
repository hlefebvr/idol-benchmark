#!/usr/bin/env python3
"""
Extract and rename Striplib instance files from a downloaded zip archive.

Reads manifest.csv to find the expected LP path and decomposition name for each
instance, locates the files inside the zip (which uses Striplib's own directory
tree), decompresses LP files (.lp.gz → .lp), and places everything in:

    benchmarks/milp/striplib/instances/<instance_id>.lp
    benchmarks/milp/striplib/instances/<instance_id>.dec

Writes sha256 checksums back into manifest.csv.

Usage:
    python3 scripts/extract_instances.py <path/to/striplib.zip>
    python3 scripts/extract_instances.py <path/to/striplib.zip> --out-dir <dir>

After running, verify with:
    python3 scripts/acquire_instances.py --check
"""

import argparse
import csv
import gzip
import hashlib
import sys
import zipfile
from pathlib import Path, PurePosixPath

MANIFEST = Path("benchmarks/milp/striplib/manifest.csv")
INSTANCES_DIR = Path("benchmarks/milp/striplib/instances")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_in_zip(zf: zipfile.ZipFile, target: str) -> str | None:
    """
    Find the first entry in the zip whose path ends with `target`.
    Returns the full zip entry name or None.
    """
    for name in zf.namelist():
        if name.endswith(target) or PurePosixPath(name).name == PurePosixPath(target).name:
            return name
    return None


def find_dec_in_zip(zf: zipfile.ZipFile, decomp_name: str, decomp_uuid: str) -> str | None:
    """Find a .dec file by decomp_name, falling back to UUID search."""
    # Try exact name match first
    for name in zf.namelist():
        if PurePosixPath(name).name == decomp_name:
            return name
    # Try UUID substring
    for name in zf.namelist():
        if decomp_uuid and decomp_uuid in name:
            return name
    return None


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("zipfile", help="Path to the downloaded Striplib zip archive")
    p.add_argument("--out-dir",    default=str(INSTANCES_DIR))
    p.add_argument("--manifest",   default=str(MANIFEST))
    p.add_argument("--force",      action="store_true",
                   help="Re-extract even if destination files already exist")
    p.add_argument("--list-zip",   action="store_true",
                   help="List first 40 entries in the zip and exit (for debugging)")
    args = p.parse_args()

    zip_path = Path(args.zipfile)
    if not zip_path.exists():
        sys.exit(f"ERROR: zip file not found: {zip_path}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.manifest)

    with zipfile.ZipFile(zip_path) as zf:

        if args.list_zip:
            names = zf.namelist()
            print(f"Zip contains {len(names)} entries. First 40:")
            for n in names[:40]:
                print(f"  {n}")
            return

        rows = list(csv.DictReader(open(manifest_path)))
        n = len(rows)
        print(f"Manifest: {n} instances")
        print(f"Zip:      {zip_path} ({len(zf.namelist())} entries)")
        print(f"Out dir:  {out_dir}")
        print()

        n_lp_ok = n_dec_ok = n_lp_fail = n_dec_fail = 0

        for i, row in enumerate(rows):
            iid       = row["instance_id"]
            lp_dest   = out_dir / f"{iid}.lp"
            dec_dest  = out_dir / f"{iid}.dec"

            print(f"[{i+1}/{n}] {iid}")

            # ── LP file ───────────────────────────────────────────────────────
            if lp_dest.exists() and not args.force:
                if not row.get("sha256_lp"):
                    row["sha256_lp"] = sha256_file(lp_dest)
                n_lp_ok += 1
            else:
                lp_path_rel = row.get("lp_file", "")   # e.g. instances/clp/.../chen1.lp.gz
                # Try matching the full relative path, then just the filename
                lp_gz_name = lp_path_rel.rstrip("/")
                entry = find_in_zip(zf, lp_gz_name) or find_in_zip(zf, Path(lp_gz_name).name)

                # Also try without .gz suffix (some zips decompress before packing)
                if entry is None:
                    entry = find_in_zip(zf, lp_gz_name.removesuffix(".gz"))

                if entry is None:
                    print(f"  MISS LP  (not in zip: {Path(lp_gz_name).name})")
                    n_lp_fail += 1
                else:
                    data = zf.read(entry)
                    # Decompress if .gz
                    if entry.endswith(".gz"):
                        data = gzip.decompress(data)
                    lp_dest.write_bytes(data)
                    row["sha256_lp"] = sha256_file(lp_dest)
                    print(f"  LP  OK   {lp_dest.stat().st_size:>8} B  ← {entry}")
                    n_lp_ok += 1

            # ── DEC file ──────────────────────────────────────────────────────
            if dec_dest.exists() and not args.force:
                if not row.get("sha256_dec"):
                    row["sha256_dec"] = sha256_file(dec_dest)
                n_dec_ok += 1
            else:
                decomp_name = row.get("decomp_name", "")
                decomp_uuid = row.get("decomp_uuid", "")
                entry = find_dec_in_zip(zf, decomp_name, decomp_uuid)

                if entry is None:
                    print(f"  MISS DEC (not in zip: {decomp_name})")
                    n_dec_fail += 1
                else:
                    data = zf.read(entry)
                    dec_dest.write_bytes(data)
                    row["sha256_dec"] = sha256_file(dec_dest)
                    print(f"  DEC OK   {dec_dest.stat().st_size:>8} B  ← {entry}")
                    n_dec_ok += 1

    # Update manifest checksums
    fieldnames = list(rows[0].keys())
    with open(manifest_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    print()
    print(f"LP  files : {n_lp_ok}/{n} OK, {n_lp_fail} not found in zip")
    print(f"DEC files : {n_dec_ok}/{n} OK, {n_dec_fail} not found in zip")

    if n_lp_fail or n_dec_fail:
        print()
        print("Tip: run with --list-zip to inspect the zip structure,", file=sys.stderr)
        print("     then check whether the zip contains those families.", file=sys.stderr)
        sys.exit(1)
    else:
        print()
        print(f"All {n} instances extracted.  Run:")
        print(f"  python3 scripts/acquire_instances.py --check")


if __name__ == "__main__":
    main()
