#!/usr/bin/env bash
# Genopbyg MFKN-grafen i en frisk Linux-/cloud-session (ingen Docker):
#   Neo4j 5.26 (tarball) → pip install → scrape/extract/load → embed (Tekstafsnit).
# Idempotent: springer trin over der allerede er gjort. Kør fra repo-roden:
#   bash scripts/cloud_setup.sh
# Tager ca. 30-45 min (mest embed) – eller få minutter, hvis scripts/hent_data.sh finder et gemt dump (branchen data-dump).
# Log: neo4j-community-*/logs/, data/.
set -euo pipefail
cd "$(dirname "$0")/.."

NEO4J_VERSION=5.26.21
NEO4J_HOME="neo4j-community-${NEO4J_VERSION}"
export NEO4J_URI="${NEO4J_URI:-bolt://localhost:7687}" NEO4J_USER="${NEO4J_USER:-neo4j}" \
       NEO4J_PASSWORD="${NEO4J_PASSWORD:-mfknmfkn}" NEO4J_DATABASE="${NEO4J_DATABASE:-neo4j}"

command -v java >/dev/null || { echo "Java 17/21 mangler (apt-get install -y openjdk-21-jre-headless)"; exit 1; }

# 1. Neo4j
if [ ! -d "$NEO4J_HOME" ]; then
  echo "== Henter Neo4j ${NEO4J_VERSION}"
  curl -fsSL "https://dist.neo4j.org/neo4j-community-${NEO4J_VERSION}-unix.tar.gz" | tar xz
  "$NEO4J_HOME/bin/neo4j-admin" dbms set-initial-password "$NEO4J_PASSWORD"
  # mere hukommelse til load/embed
  cat >> "$NEO4J_HOME/conf/neo4j.conf" <<'EOF'
server.memory.heap.initial_size=1g
server.memory.heap.max_size=2g
server.memory.pagecache.size=1g
EOF
fi
if ! "$NEO4J_HOME/bin/neo4j" status >/dev/null 2>&1; then
  echo "== Starter Neo4j"
  "$NEO4J_HOME/bin/neo4j" start
fi
for i in $(seq 1 60); do
  (exec 3<>/dev/tcp/127.0.0.1/7687) 2>/dev/null && break
  sleep 2
done

# 2. Python-pakke i .venv
if [ ! -x .venv/bin/mfkn-graph ]; then
  echo "== pip install (.venv)"
  python3 -m venv .venv
  .venv/bin/pip install -q -e '.[dev]'
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# 3. Data + graf
n=$(python - <<'EOF'
from neo4j import GraphDatabase
import os
d = GraphDatabase.driver(os.environ["NEO4J_URI"], auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]))
with d.session(database=os.environ["NEO4J_DATABASE"]) as s:
    print(s.run("MATCH (a:Afgoerelse) RETURN count(a) AS n").single()["n"])
d.close()
EOF
)
if [ "$n" -lt 3000 ] && [ -z "${MFKN_SPRING_HENT_OVER:-}" ] && bash scripts/hent_data.sh; then
  # Gemt graf (inkl. embeddings og praksis) fra scripts/gem_data.sh --dump (branchen data-dump): spar load/embed
  for i in $(seq 1 60); do
    (exec 3<>/dev/tcp/127.0.0.1/7687) 2>/dev/null && break
    sleep 2
  done
  mfkn-graph scrape   # inkrementelt: kun afgørelser nyere end dumpet
  mfkn-graph extract
  echo "== Gendannet fra data-dump. Nye afgørelser loades med: mfkn-graph load --keep"
elif [ "$n" -lt 3000 ]; then
  echo "== scrape → extract → load (grafen har $n afgørelser)"
  mfkn-graph scrape
  mfkn-graph extract
  mfkn-graph load
else
  echo "== Grafen har allerede $n afgørelser – springer load over"
fi

# 4. Tekstafsnit + embeddings (inkrementelt: kun afgørelser uden Tekstafsnit)
echo "== embed"
mfkn-graph embed

mfkn-graph stats | head -20
echo "== Klar. Neo4j: $NEO4J_URI ($NEO4J_USER/$NEO4J_PASSWORD)"
