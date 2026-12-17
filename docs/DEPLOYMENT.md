# Production deployment

Once enabled, the VM checks the tip of `main` two minutes after each run finishes. CI publishes an image
after tests and the image build pass. The VM fetches updates from GitHub and GHCR without
requiring inbound access from CI. Intermediate commits can be skipped.

```text
merge to main ──> CI: tests ──> CI: push ghcr.io/medorg12/medical-rag-app:sha-<commit>
                                                    │
                    VM, every 2 min: medical-rag-deploy.timer ──> scripts/deploy.sh
```

## What a deploy does

[`scripts/deploy.sh`](../scripts/deploy.sh), run from `/opt/medical-rag-app`:

1. Takes an exclusive lock and fetches `origin/main`. The timer skips the last healthy
   commit and any release that already failed its health check.
2. Checks GHCR for `sha-<commit>`. If the manifest is unavailable, it waits for the next
   tick. A persistent wait can also indicate registry or credential problems.
3. Pulls the image, checks out the matching commit detached, and passes `APP_TAG` directly
   to Compose. Only `medical-rag` is updated. Dependencies such as Qdrant must already be running.
4. Waits up to five minutes for the Compose health check (`/status`). On success, it saves
   `APP_TAG=sha-<commit>` in `.env` and prunes older app images, keeping the previous one.
   On failure it restores the last healthy checkout and image, if available.
5. If interrupted mid-switch, the next run restores the last healthy release before fetching
   updates. Rollback covers the app and checkout only. It does not revert changes to stored data.

## One-time VM setup

Use a dedicated, root-controlled checkout of `main` in `/opt/medical-rag-app` with a
configured `.env`, mounted corpus, Git, Bash, `flock`, and Docker Compose with `--wait`
support. The service runs repository code as root. Restrict write access to the checkout,
its Git configuration and the deployment branch. Keep local edits out of this checkout.

1. Verify that root can fetch the repository non-interactively and read the image after CI
   finishes. If the package is private, use `sudo docker login ghcr.io -u <github-user>`
   with a token granting `read:packages`.

   ```bash
   cd /opt/medical-rag-app
   sudo git pull --ff-only origin main
   sudo docker manifest inspect ghcr.io/medorg12/medical-rag-app:sha-$(sudo git rev-parse origin/main)
   ```

2. Run the first deployment explicitly and confirm the app is healthy before enabling
   the timer. There is no previous managed release to restore on first failure. Fix the
   cause and repeat the same command to retry.

   ```bash
   sudo scripts/deploy.sh origin/main
   sudo docker compose ps medical-rag
   ```

3. Install and start the timer.

   ```bash
   sudo install -m 644 deploy/systemd/medical-rag-deploy.{service,timer} /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now medical-rag-deploy.timer
   ```

   The unit files are copied, not linked, so a deploy never changes the deploy service
   itself. Re-run the `install` step when they change.

The script now manages the detached checkout. Avoid manual pulls and local builds on the VM.

## Operating it

| Task | Command |
| --- | --- |
| Last healthy release | `sudo grep ^APP_TAG= /opt/medical-rag-app/.env` |
| Deploy history and errors | `journalctl -u medical-rag-deploy` |
| When it last/next runs | `systemctl list-timers medical-rag-deploy.timer` |
| Deploy now | `sudo systemctl start medical-rag-deploy` |
| Pause auto-deploys | `sudo systemctl stop medical-rag-deploy.timer` |
| Resume | `sudo systemctl start medical-rag-deploy.timer` |

**Rolling back.** Preferably revert the bad commit on `main`; the timer deploys the revert
like any other change. To roll back immediately, pause the timer first (otherwise the next
tick returns to `main`), then deploy an earlier commit of `main` that includes this deployment setup.

```bash
sudo systemctl stop medical-rag-deploy.timer
sudo /opt/medical-rag-app/scripts/deploy.sh <commit>
```

Resume the timer once `main` is fixed.

**Failed release.** Check the service journal for the rollback result. Inspect app logs
locally with `sudo docker compose logs --tail 50 medical-rag` for the current container.
A failed rollback is retried on the next run. Once the cause is fixed, run
`sudo scripts/deploy.sh <commit>` from the checkout to retry explicitly.

**Startup ingestion.** Compose may mark the container unhealthy before the script's
five-minute timeout. For long ingestions, prepare the index ahead of time or adjust the
Compose health check's startup grace period in the release. For a manual deployment,
`sudo DEPLOY_WAIT_TIMEOUT=3600 scripts/deploy.sh <commit>` extends only the Compose wait.
The systemd service also has a separate 20-minute limit.
