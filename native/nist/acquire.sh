#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p .runtime/nist/downloads .runtime/nist/sources
fetch_tar() {
    local name="$1" repo="$2" commit="$3" expected="$4"
    local target=".runtime/nist/downloads/$name-$commit.tar.gz"
    if [[ ! -f "$target" ]]; then
        curl --fail --location --retry 3 --connect-timeout 20 --max-time 180 "https://codeload.github.com/$repo/tar.gz/$commit" -o "$target"
    fi
    [[ "$(sha256sum "$target" | cut -d ' ' -f 1)" == "$expected" ]] || { echo "Official archive SHA256 mismatch: $target" >&2; exit 1; }
    mkdir -p ".runtime/nist/sources/$name"
    tar -xzf "$target" --strip-components=1 -C ".runtime/nist/sources/$name"
    sha256sum "$target"
}
fetch_tar dilithium pq-crystals/dilithium d35ba3fe5449bee3e6d43e1f296c3ca818bd36be 670a290d188382f9d4030479786e8feac6efc085c9bfd15cc8f6a49b4bbe54b9
fetch_tar kyber pq-crystals/kyber 3edd5af5991927164edd4aacebfcbee00b8064e7 b89cb8cecdd42c9c33c041121ba897e1bdba43375dc4522479468044be5489b4
fetch_tar sphincsplus sphincs/sphincsplus 129b72c80e122a22a61f71b5d2b042770890ccee b301faa7a42ef538323a732929d49341b1cbd8375f643f7d98ca32cd6efacc32
falcon=.runtime/nist/downloads/Falcon-impl-20211101.zip
if [[ ! -f "$falcon" ]]; then
    curl --fail --location --retry 3 --connect-timeout 20 --max-time 180 https://falcon-sign.info/Falcon-impl-20211101.zip -o "$falcon"
fi
[[ "$(sha256sum "$falcon" | cut -d ' ' -f 1)" == "d9f982bd825b9903b57b686d6d26018dac173a1dff09f224cc39302f9d85a595" ]] || { echo "Official Falcon SHA256 mismatch" >&2; exit 1; }
unzip -qo "$falcon" -d .runtime/nist/sources/falcon
sha256sum "$falcon"
