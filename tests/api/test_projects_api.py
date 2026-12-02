# SPDX-License-Identifier: AGPL-3.0-or-later
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from spectracut.db.models import Project
from spectracut.db.session import get_engine


def test_workspace_crud(client: TestClient) -> None:
    listed = client.get("/api/projects").json()
    assert [p["slug"] for p in listed] == ["default"]
    created = client.post(
        "/api/projects",
        json={"name": "Indian Spearhead Division", "voice_guide": "dry, factual"},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["slug"] == "indian-spearhead-division"
    assert body["voice_guide"] == "dry, factual"
    assert client.get(f"/api/projects/{body['id']}").json()["name"] == "Indian Spearhead Division"
    patched = client.patch(f"/api/projects/{body['id']}", json={"audience": "gamers"})
    assert patched.status_code == 200
    assert (
        patched.json()["audience"] == "gamers" and patched.json()["voice_guide"] == "dry, factual"
    )
    assert [p["id"] for p in client.get("/api/projects").json()][-1] == body["id"]


def test_workspace_slugs_are_unique(client: TestClient) -> None:
    slugs = [client.post("/api/projects", json={"name": "Same"}).json()["slug"] for _ in range(3)]
    assert slugs == ["same", "same-2", "same-3"]


def test_missing_workspace_is_404(client: TestClient) -> None:
    assert client.get("/api/projects/999").status_code == 404
    assert client.patch("/api/projects/999", json={"name": "x"}).status_code == 404
    assert client.get("/api/projects/999/videos").status_code == 404
    assert client.post("/api/projects/999/videos", json={"title": "x"}).status_code == 404


def test_empty_name_is_422(client: TestClient) -> None:
    assert client.post("/api/projects", json={"name": ""}).status_code == 422


def test_create_then_list_videos(client: TestClient) -> None:
    assert client.get("/api/projects/1/videos").json() == []
    created = client.post(
        "/api/projects/1/videos", json={"title": "My First Video", "format": "vlog"}
    )
    assert created.status_code == 201
    body = created.json()
    assert body["slug"] == "my-first-video"
    assert body["format"] == "vlog"
    assert body["status"] == "draft"
    assert body["project_id"] == 1
    listed = client.get("/api/projects/1/videos").json()
    assert [v["id"] for v in listed] == [body["id"]]
    assert client.get(f"/api/projects/1/videos/{body['id']}").json()["title"] == "My First Video"


def test_new_video_sits_under_its_workspace(client: TestClient) -> None:
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    video = client.post(f"/api/projects/{other}/videos", json={"title": "One"}).json()
    assert video["project_id"] == other
    with Session(get_engine()) as session:
        assert len(session.exec(select(Project)).all()) == 2


def test_video_slugs_are_unique(client: TestClient) -> None:
    slugs = [
        client.post("/api/projects/1/videos", json={"title": "Same"}).json()["slug"]
        for _ in range(3)
    ]
    assert slugs == ["same", "same-2", "same-3"]


def test_missing_video_is_404(client: TestClient) -> None:
    assert client.get("/api/projects/1/videos/999").status_code == 404


def test_bad_format_and_empty_title_are_422(client: TestClient) -> None:
    assert (
        client.post("/api/projects/1/videos", json={"title": "x", "format": "movie"}).status_code
        == 422
    )
    assert client.post("/api/projects/1/videos", json={"title": ""}).status_code == 422


def test_unknown_api_path_is_404_not_spa(client: TestClient) -> None:
    assert client.get("/api/nope").status_code == 404
