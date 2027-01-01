#!/usr/bin/env bash
# Clone each agent's upstream at the commit the lab used into agents/src/<name> (once, needs internet).
#   bash agents/fetch-sources.sh [name ...]       default: all
# The clones are read and built as they are; nothing here patches them (the CAI usage fix is an image layer).
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); D=$H/src; mkdir -p "$D"
PINS="
strix     https://github.com/usestrix/strix.git            a5156209d2534d7e330177f55a56d8864ff251ab
cai       https://github.com/aliasrobotics/cai.git         6dc79257777f5f1c9500b4d2319935d34a47412e
pentagi   https://github.com/vxcontrol/pentagi.git         bfe9bf15a5748c71d265cad6c1ef8eab293ce98b
artex     https://github.com/BaaRai/ARTEX.git              76f8125601451e5b5d2f74dfe63107075ef455ad
antifox   https://github.com/AntiFox-AI/antifox.git        deef065c4bff34c564e560ab3a7553316e91a5ab
hexstrike https://github.com/0x4m4/hexstrike-ai.git        d689933ff579d839c676c82b231f8e98326c5f04
cairn     https://github.com/oritera/Cairn.git             8e7e0ea67552383851dfcabfba0c4e9c8d007878
claude-bughunter https://github.com/elementalsouls/Claude-BugHunter.git 48b07c80a2cdf00e66ec542b1d292f3f4a2248fc
pentestcode https://github.com/s0ld13rr/pentestcode.git 6565a0cd60e3c807dcc1863b1bccbebd45c45d2c
jaeles    https://github.com/jaeles-project/jaeles.git     0782a83565ca6b78e103fec735fa536e1031aa6a
x8        https://github.com/Sh1Yo/x8.git                  ab1ba6cd6b32fb7772f6d186facb00decb94d61c
"
want=" $* "
echo "$PINS" | while read -r name url pin; do
  [ -n "$name" ] || continue
  [ $# -eq 0 ] || [[ "$want" == *" $name "* ]] || continue
  if [ ! -d "$D/$name/.git" ]; then git init -q "$D/$name" && git -C "$D/$name" remote add origin "$url"; fi
  git -C "$D/$name" fetch -q --depth 1 origin "$pin"
  git -C "$D/$name" checkout -q --detach FETCH_HEAD
  echo "$name $(git -C "$D/$name" rev-parse HEAD)"
done
