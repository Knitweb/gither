from pathlib import Path

from fastapi.testclient import TestClient

from gither.knowledge import index_python_repository, write_index
from gither.receipts import public_from_private, sign_record
from gither.web import create_app


def test_web_serves_verified_search_and_bundle(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "example.py").write_text("def render_bundle(value):\n    return value\n", encoding="utf-8")
    index = index_python_repository(repo, repo_name="demo", license_name="Apache-2.0")
    path = write_index(index, tmp_path / "index")
    client = TestClient(create_app(path))
    assert client.get("/healthz").json()["index_root"] == index["root"]
    results = client.get("/v1/search", params={"q": "render"}).json()["results"]
    assert len(results) == 1
    atom_id = results[0]["atom"]["atom_id"]
    assert client.get(f"/v1/bundles/{atom_id}/verify").json()["valid"] is True
    assert "Verified code graph" in client.get("/").text
    assert "render_bundle" in client.get("/partials/search", params={"q": "render"}).text

    private = "3".zfill(64)
    public = public_from_private(private)
    challenge = client.post("/v1/auth/challenge", json={"actor_pub": public}).json()
    session = client.post("/v1/auth/verify", json={
        "actor_pub": public, "nonce": challenge["nonce"], "signature": sign_record(private, challenge),
    }).json()
    assert session["actor_pub"] == public


def test_web_serves_method_atoms(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "shapes.py").write_text("class Circle:\n    def grow(self, factor):\n        return factor\n", encoding="utf-8")
    index = index_python_repository(repo, repo_name="demo")
    client = TestClient(create_app(write_index(index, tmp_path / "index")))
    results = client.get("/v1/search", params={"q": "grow"}).json()["results"]
    assert results[0]["atom"]["symbol"] == "Circle.grow"
    atom_id = results[0]["atom"]["atom_id"]
    bundle = client.get(f"/v1/bundles/{atom_id}").json()
    assert {atom["symbol"] for atom in bundle["atoms"]} >= {"Circle", "Circle.grow"}
    assert client.get(f"/v1/bundles/{atom_id}/verify").json()["valid"] is True
    assert "Circle.grow" in client.get(f"/bundles/{atom_id}").text
