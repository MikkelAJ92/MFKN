"""HTML-body → struktureret ren tekst.

Fælles grundlag for alle extractors. Interface (stabilt):

    doc = parse_body(html)
    doc.tekst       # hele brødteksten uden fodnoter; afsnit adskilt af "\\n\\n"; fodnotemarkører bevaret som "[n]"
    doc.afsnit      # list[Afsnit] i rækkefølge (type: "p" | "h" | "li"), uden fodnoter
    doc.fodnoter    # dict[int, str]  fodnotenummer → fodnotetekst (uden "[n]"-præfiks)
    doc.indledning  # de første afsnit før første overskrift (her står hjemmel, udfald, gebyr, …)
"""
from __future__ import annotations

import html as htmllib
import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser as HTMLParser

_WS = re.compile(r"[ \t   ]+")
_FN_HEAD = re.compile(r"^\s*\[(\d+)\]\s*")
_SOFT = re.compile(r"[­​﻿]")  # blød bindestreg, zero-width


@dataclass
class Afsnit:
    type: str  # "p" | "h" | "li"
    tekst: str
    niveau: int | None = None  # overskriftsniveau for type="h"


@dataclass
class ParsedDoc:
    afsnit: list[Afsnit] = field(default_factory=list)
    fodnoter: dict[int, str] = field(default_factory=dict)

    @property
    def tekst(self) -> str:
        return "\n\n".join(a.tekst for a in self.afsnit)

    @property
    def indledning(self) -> list[str]:
        out: list[str] = []
        for a in self.afsnit:
            if a.type == "h":
                break
            out.append(a.tekst)
        return out


def clean(s: str) -> str:
    s = htmllib.unescape(s)
    s = _SOFT.sub("", s)
    s = _WS.sub(" ", s)
    s = re.sub(r"\s*\n\s*", " ", s)
    return s.strip()


def _strip_word_junk(html: str) -> str:
    # Fjern MS Word betingede kommentarer (<!--[if supportFields]>…<![endif]-->) og andre kommentarer
    html = re.sub(r"<!--\[if.*?<!\[endif\]-->", " ", html, flags=re.S)
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    return html


def parse_body(html: str | None) -> ParsedDoc:
    doc = ParsedDoc()
    if not html:
        return doc
    tree = HTMLParser(_strip_word_junk(html))
    root = tree.body or tree.root
    if root is None:
        return doc

    blocks = root.css("p, h1, h2, h3, h4, h5, h6, li, td")
    seen_text_nodes: set[int] = set()
    for node in blocks:
        # undgå dobbelt tekst når <p> ligger i <li>/<td>
        parent = node.parent
        skip = False
        while parent is not None:
            if parent.tag in ("li", "td", "p") and parent.mem_id in seen_text_nodes:
                skip = True
                break
            parent = parent.parent
        if skip:
            continue
        seen_text_nodes.add(node.mem_id)

        txt = clean(node.text(separator=" "))
        if not txt:
            continue
        # Fodnote: afsnit der starter med anker name="_ftnN" eller "[N]" + kildehenvisning
        a = node.css_first('a[name^="_ftn"]')
        is_fn = a is not None and not (a.attributes.get("name") or "").startswith("_ftnref")
        m = _FN_HEAD.match(txt)
        if is_fn and m:
            n = int(m.group(1))
            doc.fodnoter[n] = txt[m.end():].strip()
            continue
        tag = node.tag
        if tag and tag[0] == "h" and tag[1:].isdigit():
            doc.afsnit.append(Afsnit("h", txt, int(tag[1:])))
        elif tag == "li":
            doc.afsnit.append(Afsnit("li", txt))
        else:
            doc.afsnit.append(Afsnit("p", txt))

    # Fallback: ingen blokelementer (fx ren tekst)
    if not doc.afsnit and not doc.fodnoter:
        txt = clean(root.text(separator=" "))
        if txt:
            doc.afsnit.append(Afsnit("p", txt))
    return doc


def html_to_text(html: str | None) -> str:
    return parse_body(html).tekst
