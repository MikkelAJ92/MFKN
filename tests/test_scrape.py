import json

import httpx
import pytest

from mfkn_graph import config, scrape as sc

A, B = list(config.LOVOMRAADER)[:2]


def pub(i):
    return {"id": f"id{i}", "title": f"t{i}", "body": "<p>x</p>", "highlights": ["h"]}


def make_server(data, calls=None, fail_first=0, fail_status=503):
    """data: {lovomraade_id: [pubs]}"""
    state = {"fails": fail_first}

    def handler(req: httpx.Request) -> httpx.Response:
        if state["fails"] > 0:
            state["fails"] -= 1
            if fail_status == "net":
                raise httpx.ConnectError("boom")
            return httpx.Response(fail_status)
        if req.url.path.endswith("/search"):
            body = json.loads(req.content)
            cid = body["categories"][0]["id"]
            if calls is not None:
                calls.append((cid, body["skip"]))
            items = data.get(cid, [])
            page = items[body["skip"]: body["skip"] + body["size"]]
            return httpx.Response(200, json={"totalCount": len(items), "publications": page})
        pid = req.url.path.rsplit("/", 1)[1]
        for items in data.values():
            for p in items:
                if p["id"] == pid:
                    return httpx.Response(200, json=p)
        return httpx.Response(404)

    return handler


def fetcher(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return sc.Fetcher(client=client, min_interval=0, sleep=lambda s: None)


def read(raw, i):
    return json.loads((raw / f"id{i}.json").read_text())


def test_pagination_and_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "PAGE_SIZE", 100)
    calls = []
    data = {A: [pub(i) for i in range(250)]}
    st = sc.scrape(full=True, lovomraader=[A], fetcher=fetcher(make_server(data, calls)), raw_dir=tmp_path)
    assert [c[1] for c in calls] == [0, 100, 200]
    assert st["lovomraader"][A]["nye"] == 250 and st["unikke"] == 250
    assert st["lovomraader"][A]["totalCount"] == 250
    d = read(tmp_path, 7)
    assert "highlights" not in d and d["_lovomraade_ids"] == [A] and "_hentet" in d
    assert not list(tmp_path.glob("*.tmp*"))


def test_dedup_and_merge(tmp_path):
    data = {A: [pub(1), pub(2)], B: [pub(2), pub(3)]}
    st = sc.scrape(full=True, lovomraader=[A, B], fetcher=fetcher(make_server(data)), raw_dir=tmp_path)
    assert st["unikke"] == 3
    assert len(list(tmp_path.glob("*.json"))) == 3
    assert sorted(read(tmp_path, 2)["_lovomraade_ids"]) == sorted([A, B])
    assert read(tmp_path, 1)["_lovomraade_ids"] == [A]


def test_incremental_stops(tmp_path):
    items = [pub(i) for i in range(250)]
    sc.scrape(full=True, lovomraader=[A], fetcher=fetcher(make_server({A: items})), raw_dir=tmp_path)
    calls = []
    new = [pub(1000)] + items
    st = sc.scrape(lovomraader=[A], fetcher=fetcher(make_server({A: new}, calls)), raw_dir=tmp_path)
    # side 1 indeholder ét nyt id -> fortsæt; side 2 kun kendte -> stop
    assert [c[1] for c in calls] == [0, 100]
    assert st["lovomraader"][A]["nye"] == 1
    assert st["lovomraader"][A]["stoppet_inkrementelt"]
    # ingen nye: stopper efter første side
    calls.clear()
    st = sc.scrape(lovomraader=[A], fetcher=fetcher(make_server({A: new}, calls)), raw_dir=tmp_path)
    assert len(calls) == 1 and st["nye"] == 0


def test_incremental_new_lovomraade_not_known(tmp_path):
    data = {A: [pub(1)], B: [pub(1)]}
    sc.scrape(full=True, lovomraader=[A], fetcher=fetcher(make_server(data)), raw_dir=tmp_path)
    calls = []
    sc.scrape(lovomraader=[B], fetcher=fetcher(make_server(data, calls)), raw_dir=tmp_path)
    assert sorted(read(tmp_path, 1)["_lovomraade_ids"]) == sorted([A, B])


def test_limit(tmp_path):
    data = {A: [pub(i) for i in range(50)]}
    st = sc.scrape(full=True, lovomraader=[A], limit=5, fetcher=fetcher(make_server(data)), raw_dir=tmp_path)
    assert st["unikke"] == 5


@pytest.mark.parametrize("status", [503, 429, "net"])
def test_retry_succeeds(tmp_path, status):
    data = {A: [pub(1)]}
    h = make_server(data, fail_first=3, fail_status=status)
    st = sc.scrape(full=True, lovomraader=[A], fetcher=fetcher(h), raw_dir=tmp_path)
    assert st["unikke"] == 1


def test_retry_gives_up():
    h = make_server({A: []}, fail_first=99)
    with pytest.raises(httpx.HTTPStatusError):
        fetcher(h).search(A, 0)


def test_no_retry_on_404():
    n = {"c": 0}

    def h(req):
        n["c"] += 1
        return httpx.Response(404)

    with pytest.raises(httpx.HTTPStatusError):
        fetcher(h).publication("x")
    assert n["c"] == 1


def test_backoff_and_throttle():
    sleeps = []
    h = make_server({A: []}, fail_first=3)
    f = sc.Fetcher(client=httpx.Client(transport=httpx.MockTransport(h)), min_interval=0,
                   sleep=sleeps.append)
    f.search(A, 0)
    assert sleeps == [1.0, 2.0, 4.0]
    t = [0.0]
    sl = []
    f = sc.Fetcher(client=httpx.Client(transport=httpx.MockTransport(make_server({A: []}))),
                   min_interval=1.0, sleep=lambda s: (sl.append(s), t.__setitem__(0, t[0] + s)),
                   clock=lambda: t[0])
    f.search(A, 0)
    f.search(A, 0)
    assert sl == [1.0]


def test_fetch_one():
    d = sc.fetch_one("id5", fetcher=fetcher(make_server({A: [pub(5)]})))
    assert d["id"] == "id5"
