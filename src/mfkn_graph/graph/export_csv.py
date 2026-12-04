"""Eksportér grafen som CSV-filer til `neo4j-admin database import full` (Neo4j 5).

Skriver én fil pr. nodelabel (`nodes_<Label>.csv`) og én pr. relationstype/endepunkter
(`rels_<TYPE>__<Fra>__<Til>.csv`) samt `import_command.txt` med den færdige kommando.

Fuld importkommando (kør med stoppet database; `$CSV` = CSV-mappen, fx data/csv):

    neo4j-admin database import full neo4j --overwrite-destination --multiline-fields=true \\
        --array-delimiter=";" --nodes=$CSV/nodes_Afgoerelse.csv ... --relationships=$CSV/rels_....csv ...

(Den komplette kommando med alle filer står i `import_command.txt`, og `export_csv` returnerer den.)
Constraints/indekser oprettes ikke af importen — kør efterfølgende `schema.cypher`.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable

from .. import config
from ..models import Extraction
from .load_neo4j import NODE_KEYS, NODE_PROPS, REL_PROPS, GraphData, build_graph

ARRAY_DELIM = ";"


def _fmt(v: Any, typ: str) -> str:
    if v is None:
        return ""
    if typ.endswith("[]"):
        return ARRAY_DELIM.join(str(x).replace(ARRAY_DELIM, ",") for x in v)
    if typ == "boolean":
        return "true" if v else "false"
    return str(v)


def _node_header(label: str) -> list[str]:
    key = NODE_KEYS[label]
    cols = []
    for p, t in NODE_PROPS[label]:
        if p == key:
            cols.append(f"{p}:ID({label})")
        else:
            cols.append(p if t == "string" else f"{p}:{t}")
    return cols + [":LABEL"]


def _write(path: Path, header: list[str], rows: Iterable[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def export_graph(g: GraphData, out_dir: Path | str = config.CSV_DIR) -> str:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    node_args: list[str] = []
    rel_args: list[str] = []

    for label, nodes in g.nodes.items():
        if not nodes:
            continue
        props = NODE_PROPS[label]
        fname = f"nodes_{label}.csv"
        _write(
            out / fname,
            _node_header(label),
            ([_fmt(n.get(p), t) for p, t in props] + [label] for n in nodes.values()),
        )
        node_args.append(f"--nodes={out / fname}")

    for (typ, al, bl), d in g.rels.items():
        if not d:
            continue
        props = REL_PROPS[(typ, al, bl)] + [("metode", "string")]
        header = [f":START_ID({al})", f":END_ID({bl})", ":TYPE"] + [
            p if t == "string" else f"{p}:{t}" for p, t in props
        ]
        fname = f"rels_{typ}__{al}__{bl}.csv"
        _write(
            out / fname,
            header,
            ([a, b, typ] + [_fmt(pr.get(p), t) for p, t in props] for (a, b), pr in d.items()),
        )
        rel_args.append(f"--relationships={out / fname}")

    cmd = (
        "neo4j-admin database import full neo4j --overwrite-destination --multiline-fields=true "
        f'--array-delimiter="{ARRAY_DELIM}" ' + " ".join(node_args + rel_args)
    )
    (out / "import_command.txt").write_text(cmd + "\n", encoding="utf-8")
    return cmd


def export_csv(extractions: Iterable[Extraction], out_dir: Path | str = config.CSV_DIR) -> str:
    """Byg grafen af `extractions` og skriv CSV-filer til `out_dir`. Returnerer importkommandoen."""
    return export_graph(build_graph(extractions), out_dir)
