#!/usr/bin/env bash
# Gem MFKN-data, så en ny (cloud-)session ikke skal betale for LLM-analyser eller regne embeddings igen.
#
#   bash scripts/gem_data.sh          # commit + push data/llm (LLM-analyser, gennemgang) til nuværende branch
#   bash scripts/gem_data.sh --dump   # + Neo4j-dump (graf, Tekstafsnit, embeddings, praksis) og data/raw
#                                     #   på branchen "$MFKN_DUMP_BRANCH" (default data-dump)
#
# Gendan med scripts/hent_data.sh (kaldes automatisk af scripts/cloud_setup.sh).
# --dump stopper Neo4j kortvarigt (Community kan kun dumpe en stoppet database).
set -euo pipefail
cd "$(dirname "$0")/.."

DUMP_BRANCH="${MFKN_DUMP_BRANCH:-data-dump}"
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
  for i in 1 2 3 4; do
    git push -q -u origin "$branch" && break
    [ "$i" = 4 ] && { echo "push af $branch fejlede"; exit 1; }; sleep $((2 ** i))
  done
  echo "== data/llm pushet til origin/$branch"
fi

[ "${1:-}" = "--dump" ] || exit 0

# 2. Neo4j-dump + rådata → branchen $DUMP_BRANCH (stykker á 45 MB; GitHub afviser filer > 100 MB).
#    Branchen erstattes hver gang af én commit uden historik, så repoet ikke vokser med gamle dumps.
[ -x "$NEO4J_HOME/bin/neo4j-admin" ] || { echo "Neo4j ikke fundet (sæt NEO4J_HOME)"; exit 1; }
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
echo "== Dumper Neo4j ($NEO4J_HOME)"
"$NEO4J_HOME/bin/neo4j" stop
"$NEO4J_HOME/bin/neo4j-admin" database dump neo4j --to-path="$out" --overwrite-destination \
  || { "$NEO4J_HOME/bin/neo4j" start; exit 1; }
"$NEO4J_HOME/bin/neo4j" start

repo="$out/repo"; mkdir -p "$repo"
split -b 45m -d -a 3 "$out/neo4j.dump" "$repo/neo4j.dump.part-"
[ -d data/raw ] && tar czf - -C data raw | split -b 45m -d -a 3 - "$repo/raw.tar.gz.part-"
{ echo "Gemt $(date -u +%FT%TZ) fra $(git rev-parse --short HEAD) ($branch)"
  "$NEO4J_HOME/bin/neo4j" version
  ( cd "$repo" && sha256sum *.part-* ); } > "$repo/MANIFEST.txt"
du -sh "$repo"

remote="$(git remote get-url origin)"
git -C "$repo" init -q -b "$DUMP_BRANCH"
first=1
# push i bidder (~135 MB pr. push), så en enkelt pakke ikke bliver for stor for proxy/GitHub
for grp in $(cd "$repo" && ls *.part-* | xargs -n 3 | tr ' ' ','); do
  ( cd "$repo" && git add ${grp//,/ } )
  [ -n "$first" ] && git -C "$repo" add MANIFEST.txt
  git -C "$repo" -c user.name="${GIT_AUTHOR_NAME:-mfkn-data}" -c user.email="${GIT_AUTHOR_EMAIL:-mfkn-data@users.noreply.github.com}" \
    commit -q -m "MFKN-data: Neo4j-dump og rådata ($(date -u +%F)) – gendan med scripts/hent_data.sh" \
    ${MFKN_COMMIT_TRAILER:+-m "$MFKN_COMMIT_TRAILER"}
  for i in 1 2 3 4; do
    git -C "$repo" push -q ${first:+--force} "$remote" "HEAD:refs/heads/$DUMP_BRANCH" && break
    [ "$i" = 4 ] && { echo "push fejlede"; exit 1; }; sleep $((2 ** i))
  done
  first=
done
echo "== Klar: Neo4j-dump og rådata på origin/$DUMP_BRANCH"
