"""Hent den seneste Neo4j-dump af MFKN-grafen fra branchen data-dump og saml den til én fil, klar til import i
Neo4j Desktop (Windows/macOS/Linux; kræver kun git og Python).

    python scripts/hent_dump.py                 # -> dump\\neo4j.dump
    python scripts/hent_dump.py --ud C:\\temp    # anden mappe

Dumpen indeholder hele grafen: afgørelser, tekstafsnit med embeddings, analyser, retsspørgsmål, praksislinjer med
kvalitetskontrol og principielle afgørelser. Den ligger i stykker á 45 MB (GitHub afviser filer over 100 MB);
scriptet tjekker stykkerne mod MANIFEST.txt, før de samles.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROD = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ud", type=Path, default=ROD / "dump", help="mappe til neo4j.dump (standard: dump/ i repoet)")
    ap.add_argument("--branch", default="data-dump")
    a = ap.parse_args()

    remote = subprocess.run(["git", "-C", str(ROD), "remote", "get-url", "origin"], capture_output=True, text=True,
                            check=True).stdout.strip()
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "d"
        print(f"Henter {a.branch} (ca. 300-400 MB) ...")
        r = subprocess.run(["git", "clone", "-q", "--depth", "1", "--single-branch", "--branch", a.branch, remote,
                            str(d)])
        if r.returncode:
            print(f"Kunne ikke hente branchen {a.branch}.", file=sys.stderr)
            return 1
        manifest = (d / "MANIFEST.txt").read_text(encoding="utf-8").splitlines()
        print(manifest[0])
        forventet = {ln.split()[1]: ln.split()[0] for ln in manifest if ".part-" in ln}
        dele = sorted(p for p in d.glob("neo4j.dump.part-*"))
        if not dele:
            print("Ingen dump-stykker på branchen.", file=sys.stderr)
            return 1
        for p in dele:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            if forventet.get(p.name) != h:
                print(f"Kontrolsum passer ikke for {p.name}; prøv igen.", file=sys.stderr)
                return 1
        a.ud.mkdir(parents=True, exist_ok=True)
        ud = a.ud / "neo4j.dump"
        with ud.open("wb") as f:
            for p in dele:
                with p.open("rb") as g:
                    shutil.copyfileobj(g, f)
    print(f"Klar: {ud} ({ud.stat().st_size / 1e6:.0f} MB)")
    print("Importér i Neo4j Desktop: åbn projektet -> 'Add' -> 'File' -> vælg neo4j.dump -> '...' ved filen ->\n"
          "'Import dump into existing DBMS' (eller 'Create new DBMS from dump'). Se docs/MCP_SETUP.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
