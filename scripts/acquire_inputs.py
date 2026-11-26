#!/usr/bin/env python3
"""
Download and prepare Striplib LP and decomposition files for the locked manifest.

Downloads each LP (.lp.gz) and DEC file from striplib.or.rwth-aachen.de,
decompresses LP files, renames everything to <instance_id>.lp / <instance_id>.dec,
and places them in the instances directory expected by acquire_instances.py.

Also writes sha256 checksums back into manifest.csv on success.

Usage:
    python3 scripts/acquire_inputs.py \\
        [--manifest benchmarks/milp/striplib/manifest.csv] \\
        [--out-dir  benchmarks/milp/striplib/instances/] \\
        [--session-cookie <sessionid>]   # Django session cookie (web login)
        [--ldap-user <username>]         # RWTH LDAP username for file downloads
        [--ldap-pass <password>]         # RWTH LDAP password

Authentication:
    File downloads require LDAP HTTP Basic Auth (RWTH credentials).
    Decomposition metadata API requires the Django session cookie (web login).

    Option A — provide LDAP credentials directly:
        --ldap-user <username> --ldap-pass <password>

    Option B — set environment variables (avoids shell history):
        export STRIPLIB_USER=username STRIPLIB_PASS=password
        python3 scripts/acquire_inputs.py

After running, verify with:
    python3 scripts/acquire_instances.py --check
"""

import argparse
import csv
import gzip
import hashlib
import os
import sys
import time
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Install requests: pip install requests")

API_BASE = "https://striplib.or.rwth-aachen.de"
FILES_BASE = f"{API_BASE}/files"      # nginx-protected, needs LDAP Basic Auth
REQUEST_DELAY = 0.3                   # seconds between requests — be polite


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _get(session: "requests.Session", url: str, timeout: int = 60,
         auth=None) -> "requests.Response":
    r = session.get(url, timeout=timeout, stream=True, auth=auth)
    r.raise_for_status()
    return r


def download_to(session: "requests.Session", url: str, dest: Path,
                auth: "tuple | None" = None) -> bool:
    """Stream url to dest. Returns True on success, False on error."""
    try:
        r = _get(session, url, auth=auth)
        content_type = r.headers.get("content-type", "")
        # Reject HTML responses (login redirect)
        if "text/html" in content_type:
            print(f"  ERROR: got HTML from {url} — authentication likely required",
                  file=sys.stderr)
            r.close()
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as f:
            for chunk in r.iter_content(65536):
                f.write(chunk)
        time.sleep(REQUEST_DELAY)
        return dest.stat().st_size > 0
    except requests.RequestException as e:
        print(f"  ERROR: {url}: {e}", file=sys.stderr)
        return False


def decompress_gz(gz_path: Path, out_path: Path) -> None:
    """Decompress a .gz file to out_path."""
    with gzip.open(gz_path, "rb") as src, open(out_path, "wb") as dst:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            dst.write(chunk)


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--manifest",       default="benchmarks/milp/striplib/manifest.csv")
    p.add_argument("--out-dir",        default="benchmarks/milp/striplib/instances/")
    p.add_argument("--session-cookie", default="",
                   help="Striplib Django sessionid cookie (for DEC API access)")
    p.add_argument("--ldap-user",      default="",
                   help="RWTH LDAP username for file downloads (or set STRIPLIB_USER)")
    p.add_argument("--ldap-pass",      default="",
                   help="RWTH LDAP password (or set STRIPLIB_PASS)")
    p.add_argument("--skip-existing",  action="store_true", default=True,
                   help="Skip instances whose .lp and .dec already exist (default: on)")
    p.add_argument("--force",          action="store_true",
                   help="Re-download all files even if present")
    args = p.parse_args()

    manifest_path = Path(args.manifest)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = list(csv.DictReader(open(manifest_path)))
    n = len(rows)
    print(f"Manifest: {n} instances  →  {out_dir}")

    ldap_user = args.ldap_user or os.environ.get("STRIPLIB_USER", "")
    ldap_pass = args.ldap_pass or os.environ.get("STRIPLIB_PASS", "")
    ldap_auth = (ldap_user, ldap_pass) if ldap_user else None

    if not ldap_auth:
        print("WARNING: no LDAP credentials — LP file downloads will fail (401).",
              file=sys.stderr)
        print("  Use --ldap-user / --ldap-pass or set STRIPLIB_USER / STRIPLIB_PASS.",
              file=sys.stderr)

    session = requests.Session()
    session.headers["User-Agent"] = "idol-benchmark/1.0 (scientific benchmarking)"
    if args.session_cookie:
        session.cookies.set("sessionid", args.session_cookie,
                            domain="striplib.or.rwth-aachen.de")

    n_lp_ok = 0
    n_dec_ok = 0
    n_lp_fail = 0
    n_dec_fail = 0

    for i, row in enumerate(rows):
        iid     = row["instance_id"]
        lp_dest = out_dir / f"{iid}.lp"
        dec_dest = out_dir / f"{iid}.dec"

        skip_lp  = lp_dest.exists() and not args.force
        skip_dec = dec_dest.exists() and not args.force

        if skip_lp and skip_dec:
            n_lp_ok += 1
            n_dec_ok += 1
            if (i + 1) % 20 == 0:
                print(f"  [{i+1}/{n}] skipping {iid} (both present)")
            continue

        print(f"[{i+1}/{n}] {iid}")

        # ── LP file (served under /files/ with LDAP Basic Auth) ──────────────
        if not skip_lp:
            lp_path_rel = row.get("lp_file", "")
            if not lp_path_rel:
                print(f"  WARN: no lp_file in manifest for {iid}", file=sys.stderr)
                n_lp_fail += 1
            else:
                lp_url = f"{FILES_BASE}/{lp_path_rel}"
                tmp_gz = out_dir / f"{iid}.lp.gz.tmp"
                ok = download_to(session, lp_url, tmp_gz, auth=ldap_auth)
                if ok:
                    # Decompress .lp.gz → .lp
                    try:
                        decompress_gz(tmp_gz, lp_dest)
                        tmp_gz.unlink(missing_ok=True)
                        sha = sha256_file(lp_dest)
                        row["sha256_lp"] = sha
                        print(f"  LP  OK  ({lp_dest.stat().st_size} B)  sha={sha[:12]}…")
                        n_lp_ok += 1
                    except Exception as e:
                        print(f"  ERROR decompressing LP for {iid}: {e}", file=sys.stderr)
                        tmp_gz.unlink(missing_ok=True)
                        n_lp_fail += 1
                else:
                    tmp_gz.unlink(missing_ok=True)
                    n_lp_fail += 1
        else:
            if not row.get("sha256_lp"):
                row["sha256_lp"] = sha256_file(lp_dest)
            n_lp_ok += 1

        # ── DEC file ──────────────────────────────────────────────────────────
        if not skip_dec:
            dec_uuid = row.get("decomp_uuid", "")
            if not dec_uuid:
                print(f"  WARN: no decomp_uuid in manifest for {iid}", file=sys.stderr)
                n_dec_fail += 1
            else:
                dec_url = f"{API_BASE}/api/decompositions/{dec_uuid}/download/"
                tmp_dec = out_dir / f"{iid}.dec.tmp"
                ok = download_to(session, dec_url, tmp_dec)
                if ok:
                    tmp_dec.rename(dec_dest)
                    sha = sha256_file(dec_dest)
                    row["sha256_dec"] = sha
                    print(f"  DEC OK  ({dec_dest.stat().st_size} B)  sha={sha[:12]}…")
                    n_dec_ok += 1
                else:
                    tmp_dec.unlink(missing_ok=True)
                    n_dec_fail += 1
        else:
            if not row.get("sha256_dec"):
                row["sha256_dec"] = sha256_file(dec_dest)
            n_dec_ok += 1

    # Update manifest.csv with checksums
    fieldnames = list(rows[0].keys())
    with open(manifest_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    print()
    print(f"LP  files : {n_lp_ok}/{n} OK, {n_lp_fail} failed")
    print(f"DEC files : {n_dec_ok}/{n} OK, {n_dec_fail} failed")
    if n_lp_fail or n_dec_fail:
        print()
        print("Some files failed — check auth (--session-cookie) and retry.",
              file=sys.stderr)
        sys.exit(1)
    else:
        print()
        print(f"All {n} instances ready.  Run:")
        print(f"  python3 scripts/acquire_instances.py --check")


if __name__ == "__main__":
    main()
