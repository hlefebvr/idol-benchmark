#!/usr/bin/env python3
"""
Download and checksum Striplib LP and decomposition files for the locked manifest.

Usage:
    python3 scripts/acquire_inputs.py \\
        --manifest benchmarks/milp/striplib/manifest.csv \\
        --out-dir data/milp/striplib/ \\
        [--session-cookie <value>]  # if Striplib requires auth

This script:
1. Reads the locked manifest.
2. Downloads each LP file (.lp.gz) and decomposition file (.dec) from Striplib.
3. Verifies downloads are non-empty.
4. Computes SHA-256 checksums.
5. Writes checksums back into manifest.csv (sha256_lp, sha256_dec columns).

Downloaded files are staged under --out-dir and are gitignored.
Run after maintainer approves the manifest (task 02 decision gate).

NOTE on authentication:
  Striplib file downloads may require a session cookie.  Obtain it by logging
  in at https://striplib.or.rwth-aachen.de/login/ in a browser and copying the
  sessionid cookie value.  Pass it via --session-cookie.  Never commit it.
"""

import argparse
import csv
import hashlib
import sys
import time
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Install requests: pip install requests")

API_BASE = "https://striplib.or.rwth-aachen.de"
STRIPLIB_DL_BASE = f"{API_BASE}/api/download/"
REQUEST_DELAY = 0.5


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download_file(session: "requests.Session", url: str, dest: Path) -> bool:
    """Download url to dest. Returns True on success."""
    try:
        resp = session.get(url, timeout=60, stream=True)
        resp.raise_for_status()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(65536):
                f.write(chunk)
        time.sleep(REQUEST_DELAY)
        return dest.stat().st_size > 0
    except requests.RequestException as e:
        print(f"  WARN: {url}: {e}", file=sys.stderr)
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", default="benchmarks/milp/striplib/manifest.csv")
    parser.add_argument("--out-dir", default="data/milp/striplib/")
    parser.add_argument("--session-cookie", default="",
                        help="Striplib sessionid cookie (if auth required)")
    args = parser.parse_args()

    manifest_path = Path(args.manifest)
    out_dir = Path(args.out_dir)

    rows = []
    with open(manifest_path) as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    session = requests.Session()
    if args.session_cookie:
        session.cookies.set("sessionid", args.session_cookie,
                            domain="striplib.or.rwth-aachen.de")

    for i, row in enumerate(rows):
        inst_id = row["instance_id"]
        lp_path_rel = row.get("lp_file", "")
        dec_uuid = row.get("decomp_uuid", "")

        print(f"[{i+1}/{len(rows)}] {inst_id}")

        # Download LP file
        if lp_path_rel:
            lp_url = f"{API_BASE}/{lp_path_rel}"
            lp_local = out_dir / lp_path_rel
            if lp_local.exists():
                print(f"  LP already present")
            else:
                ok = download_file(session, lp_url, lp_local)
                if not ok:
                    print(f"  WARN: LP download failed; trying API download endpoint")
                    # Fallback: use the API download endpoint
                    dl_url = f"{STRIPLIB_DL_BASE}?instance={row['striplib_uuid']}"
                    ok = download_file(session, dl_url, lp_local)
            if lp_local.exists():
                row["sha256_lp"] = sha256_file(lp_local)
                print(f"  LP sha256: {row['sha256_lp'][:16]}...")
            else:
                print(f"  ERROR: LP not downloaded", file=sys.stderr)

        # Download decomposition .dec file
        if dec_uuid:
            dec_url = f"{API_BASE}/api/decompositions/{dec_uuid}/download/"
            dec_name = row.get("decomp_name", f"{dec_uuid}.dec")
            dec_local = out_dir / "decompositions" / dec_name
            if dec_local.exists():
                print(f"  DEC already present")
            else:
                ok = download_file(session, dec_url, dec_local)
                if not ok:
                    # Fallback: construct path from lp_file path
                    if lp_path_rel:
                        dec_path = lp_path_rel.replace(".lp.gz", ".dec").replace(".mps.gz", ".dec")
                        dec_url2 = f"{API_BASE}/{dec_path}"
                        ok = download_file(session, dec_url2, dec_local)
            if dec_local.exists():
                row["sha256_dec"] = sha256_file(dec_local)
                print(f"  DEC sha256: {row['sha256_dec'][:16]}...")
            else:
                print(f"  WARN: DEC not downloaded")

    # Write updated manifest with checksums
    with open(manifest_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    n_lp = sum(1 for r in rows if r.get("sha256_lp"))
    n_dec = sum(1 for r in rows if r.get("sha256_dec"))
    print(f"\nDone. LP checksums: {n_lp}/{len(rows)}, DEC checksums: {n_dec}/{len(rows)}")
    if n_lp < len(rows):
        print("WARNING: Some LP files not downloaded — authentication may be required.",
              file=sys.stderr)
        print("Obtain a session cookie from https://striplib.or.rwth-aachen.de/login/",
              file=sys.stderr)
        print("and re-run with --session-cookie <value>", file=sys.stderr)


if __name__ == "__main__":
    main()
