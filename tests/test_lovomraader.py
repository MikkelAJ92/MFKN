import json

import httpx

from mfkn_graph import config, lovomraader as lo, scrape as sc

S1 = list(config.LOVOMRAADER)[0]
NY, TOM = "ny-id", "tom-id"


def handler(req: httpx.Request) -> httpx.Response:
    if req.url.path.endswith("/sitesettings"):
        return httpx.Response(200, json={"topics": [
            {"id": S1, "title": config.LOVOMRAADER[S1]}, {"id": NY, "title": "Jordforureningsloven"},
            {"id": TOM, "title": "Dyrlægelov"}]})
    body = json.loads(req.content)
    ids = sorted(c["id"] for c in body["categories"])
    counts = {(S1,): 40, (NY,): 120, (TOM,): 0, tuple(sorted((NY, S1))): 7}
    n = counts.get(tuple(ids), 0)
    pubs = [{"id": "x", "date": "2026-11-30T00:00:00"}][: body["size"]] if n else []
    return httpx.Response(200, json={"totalCount": n, "publications": pubs})


def fetcher():
    return sc.Fetcher(client=httpx.Client(transport=httpx.MockTransport(handler)), min_interval=0, sleep=lambda s: None)


def test_oversigt_antal_og_overlap():
    rows = lo.oversigt(fetcher())
    assert [r["navn"] for r in rows] == ["Jordforureningsloven", config.LOVOMRAADER[S1], "Dyrlægelov"]
    ny = rows[0]
    assert ny["antal"] == 120 and not ny["i_scope"] and ny["nyeste"] == "2026-11-30"
    assert ny["overlap"][config.LOVOMRAADER[S1]] == 7 and ny["overlap_max"] == 7
    assert rows[1]["i_scope"] and "overlap" not in rows[1]
    assert "overlap" not in rows[2] and rows[2]["nyeste"] is None
    md = lo.format_oversigt(rows)
    assert "| Jordforureningsloven |  | 120 | 2026-11-30 |" in md


def test_uden_overlap():
    rows = lo.oversigt(fetcher(), overlap=False)
    assert all("overlap" not in r for r in rows)
