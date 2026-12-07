#!/usr/bin/env bash
# Gendan MFKN-data gemt med scripts/gem_data.sh --dump: Neo4j-dump (graf, Tekstafsnit, embeddings, praksis)
# og data/raw fra GitHub Release "$MFKN_DATA_TAG" (default data-latest). LLM-analyserne (data/llm) ligger i git.
#
#   bash scripts/hent_data.sh        # kræver installeret Neo4j (fx via scripts/cloud_setup.sh); OVERSKRIVER grafen
set -euo pipefail
cd "$(dirname "$0")/.."

REPO="${MFKN_GH_REPO:-MikkelAJ92/MFKN}"
TAG="${MFKN_DATA_TAG:-data-latest}"
NEO4J_HOME="${NEO4J_HOME:-$(ls -d neo4j-community-*/ 2>/dev/null | head -1)}"
NEO4J_HOME="${NEO4J_HOME%/}"
url="https://github.com/$REPO/releases/download/$TAG"
[ -x "$NEO4J_HOME/bin/neo4j-admin" ] || { echo "Neo4j ikke fundet (sæt NEO4J_HOME)"; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
echo "== Henter $url/neo4j.dump"
curl -fSL --retry 3 -o "$tmp/neo4j.dump" "$url/neo4j.dump" || { echo "Ingen data-release på $url"; exit 1; }

"$NEO4J_HOME/bin/neo4j" stop >/dev/null 2>&1 || true
"$NEO4J_HOME/bin/neo4j-admin" database load neo4j --from-path="$tmp" --overwrite-destination
"$NEO4J_HOME/bin/neo4j" start

if [ ! -d data/raw ] && curl -fsSL --retry 3 -o "$tmp/raw.tar.gz" "$url/raw.tar.gz"; then
  mkdir -p data && tar xzf "$tmp/raw.tar.gz" -C data
  echo "== data/raw gendannet ($(ls data/raw | wc -l) filer)"
fi
echo "== Neo4j gendannet fra $TAG"
