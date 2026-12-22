#!/usr/bin/env bash
# fetch_sources.sh <dest>
#
# Runs on the local machine (setup.sh, prepare_local.sh): clones the
# repositories of the reference codes of the preset "lefebvre" at their pinned
# commits (analysis/lefebvre.py, AUTHOR_REPOS and IDOL_2023) into
# <dest>/<repository>, without their Git history. Most are private: the
# clones use the local Git credentials, and the HPC only receives the
# sources. Writes <dest>/COMMITS, one "<repository> <commit>" per line.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../../.." && pwd)"
DEST="$1"
rm -rf "$DEST"
mkdir -p "$DEST"
python3 -c "
import sys; sys.path.insert(0, '$SRC')
from analysis import lefebvre as p
for name, commit in p.AUTHOR_REPOS.items():
    print(name, p.GITHUB % name, commit)
print('idol-67113f72', *p.IDOL_2023)" | while read -r name url commit; do
    git clone --quiet --no-checkout "$url" "$DEST/$name"
    git -C "$DEST/$name" checkout --quiet --detach "$commit"
    [[ "$(git -C "$DEST/$name" rev-parse HEAD)" == "$commit" ]] || { echo "ERROR: $name is not at $commit." >&2; exit 1; }
    rm -rf "$DEST/$name/.git"
    echo "$name $commit" >> "$DEST/COMMITS"
done
echo "Fetched $(wc -l < "$DEST/COMMITS" | tr -d ' ') repositories into $DEST"
