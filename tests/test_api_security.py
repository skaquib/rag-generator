import pytest
from fastapi.testclient import TestClient

from rag_generator import api
from rag_generator.config import reset_settings_cache
from rag_generator.knowledge_base import KnowledgeBase
from rag_generator.security import UploadError, safe_filename, staged_uploads, validate_upload
from rag_generator.tenancy import hash_key, resolve_tenant


@pytest.fixture
def client():
    return TestClient(api.app)


def test_safe_filename_blocks_path_traversal():
    assert safe_filename("../../etc/passwd.txt") == "passwd.txt"
    assert safe_filename("..\\..\\windows\\evil.pdf") == "evil.pdf"
    assert safe_filename("rep<o>rt?.md") == "rep_o_rt_.md"
    with pytest.raises(UploadError):
        safe_filename("../..")


def test_validate_upload_limits():
    with pytest.raises(UploadError):
        validate_upload("x.exe", 10)
    with pytest.raises(UploadError):
        validate_upload("x.pdf", 0)
    with pytest.raises(UploadError):
        validate_upload("x.pdf", 10**10)
    assert validate_upload("ok.PDF", 100) == "ok.PDF"


def test_staged_uploads_cleans_up():
    with staged_uploads([("a.txt", b"hello"), ("a.txt", b"world")]) as (paths, names):
        assert len({p for p in paths}) == 2  # same name doesn't overwrite
        assert set(names.values()) == {"a.txt"}
        tmp = paths[0].parent
    assert not tmp.exists()


def test_kb_name_cannot_escape_data_dir(tmp_path):
    kb = KnowledgeBase("../../outside")
    assert kb.dir.parent.parent.resolve() == (tmp_path / "rag_data").resolve()
    assert kb.dir.parent.name == "default"  # tenant directory sits between data root and kb


def test_legacy_single_key_auth(monkeypatch):
    assert resolve_tenant(None) == "default"  # no key configured -> open for local development
    monkeypatch.setenv("RAG_API_KEY", "s3cret")
    reset_settings_cache()
    assert resolve_tenant(None) is None
    assert resolve_tenant("wrong") is None
    assert resolve_tenant("s3cret") == "default"


def test_per_tenant_hashed_keys(monkeypatch):
    import json

    monkeypatch.setenv("RAG_ALLOW_ANONYMOUS", "false")
    monkeypatch.setenv("RAG_TENANT_KEYS", json.dumps({"acme": hash_key("acme-key"), "globex": hash_key("globex-key")}))
    reset_settings_cache()
    assert resolve_tenant("acme-key") == "acme"
    assert resolve_tenant("globex-key") == "globex"
    assert resolve_tenant("other") is None
    assert resolve_tenant(None) is None


def test_tenant_key_config_rejects_plaintext(monkeypatch):
    import json

    import pytest

    monkeypatch.setenv("RAG_TENANT_KEYS", json.dumps({"acme": "plain-text-key"}))
    reset_settings_cache()
    from rag_generator.config import get_settings

    with pytest.raises(ValueError):
        get_settings().tenant_key_hashes()


def test_api_end_to_end(client, samples):
    files = [("files", (p.name, p.read_bytes(), "text/plain")) for p in (samples / "product_manual").iterdir()]
    r = client.post("/kb/nimbus/documents", files=files)
    assert r.status_code == 201, r.text
    assert r.json()["added"] == ["nimbus_x2_manual.md"]

    r = client.post("/kb/nimbus/ask", json={"question": "What does error E2 mean?"})
    assert r.status_code == 200
    body = r.json()
    assert "fan motor" in body["answer"]
    assert body["sources"][0]["citation"] == "nimbus_x2_manual.md"

    assert client.get("/kb").json()[0]["name"] == "nimbus"
    assert client.delete("/kb/nimbus").status_code == 200
    assert client.post("/kb/nimbus/ask", json={"question": "x"}).status_code == 404


def test_api_rejects_bad_input(client):
    r = client.post("/kb/demo/documents", files=[("files", ("evil.exe", b"MZ", "application/octet-stream"))])
    assert r.status_code == 400
    r = client.post("/kb/demo/ask", json={"question": ""})
    assert r.status_code in (404, 422)
    r = client.post("/kb/!!!/ask", json={"question": "hi"})
    assert r.status_code == 400


def test_api_requires_key_when_configured(client, monkeypatch):
    monkeypatch.setenv("RAG_API_KEY", "s3cret")
    assert client.get("/kb").status_code == 401
    assert client.get("/kb", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert client.get("/health").status_code == 200  # health stays public
