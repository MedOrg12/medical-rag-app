"""Exercise the deployment script against local Git repositories and a fake Docker CLI."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="deployment targets Linux")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/deploy.sh"


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def release(repo):
    git(
        repo,
        "-c",
        "user.name=CI",
        "-c",
        "user.email=ci@example.org",
        "commit",
        "--no-gpg-sign",
        "--allow-empty",
        "-qm",
        "release",
    )
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def deploy(tmp_path):
    origin = tmp_path / "origin"
    app = tmp_path / "app"
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    (origin / "scripts").mkdir()
    shutil.copy(SCRIPT, origin / "scripts")
    git(origin, "add", "scripts")
    release(origin)
    git(tmp_path, "clone", "-q", str(origin), str(app))
    (app / ".env").write_text("OTHER=value")  # intentionally no trailing newline

    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/bash
set -eu
echo "$*" >> calls
case "$1 $2" in
    "manifest inspect") [[ -z "$MISSING" ]] ;;
    "pull --quiet") exit 0 ;;
    "compose up")
        echo "$APP_TAG $(git rev-parse HEAD)" >> starts
        [[ "$APP_TAG" != "sha-$FAIL" && "$FAIL" != all ]] ;;
    "image ls") cat tags ;;
    "image rm") exit 0 ;;
    *) exit 2 ;;
esac
""")
    docker.chmod(0o755)
    (app / "tags").touch()

    def run(*args, fail="", missing="", error=False):
        env = dict(
            os.environ,
            PATH=f"{tmp_path}:{os.environ['PATH']}",
            DEPLOY_APP_DIR=str(app),
            STATE_DIRECTORY=str(tmp_path / "state"),
            FAIL=fail,
            MISSING=missing,
        )
        result = subprocess.run(
            [app / "scripts/deploy.sh", *args], env=env, capture_output=True, text=True, timeout=15
        )
        assert result.returncode == int(error), result.stdout + result.stderr
        return result.stdout + result.stderr

    return run


def test_wait_then_deploy_once(deploy, tmp_path):
    app = tmp_path / "app"
    target = release(tmp_path / "origin")
    assert "waiting for CI" in deploy(missing="yes")
    assert not deploy(missing="yes")
    assert git(app, "rev-parse", "HEAD") != target
    assert not (app / "starts").exists()
    deploy()
    assert (app / ".env").read_text() == f"OTHER=value\nAPP_TAG=sha-{target}\n"
    calls = (app / "calls").read_text()
    assert f"pull --quiet ghcr.io/medorg12/medical-rag-app:sha-{target}" in calls
    assert (
        "compose up -d --no-deps --no-build --pull never --wait --wait-timeout 300 medical-rag"
        in calls
    )
    deploy()
    assert (app / "calls").read_text() == calls


def test_first_failure_can_be_retried_explicitly(deploy, tmp_path):
    app = tmp_path / "app"
    target = git(app, "rev-parse", "HEAD")
    assert "no previous deploy" in deploy(fail=target, error=True)
    assert (app / ".env").read_text() == "OTHER=value"
    deploy()  # timer skips the failed release
    deploy(target)
    assert (app / "starts").read_text() == f"sha-{target} {target}\n" * 2
    assert f"APP_TAG=sha-{target}" in (app / ".env").read_text()
    assert not (tmp_path / "state/failed").exists()


def test_rollback_then_new_release_and_pruning(deploy, tmp_path):
    app = tmp_path / "app"
    origin = tmp_path / "origin"
    previous = git(app, "rev-parse", "HEAD")
    deploy()
    bad = release(origin)
    assert "rolled back" in deploy(fail=bad, error=True)
    assert git(app, "rev-parse", "HEAD") == previous
    assert (app / ".env").read_text().endswith(f"APP_TAG=sha-{previous}\n")
    deploy()
    assert (app / "starts").read_text().splitlines() == [
        f"sha-{sha} {sha}" for sha in (previous, bad, previous)
    ]
    good = release(origin)
    (app / "tags").write_text(f"local\nsha-{previous}\nsha-{bad}\nsha-{good}\n")
    deploy()
    assert (app / ".env").read_text() == f"OTHER=value\nAPP_TAG=sha-{good}\n"
    removed = [
        line for line in (app / "calls").read_text().splitlines() if line.startswith("image rm")
    ]
    assert removed == [f"image rm ghcr.io/medorg12/medical-rag-app:sha-{bad}"]
    deploy(previous)
    assert git(app, "rev-parse", "HEAD") == previous


def test_retry_failed_rollback_before_skipping_bad_release(deploy, tmp_path):
    app = tmp_path / "app"
    previous = git(app, "rev-parse", "HEAD")
    deploy()
    release(tmp_path / "origin")
    assert "ROLLBACK" in deploy(fail="all", error=True)
    assert "recovering" in deploy()
    assert (app / "starts").read_text().endswith(f"sha-{previous} {previous}\n")
    assert not (tmp_path / "state/pending").exists()
