#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: bash fetch-native.sh [--git] [latest|vX.Y.Z] [NEW_DIRECTORY]\n'
}

repo=https://github.com/RexLee0929/PosteEmailManager
mode=archive
if [[ ${1:-} == --git ]]; then
    mode=git
    shift
fi
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
if (( $# > 2 )); then usage >&2; exit 2; fi
fetch=(curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --retry 2 --connect-timeout 15 --max-time 180)
tag=${1:-latest}
if [[ $tag == latest ]]; then
    url=$("${fetch[@]}" -o /dev/null -w '%{url_effective}' "$repo/releases/latest")
    tag=${url#"$repo/releases/tag/"}
fi
if [[ ! $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then usage >&2; exit 2; fi
name=PosteEmailManager-${tag#v}
dest=${2:-$name}
if [[ -e $dest || -L $dest ]]; then
    printf 'Destination already exists: %s\n' "$dest" >&2
    exit 1
fi
parent=$(dirname -- "$dest")
mkdir -p -- "$parent"
tmp=$(mktemp -d -- "$parent/.pem-download.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
if [[ $mode == git ]]; then
    git clone --depth 1 --single-branch --branch "$tag" "$repo.git" "$tmp/tree"
    git -C "$tmp/tree" rev-parse --verify "refs/tags/$tag^{commit}" >/dev/null
    git -C "$tmp/tree" switch --detach "refs/tags/$tag"
else
    base=$repo/releases/download/$tag
    file=$name-native.tar.gz
    "${fetch[@]}" "$base/SHA256SUMS" -o "$tmp/SHA256SUMS"
    "${fetch[@]}" "$base/$file" -o "$tmp/$file"
    sum=$(awk -v file="$file" '$2==file {print $1}' "$tmp/SHA256SUMS")
    if [[ ! $sum =~ ^[0-9a-f]{64}$ ]]; then printf 'Invalid checksum entry\n' >&2; exit 1; fi
    (cd -- "$tmp" && printf '%s  %s\n' "$sum" "$file" | sha256sum -c -)
    mkdir -- "$tmp/tree"
    tar --extract --gzip --file="$tmp/$file" --directory="$tmp/tree" --strip-components=1 --no-same-owner --no-same-permissions
fi
for item in src/app.py src/pem_collector.py src/static/index.html requirements.txt LICENSE; do
    test -f "$tmp/tree/$item" || { printf 'Missing file: %s\n' "$item" >&2; exit 1; }
done
mv -Tn -- "$tmp/tree" "$dest"
test ! -d "$tmp/tree" || { printf 'Destination already exists: %s\n' "$dest" >&2; exit 1; }
printf 'PosteEmailManager %s: %s\n' "$tag" "$dest"
