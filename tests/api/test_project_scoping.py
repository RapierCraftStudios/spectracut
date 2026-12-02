# SPDX-License-Identifier: AGPL-3.0-or-later
"""No API route returns another project's rows (#448): lists are filtered, by-id reads are 404."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from spectracut.db.models import Publication, Render
from spectracut.db.session import get_engine

SCRIPT = (
    "---\nformat: long\nworking_title: T\n---\n"
    "## beat: hook | intent: grab\nHi there. [broll: desk]\n"
)


@dataclass
class Ws:
    id: int
    video: int
    render: int
    publication: int
    asset: int

    @property
    def base(self) -> str:
        return f"/api/projects/{self.id}"

    @property
    def vbase(self) -> str:
        return f"{self.base}/videos/{self.video}"


def _build(client: TestClient, workspace_id: int, tag: str) -> Ws:
    video = client.post(f"/api/projects/{workspace_id}/videos", json={"title": f"V {tag}"}).json()
    entry = {
        "path": f"D:\\{tag}\\a.mp4",
        "host": f"pc-{tag}",
        "checksum": (tag * 64)[:64],
        "size_bytes": 10,
        "kind": "camera",
        "duration_s": 5.0,
    }
    (asset,) = client.post(
        f"/api/projects/{workspace_id}/assets/manifest", json={"entries": [entry]}
    ).json()
    with Session(get_engine()) as session:
        render = Render(
            project_id=video["id"],
            status="done",
            otio="{}",
            fps_num=30,
            frames=10,
            target_path=f"D:\\{tag}.mp4",
        )
        session.add(render)
        session.commit()
        session.refresh(render)
        pub = Publication(
            project_id=video["id"],
            render_id=render.id or 0,
            payload="{}",
            payload_hash=tag * 64,
        )
        session.add(pub)
        session.commit()
        session.refresh(pub)
        ids = (render.id or 0, pub.id or 0)
    ws = Ws(workspace_id, video["id"], ids[0], ids[1], asset["id"])
    assert client.put(f"{ws.vbase}/script", json={"source": SCRIPT}).status_code == 201
    return ws


@pytest.fixture
def two(client: TestClient) -> tuple[Ws, Ws]:
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    return _build(client, 1, "a"), _build(client, other, "b")


def test_lists_hold_only_the_projects_own_rows(client: TestClient, two: tuple[Ws, Ws]) -> None:
    a, b = two
    for mine, theirs in ((a, b), (b, a)):
        assert [v["id"] for v in client.get(f"{mine.base}/videos").json()] == [mine.video]
        assert [x["id"] for x in client.get(f"{mine.base}/assets").json()] == [mine.asset]
        assert [r["id"] for r in client.get(f"{mine.vbase}/renders").json()] == [mine.render]
        pubs = client.get(f"{mine.base}/publications").json()
        assert [p["id"] for p in pubs] == [mine.publication]
        assert all(p["project_id"] == mine.video for p in pubs)
        assert theirs.video not in [v["id"] for v in client.get(f"{mine.base}/videos").json()]


def test_by_id_reads_across_projects_are_404(client: TestClient, two: tuple[Ws, Ws]) -> None:
    a, b = two
    cross = [
        f"{a.base}/videos/{b.video}",
        f"{a.base}/videos/{b.video}/script",
        f"{a.base}/videos/{b.video}/script/versions",
        f"{a.base}/videos/{b.video}/renders",
        f"{a.base}/videos/{b.video}/renders/{b.render}",
        f"{a.base}/videos/{b.video}/renders/{b.render}/qa",
        f"{a.base}/videos/{b.video}/prompter/marks",
        f"{a.base}/publications/{b.publication}",
        f"{a.base}/publications/{b.publication}/preview",
        f"{a.base}/assets/{b.asset}",
        f"{a.base}/assets/{b.asset}/audio-events",
    ]
    for url in cross:
        assert client.get(url).status_code == 404, url
    # own rows still resolve
    assert client.get(f"{a.base}/videos/{a.video}").status_code == 200
    assert client.get(f"{a.base}/publications/{a.publication}").status_code == 200
    assert client.get(f"{a.base}/assets/{a.asset}").status_code == 200


def test_writes_across_projects_are_404(client: TestClient, two: tuple[Ws, Ws]) -> None:
    a, b = two
    assert (
        client.put(f"{a.base}/videos/{b.video}/script", json={"source": SCRIPT}).status_code == 404
    )
    assert client.post(f"{a.base}/videos/{b.video}/script/lock").status_code == 404
    assert (
        client.post(f"{a.base}/videos/{b.video}/edit", json={"asset_ids": [b.asset]}).status_code
        == 404
    )
    assert (
        client.put(f"{a.base}/publications/{b.publication}", json={"title": "x"}).status_code == 404
    )
    assert client.post(f"{a.base}/publications/{b.publication}/retry").status_code == 404
    body = {"approved_by": "me", "payload_hash": "a" * 64}
    assert (
        client.post(f"{a.base}/publications/{b.publication}/approve", json=body).status_code == 404
    )
    assert client.put(f"{a.base}/assets/{b.asset}/proxy", content=b"x").status_code == 404
    assert (
        client.post(
            f"{a.base}/videos/{b.video}/publish", json={"render_id": b.render, "title": "x"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{a.base}/videos/{a.video}/publish", json={"render_id": b.render, "title": "x"}
        ).status_code
        == 404
    )


def test_edit_refuses_another_projects_asset(client: TestClient, two: tuple[Ws, Ws]) -> None:
    a, b = two
    response = client.post(f"{a.vbase}/edit", json={"asset_ids": [b.asset]})
    assert response.status_code == 404


def test_manifest_cannot_claim_another_projects_file(
    client: TestClient, two: tuple[Ws, Ws]
) -> None:
    a, b = two
    entry = {
        "path": "D:\\b\\a.mp4",
        "host": "pc-b",
        "checksum": "b" * 64,
        "size_bytes": 10,
        "kind": "camera",
        "duration_s": 5.0,
    }
    assert client.post(f"{a.base}/assets/manifest", json={"entries": [entry]}).status_code == 409
    assert [x["id"] for x in client.get(f"{a.base}/assets").json()] == [a.asset]


def test_unknown_workspace_is_404_everywhere(client: TestClient) -> None:
    for url in (
        "/api/projects/999/assets",
        "/api/projects/999/publications",
        "/api/projects/999/videos/1/script",
        "/api/projects/999/videos/1/renders",
    ):
        assert client.get(url).status_code == 404, url


def test_workspace_crud_and_nested_video_routes(client: TestClient) -> None:
    """R1/R2: /api/projects is workspace CRUD; videos and script nest under the workspace."""
    created = client.post("/api/projects", json={"name": "Crud"})
    assert created.status_code == 201
    wid = created.json()["id"]
    assert client.get(f"/api/projects/{wid}").json()["slug"] == "crud"
    assert client.patch(f"/api/projects/{wid}", json={"audience": "x"}).json()["audience"] == "x"
    video = client.post(f"/api/projects/{wid}/videos", json={"title": "Nested"}).json()
    assert video["project_id"] == wid
    put = client.put(f"/api/projects/{wid}/videos/{video['id']}/script", json={"source": SCRIPT})
    assert put.status_code == 201
    assert client.get(f"/api/projects/{wid}/videos/{video['id']}/script").status_code == 200
    # the old un-nested script URL is gone
    assert client.get(f"/api/projects/{video['id']}/script").status_code == 404
