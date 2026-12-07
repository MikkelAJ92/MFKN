#!/usr/bin/env bash
# Gendan MFKN-data gemt med scripts/gem_data.sh --dump: Neo4j-dump (graf, Tekstafsnit, embeddings, praksis) og
# data/raw fra branchen "$MFKN_DUMP_BRANCH" (default data-dump). LLM-analyserne (data/llm) ligger i git på praksis-data.
#
#   bash scripts/hent_data.sh        # kræver installeret Neo4j (fx via scripts/cloud_setup.sh); OVERSKRIVER grafen
set -euo pipefail
cd "$(dirname "$0")/.."

DUMP_BRANCH="${MFKN_DUMP_BRANCH:-data-dump}"
NEO4J_HOME="${NEO4J_HOME:-$(ls -d neo4j-community-*/ 2>/dev/null | head -1)}"
NEO4J_HOME="${NEO4J_HOME%/}"
remote="$(git remote get-url origin)"
[ -x "$NEO4J_HOME/bin/neo4j-admin" ] || { echo "Neo4j ikke fundet (sæt NEO4J_HOME)"; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
echo "== Henter origin/$DUMP_BRANCH"
git clone -q --depth 1 --single-branch --branch "$DUMP_BRANCH" "$remote" "$tmp/d" 2>/dev/null \
  || { echo "Ingen gemte data (branchen $DUMP_BRANCH findes ikke)"; exit 1; }
head -1 "$tmp/d/MANIFEST.txt"
( cd "$tmp/d" && grep 'part-' MANIFEST.txt | sha256sum -c --quiet )

mkdir -p "$tmp/dump"
cat "$tmp/d"/neo4j.dump.part-* > "$tmp/dump/neo4j.dump"
"$NEO4J_HOME/bin/neo4j" stop >/dev/null 2>&1 || true
"$NEO4J_HOME/bin/neo4j-admin" database load neo4j --from-path="$tmp/dump" --overwrite-destination
"$NEO4J_HOME/bin/neo4j" start

if [ ! -d data/raw ] && ls "$tmp/d"/raw.tar.gz.part-* >/dev/null 2>&1; then
  mkdir -p data && cat "$tmp/d"/raw.tar.gz.part-* | tar xzf - -C data
  echo "== data/raw gendannet ($(ls data/raw | wc -l) filer)"
fi
echo "== Neo4j gendannet fra origin/$DUMP_BRANCH"
