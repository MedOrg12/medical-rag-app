"""Exercise the deployment script against local Git repositories and a fake Docker CLI."""

import os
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
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    (origin / "scripts").mkdir()
    (origin / "scripts/check_staging.py").write_text(
        "import os\nraise SystemExit(int(os.environ['SMOKE_FAIL']))\n"
    )
    git(origin, "add", "scripts")
    release(origin)
    for checkout in ("medical-rag-staging", "medical-rag-app"):
        app = tmp_path / checkout
        git(tmp_path, "clone", "-q", str(origin), str(app))
        (app / ".env").write_text("OTHER=value")  # intentionally no trailing newline

    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/bash
set -eu
echo "$*" >> calls
case "$1 $2" in
    "buildx imagetools")
        [[ -z "$MISSING" ]] || exit 1
        echo "Digest:    $DIGEST" ;;
    "pull --quiet") exit 0 ;;
    "image inspect") echo "$REVISION" ;;
    "compose -p")
        echo "$APP_IMAGE $(git rev-parse HEAD)" >> starts
        [[ "$APP_IMAGE" != *"@$FAIL" && "$FAIL" != all ]] ;;
    *) exit 2 ;;
esac
""")
    docker.chmod(0o755)

    def run(
        environment="staging",
        *,
        revision=None,
        fail="",
        missing="",
        smoke=False,
        error=False,
        retry=False,
        digest=None,
    ):
        revision = revision or git(origin, "rev-parse", "HEAD")
        env = dict(
            os.environ,
            PATH=f"{tmp_path}:{os.environ['PATH']}",
            DEPLOY_ROOT=str(tmp_path),
            DEPLOY_STATE_ROOT=str(tmp_path / "state"),
            FAIL=fail,
            MISSING=missing,
            SMOKE_FAIL=str(int(smoke)),
            DIGEST=digest or image_digest(revision),
            REVISION=revision,
        )
        args = [SCRIPT, environment]
        if retry:
            args.append("--retry")
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
        assert result.returncode == int(error), result.stdout + result.stderr
        return result.stdout + result.stderr

    return run


def image_digest(commit):
    return "sha256:" + commit.ljust(64, "0")


def test_wait_then_deploy_once(deploy, tmp_path):
    app = tmp_path / "medical-rag-staging"
    target = release(tmp_path / "origin")
    assert "cannot resolve" in deploy(missing="yes", error=True)
    assert git(app, "rev-parse", "HEAD") != target
    assert not (app / "starts").exists()
    deploy()
    image = f"ghcr.io/medorg12/medical-rag-app@{image_digest(target)}"
    assert (app / ".env").read_text() == f"OTHER=value\nAPP_IMAGE={image}\nDEPLOY_COMMIT={target}\n"
    calls = (app / "calls").read_text()
    assert f"pull --quiet {image}" in calls
    assert f"imagetools inspect ghcr.io/medorg12/medical-rag-app:sha-{target}" in calls
    assert (
        "compose -p medical-rag-staging -f docker-compose.yml -f deploy/compose.staging.yml"
        in calls
    )
    assert "up -d --no-deps --no-build --pull never --wait --wait-timeout 300 medical-rag" in calls
    deploy()
    assert len((app / "starts").read_text().splitlines()) == 1


def test_smoke_failure_blocks_promotion_until_retry(deploy, tmp_path):
    app = tmp_path / "medical-rag-staging"
    assert "no previous deploy" in deploy(smoke=True, error=True)
    assert (app / ".env").read_text() == "OTHER=value"
    deploy()
    assert "no staging pass" in deploy("production", error=True)
    assert not (tmp_path / "medical-rag-app/starts").exists()
    deploy(retry=True)
    assert len((app / "starts").read_text().splitlines()) == 2
    deploy("production")
    assert (tmp_path / "medical-rag-app/.env").read_text() == (app / ".env").read_text()


def test_promote_exact_older_digest_and_reject_mismatches(deploy, tmp_path):
    prod = tmp_path / "medical-rag-app"
    origin = tmp_path / "origin"
    first = git(origin, "rev-parse", "HEAD")
    deploy()
    second = release(origin)
    deploy()
    assert "no staging pass" in deploy("production", digest="sha256:" + "f" * 64, error=True)
    assert "revision does not match" in deploy("production", digest=image_digest(first), error=True)
    deploy("production", revision=first)
    calls = (prod / "calls").read_text()
    assert "imagetools inspect ghcr.io/medorg12/medical-rag-app:production" in calls
    assert "compose -p medical-rag-app -f docker-compose.yml up" in calls
    assert git(prod, "rev-parse", "HEAD") == first
    deploy("production", fail=image_digest(second), error=True)
    assert (prod / "starts").read_text().splitlines() == [
        f"ghcr.io/medorg12/medical-rag-app@{image_digest(sha)} {sha}"
        for sha in (first, second, first)
    ]
    assert git(prod, "rev-parse", "HEAD") == first
    assert git(tmp_path / "medical-rag-staging", "rev-parse", "HEAD") == second


def test_failed_staging_checks_roll_back_then_allow_new_release(deploy, tmp_path):
    app = tmp_path / "medical-rag-staging"
    origin = tmp_path / "origin"
    previous = git(app, "rev-parse", "HEAD")
    deploy()
    bad = release(origin)
    assert "rolled back" in deploy(smoke=True, error=True)
    assert git(app, "rev-parse", "HEAD") == previous
    assert (app / ".env").read_text().endswith(f"DEPLOY_COMMIT={previous}\n")
    assert not (tmp_path / "state/staging/passed" / image_digest(bad)).exists()
    good = release(origin)
    deploy()
    assert (app / ".env").read_text().endswith(f"DEPLOY_COMMIT={good}\n")


def test_retry_failed_rollback_before_skipping_bad_release(deploy, tmp_path):
    app = tmp_path / "medical-rag-staging"
    previous = git(app, "rev-parse", "HEAD")
    deploy()
    release(tmp_path / "origin")
    assert "rollback failed" in deploy(fail="all", error=True)
    assert "Restoring" in deploy()
    assert (app / "starts").read_text().endswith(f"@{image_digest(previous)} {previous}\n")
    assert not (tmp_path / "state/staging/pending").exists()
