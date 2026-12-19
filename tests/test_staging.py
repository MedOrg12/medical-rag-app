import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.error import HTTPError

import pytest

from scripts import check_staging


@pytest.mark.parametrize(
    "failure", [None, "admin", "index", "evidence", "generation", "citations", "terms"]
)
def test_staging_checks(monkeypatch, failure):
    questions = []

    def request(path, payload=None):
        if path == "/ready":
            return {"index_exists": failure != "index"}
        if path == "/health":
            if failure == "admin":
                return {}
            raise HTTPError(path, 401, "sign in", {}, None)
        assert path == "/ask" and payload["answer_mode"] == "patient"
        questions.append(payload["question"])
        answer = "sodium and swallowing [1]"
        if failure == "generation":
            answer += " Generation backend was unavailable"
        return {
            "answer": "unrelated" if failure == "terms" else answer,
            "generation_model": "model",
            "citation_validation": {
                "status": "needs_review" if failure == "citations" else "ids_valid"
            },
            "citations": [
                {
                    "source": "guide",
                    "excerpt": "" if failure == "evidence" else "diet and dysphagia",
                }
            ],
        }

    monkeypatch.setattr(check_staging, "request", request)
    if failure:
        with pytest.raises(RuntimeError):
            check_staging.check()
    else:
        check_staging.check()
        assert len(set(questions)) == 2


@pytest.mark.skipif(not shutil.which("docker"), reason="requires Docker Compose")
def test_rendered_staging_isolation():
    root = Path(__file__).resolve().parents[1]

    def config(project, *extra):
        return json.loads(
            subprocess.check_output(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    "/dev/null",
                    "-p",
                    project,
                    "-f",
                    "docker-compose.yml",
                    *extra,
                    "--profile",
                    "*",
                    "config",
                    "--format",
                    "json",
                ],
                cwd=root,
                env=dict(
                    os.environ, QDRANT_DATA_DIR="/mnt/prod", RAG_QDRANT_URL="http://prod:6333"
                ),
            )
        )

    prod = config("medical-rag-app")
    stage = config("medical-rag-staging", "-f", "deploy/compose.staging.yml")
    services = stage["services"]
    app = services["medical-rag"]
    assert app["environment"]["RAG_QDRANT_URL"] == "http://qdrant:6333"
    assert services["qdrant"]["volumes"][0]["type"] == "volume"
    assert app["ports"][0]["host_ip"] == "127.0.0.1"
    assert app["ports"][0]["published"] == "8001"
    assert len(app["ports"]) == 1
    (corpus,) = [mount for mount in app["volumes"] if mount["target"] == "/app/pdfs"]
    assert corpus["source"] == "/opt/medical-rag-staging-corpus"
    assert corpus["read_only"]
    assert any(m["target"] == "/app/.rag" for m in app["volumes"])
    assert prod["services"]["medical-rag"]["ports"][0]["published"] == "8000"
    for name, service in services.items():
        assert service["container_name"] != prod["services"][name]["container_name"]
        if name != "medical-rag":
            assert not service.get("ports")
    for name, volume in stage["volumes"].items():
        if name in prod["volumes"]:
            assert volume["name"] != prod["volumes"][name]["name"]


def test_remote_staging_status(monkeypatch):
    from scripts import staging_status

    commit = "a" * 40
    digest = "sha256:" + "b" * 64
    records = []

    def api(path, payload=None):
        if payload:
            assert path == f"statuses/{commit}"
            records.insert(0, dict(payload, creator={"login": "staging-bot"}))
            return
        assert path.startswith(f"commits/{commit}/statuses?")
        return records

    monkeypatch.setattr(staging_status, "api", api)
    monkeypatch.setenv("STAGING_REPORTER", "staging-bot")
    staging_status.status("success", commit, digest)
    staging_status.status("verify", commit, digest)
    with pytest.raises(SystemExit, match="No staging pass"):
        staging_status.status("verify", commit, "sha256:" + "c" * 64)
    records[0]["creator"]["login"] = "another-account"
    with pytest.raises(SystemExit, match="unexpected account"):
        staging_status.status("verify", commit, digest)
    records[0]["creator"]["login"] = "staging-bot"
    staging_status.status("pending", commit, digest)
    with pytest.raises(SystemExit, match="unsuccessful"):
        staging_status.status("verify", commit, digest)
