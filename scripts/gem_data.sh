#!/usr/bin/env bash
# Gem MFKN-data, så en ny (cloud-)session ikke skal betale for LLM-analyser eller regne embeddings igen.
#
#   bash scripts/gem_data.sh          # commit + push data/llm (LLM-analyser, gennemgang) til nuværende branch
#   bash scripts/gem_data.sh --dump   # + Neo4j-dump (graf, Tekstafsnit, embeddings, praksis) og data/raw
#                                     #   som filer på GitHub Release "$MFKN_DATA_TAG" (default data-latest)
#
# Gendan med scripts/hent_data.sh (kaldes automatisk af scripts/cloud_setup.sh).
# --dump stopper Neo4j kortvarigt (Community kan kun dumpe en stoppet database).
set -euo pipefail
cd "$(dirname "$0")/.."

REPO="${MFKN_GH_REPO:-MikkelAJ92/MFKN}"
TAG="${MFKN_DATA_TAG:-data-latest}"
NEO4J_HOME="${NEO4J_HOME:-$(ls -d neo4j-community-*/ 2>/dev/null | head -1)}"
NEO4J_HOME="${NEO4J_HOME%/}"
branch="$(git branch --show-current)"

# 1. LLM-analyser → git (små JSON-filer; det er dem der koster penge)
if [ -d data/llm ]; then
  git add data/llm
  if ! git diff --cached --quiet -- data/llm; then
    n=$(find data/llm/analyse -name '*.json' 2>/dev/null | wc -l)
    printf 'Praksisdata: %s analyser (%s)\n%s' "$n" "$(date -u +%F)" "${MFKN_COMMIT_TRAILER:+
$MFKN_COMMIT_TRAILER}" | git commit -q -F - -- data/llm
  fi
  for i in 1 2 3 4; do git push -q -u origin "$branch" && break; sleep $((2 ** i)); done
  echo "== data/llm pushet til origin/$branch"
fi

[ "${1:-}" = "--dump" ] || exit 0

# 2. Neo4j-dump + rådata → GitHub Release
[ -x "$NEO4J_HOME/bin/neo4j-admin" ] || { echo "Neo4j ikke fundet (sæt NEO4J_HOME)"; exit 1; }
out="$(mktemp -d)"
echo "== Dumper Neo4j ($NEO4J_HOME)"
"$NEO4J_HOME/bin/neo4j" stop
trap '"$NEO4J_HOME/bin/neo4j" start >/dev/null' EXIT
"$NEO4J_HOME/bin/neo4j-admin" database dump neo4j --to-path="$out" --overwrite-destination
"$NEO4J_HOME/bin/neo4j" start
trap - EXIT
[ -d data/raw ] && tar czf "$out/raw.tar.gz" -C data raw
"$NEO4J_HOME/bin/neo4j" version > "$out/neo4j-version.txt"
ls -lh "$out"

id=$(gh api "repos/$REPO/releases/tags/$TAG" --jq .id 2>/dev/null) || \
  id=$(gh api -X POST "repos/$REPO/releases" -f tag_name="$TAG" -f name="MFKN-data ($TAG)" -F prerelease=true \
       -f body="Neo4j-dump og rådata til MFKN-grafen. Gendan med: bash scripts/hent_data.sh" --jq .id)
for f in "$out"/*; do
  name="$(basename "$f")"
  old=$(gh api "repos/$REPO/releases/$id/assets" --jq ".[] | select(.name==\"$name\") | .id")
  [ -n "$old" ] && gh api -X DELETE "repos/$REPO/releases/assets/$old"
  echo "== Uploader $name"
  gh api -X POST "https://uploads.github.com/repos/$REPO/releases/$id/assets?name=$name" \
     -H "Content-Type: application/octet-stream" --input "$f" --jq .browser_download_url
done
rm -rf "$out"
echo "== Klar: https://github.com/$REPO/releases/tag/$TAG"
