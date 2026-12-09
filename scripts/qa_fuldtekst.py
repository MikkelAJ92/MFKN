"""Søg i en afgørelses fulde tekst: python scripts/qa_fuldtekst.py UUID [REGEX ...] [--fra N --til M]

Uden regex vises tekstens længde og de første 3.000 tegn. Med regex vises hvert match med 500 tegns kontekst."""
import html
import json
import re
import sys
from pathlib import Path

args = sys.argv[1:]
fra = til = None
if "--fra" in args:
    i = args.index("--fra"); fra = int(args[i + 1]); del args[i:i + 2]
if "--til" in args:
    i = args.index("--til"); til = int(args[i + 1]); del args[i:i + 2]
uuid, pats = args[0], args[1:]
b = json.loads((Path(__file__).resolve().parents[1] / "data" / "raw" / f"{uuid}.json").read_text())["body"]
t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", b)))
print("LÆNGDE", len(t))
if fra is not None or til is not None:
    print(t[fra or 0:til or len(t)])
elif not pats:
    print(t[:3000])
for p in pats:
    for m in re.finditer(p, t, flags=re.I):
        s = max(0, m.start() - 500)
        print(f"--[{p}] @{m.start()}:", t[s:m.end() + 500], "\n")
