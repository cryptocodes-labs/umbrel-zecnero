#!/usr/bin/env bash
# Herkomstcontrole: bouwen wij dezelfde commit als de ontwikkelaar zelf heeft
# uitgebracht en ondertekend?
#
#   1. de release-sleutel moet precies de vastgelegde vingerafdruk hebben;
#   2. de handtekening onder SHA256SUMS moet met die sleutel kloppen;
#   3. BUILD-INFO.txt moet de hash hebben die in SHA256SUMS staat;
#   4. BUILD-INFO.txt moet elke commit noemen die de Dockerfile bouwt
#      (XMRIG_REF, ZECNEROD_REF, BRIDGE_REF: wat erin staat).
#
# Dit bewijst alleen waar de broncode vandaan komt. Het zegt niets over of die
# code te vertrouwen is. Er wordt hier niets gebouwd of gestart.
set -euo pipefail

FINGERPRINT="FFFC8AC02BF7B4B450B43B1F653209A344E75767"
RELEASE_URL="https://downloads.zecnero.org/mainnet-v1.0.0"
KEY_URL="https://zecnero.org/zecnero.asc"
DOCKERFILE="${1:?gebruik: herkomst.sh pad/naar/Dockerfile}"

# Welke vaste commits bouwt deze Dockerfile, en hoe heten ze in BUILD-INFO.txt?
declare -A LABEL=([XMRIG_REF]="xmrig-zecnero" [ZECNEROD_REF]="zecnerod" [BRIDGE_REF]="zecnero-bridge")
declare -A REFS=()
for key in "${!LABEL[@]}"; do
  ref="$(sed -n "s/^ARG ${key}=\([0-9a-f]\{40\}\)\$/\1/p" "$DOCKERFILE")"
  [ -n "$ref" ] && REFS[$key]="$ref"
done
[ "${#REFS[@]}" -gt 0 ] || { echo "FOUT: geen vaste commit (XMRIG_REF, ZECNEROD_REF of BRIDGE_REF) in $DOCKERFILE"; exit 1; }
# Een ARG ..._REF zonder volledige commit telt als fout: dan bouwen we iets anders dan we controleren.
if grep -E '^ARG [A-Z]+_REF=' "$DOCKERFILE" | grep -vqE '^ARG (XMRIG|ZECNEROD|BRIDGE)_REF=[0-9a-f]{40}$'; then
  echo "FOUT: een ARG ..._REF in $DOCKERFILE is geen volledige, bekende commit"; exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export GNUPGHOME="$WORK/gnupg"
mkdir -m 700 "$GNUPGHOME"
cd "$WORK"

for f in SHA256SUMS SHA256SUMS.asc BUILD-INFO.txt; do
  curl -sSfL --proto '=https' --max-time 60 --max-filesize 1000000 -o "$f" "$RELEASE_URL/$f"
done
curl -sSfL --proto '=https' --max-time 60 --max-filesize 100000 -o key.asc "$KEY_URL"

gpg --batch --quiet --import key.asc
# Alleen de vastgelegde sleutel telt, wat er verder ook in het bestand zat.
gpg --batch --status-fd 1 --verify SHA256SUMS.asc SHA256SUMS > status.txt 2> gpg.log || {
  cat gpg.log; echo "FOUT: de handtekening onder SHA256SUMS klopt niet"; exit 1; }
# VALIDSIG eindigt op de vingerafdruk van de hoofdsleutel.
awk -v fp="$FINGERPRINT" '$2 == "VALIDSIG" && $NF == fp { ok = 1 } END { exit !ok }' status.txt || {
  cat status.txt; echo "FOUT: ondertekend met een andere sleutel dan $FINGERPRINT"; exit 1; }
echo "ok  handtekening van $FINGERPRINT onder SHA256SUMS"

grep -E '^[0-9a-f]{64}  BUILD-INFO\.txt$' SHA256SUMS > build-info.sum || {
  echo "FOUT: BUILD-INFO.txt staat niet in SHA256SUMS"; exit 1; }
sha256sum -c build-info.sum
for key in "${!REFS[@]}"; do
  ref="${REFS[$key]}"; name="${LABEL[$key]}"
  grep -Eq "^${name} commit:[[:space:]]+${ref}\$" BUILD-INFO.txt || {
    echo "FOUT: BUILD-INFO.txt noemt voor ${name} niet de commit $ref"; exit 1; }
  echo "ok  de ondertekende release noemt dezelfde commit voor ${name} als de Dockerfile: $ref"
done
