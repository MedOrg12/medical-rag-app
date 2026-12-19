"""Publish and verify digest-specific GitHub commit statuses across independent VMs."""

import argparse
import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen


def api(path, payload=None):
    token = os.environ.get("GH_TOKEN") or Path("/etc/medical-rag/github-token").read_text().strip()
    request = Request(
        f"https://api.github.com/repos/MedOrg12/medical-rag-app/{path}",
        data=json.dumps(payload).encode() if payload else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def status(action, commit, digest):
    if not re.fullmatch("[0-9a-f]{40}", commit) or not re.fullmatch("sha256:[0-9a-f]{64}", digest):
        raise SystemExit("Invalid staging commit or digest")
    context = f"staging/{digest}"
    if action != "verify":
        api(f"statuses/{commit}", {"state": action, "context": context})
        return

    reporter = os.environ.get("STAGING_REPORTER", "").strip()
    if not reporter:
        raise SystemExit("STAGING_REPORTER must identify the staging GitHub account")
    # GitHub returns the newest statuses first. A retry supersedes any older success.
    page = 1
    while True:
        records = api(f"commits/{commit}/statuses?per_page=100&page={page}")
        for record in records:
            if record["context"] == context:
                if record["state"] == "success" and record["creator"]["login"] == reporter:
                    return
                raise SystemExit("Staging status is unsuccessful or from an unexpected account")
        if len(records) < 100:
            raise SystemExit(f"No staging pass for {commit} {digest}")
        page += 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("pending", "success", "failure", "verify"))
    parser.add_argument("commit")
    parser.add_argument("digest")
    args = parser.parse_args()
    status(args.action, args.commit, args.digest)
