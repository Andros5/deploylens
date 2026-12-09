#!/usr/bin/env bash
# Load MongoDB's public sample datasets into the lab target for `make eval-external`.
#
# Downloads the archive that Atlas "Load Sample Data" uses (about 400 MB, once, cached)
# and restores only the three databases the evaluation reads. The target is the lab's
# primary container, so run `make up` first. Restoring replaces those databases.
set -euo pipefail

URL="https://atlas-education.s3.amazonaws.com/sampledata.archive"
# The archive measured in docs/evaluation.md. MongoDB may update it; a different hash
# is reported, not refused, so results may differ slightly from the published ones.
SHA256="0410504b739610564c603a96f53380cc6dc67f4a3aea5eaa81cab4978d851c2e"
CACHE="${DEPLOYLENS_CACHE:-$HOME/.cache/deploylens}"
CONTAINER="${DEPLOYLENS_TARGET_CONTAINER:-deploylens-lab-mongo1-1}"
ARCHIVE="$CACHE/sampledata.archive"

mkdir -p "$CACHE"
if [ ! -s "$ARCHIVE" ]; then
  echo "downloading $URL"
  curl -fL --retry 3 -o "$ARCHIVE.part" "$URL"
  mv "$ARCHIVE.part" "$ARCHIVE"
fi
actual=$( (sha256sum "$ARCHIVE" 2>/dev/null || shasum -a 256 "$ARCHIVE") | cut -d' ' -f1)
if [ "$actual" != "$SHA256" ]; then
  echo "warning: archive sha256 is $actual, the published results used $SHA256" >&2
fi

echo "restoring sample_mflix, sample_airbnb, sample_restaurants into $CONTAINER"
docker exec -i "$CONTAINER" mongorestore --quiet --archive --drop \
  --nsInclude='sample_mflix.*' --nsInclude='sample_airbnb.*' \
  --nsInclude='sample_restaurants.*' < "$ARCHIVE"
echo "done"
