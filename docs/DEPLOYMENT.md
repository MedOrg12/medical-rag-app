# Staging and production on separate VMs

CI publishes `ghcr.io/medorg12/medical-rag-app:sha-<full commit>` after tests and the
image build pass on `main`. Each VM polls GitHub and GHCR over outbound connections.
A merge updates staging only. Production requires both the manual promotion tag and
a successful GitHub commit status for the exact image digest from the trusted staging account.
The hosts need no shared disk or direct connection.

| | Staging | Production |
| --- | --- | --- |
| Checkout and Compose project | `/opt/medical-rag-staging` | `/opt/medical-rag-app` |
| App listener | `127.0.0.1:8001` | existing port 8000 |
| Target | latest `origin/main` image | GHCR `:production` |
| Data | separate Qdrant, index volume and sample PDFs | existing index and corpus |
| State | `/var/lib/medical-rag-deploy/staging` | `/var/lib/medical-rag-deploy/production` |

## Release a change

1. Merge to `main`. After CI publishes the image, the staging timer pulls it by digest
   and checks out its commit. The timer checks again two minutes after each run finishes,
   so it can skip intermediate commits.
2. Check `sudo journalctl -u medical-rag-deploy@staging -n 40`. Look for
   `Deployed staging <commit> sha256:<digest>`. Review the staging site through the team
   access gateway. Confirm sign-in and try the changed feature.
3. In GitHub Actions, choose **Promote to production → Run workflow** on **main**.
   Paste the full commit and digest (including `sha256:`) from that successful run.
   The workflow verifies the pair and checks the newest `staging/<digest>` status
   on that commit before tagging the same manifest as `:production` without rebuilding.
   A workflow success means the tag was published. Production checks the image revision,
   main ancestry and remote staging status independently before switching.
4. Check `sudo journalctl -u medical-rag-deploy@production -n 40` for the same commit
   and digest and verify `curl -fsS http://127.0.0.1:8000/ready`.

**Rollback** by promoting a previously successful staging commit and digest through the
same workflow. Old staging passes remain valid even after staging advances. Keep the
matching GHCR images and commit tags. Only the app and checkout roll back. Database,
index and corpus changes must be backward compatible or have a separate recovery plan.

## One-time setup

Use a dedicated root-controlled clone with full history on each VM. The installed
service executes code from `main` as root. Protect that branch and restrict checkout,
package and workflow write access. A package writer can request a previously staged
release by moving the GHCR production tag. Restrict the GitHub **production** environment
to `main` and configure required reviewers if a second approval is needed.

Use a dedicated staging GitHub account. Install a repository-scoped token as
`/etc/medical-rag/github-token` (root only, mode 0600) on each VM. Grant **Commit statuses**
write on staging and read on production. Keep registry and Git access separate. Set
`STAGING_REPORTER` to the staging account's exact GitHub login in both the GitHub
Actions production environment variables and `/etc/medical-rag/production.conf`
(`STAGING_REPORTER=account-name`) on the production VM. A missing reporter, missing status,
unexpected author or API failure blocks promotion. No inbound webhook is required.

Install Git, Bash, Python 3, flock, systemd, Docker with Buildx and Compose supporting
`!override`, `!reset` and `up --wait`. Verify root can fetch both clones non-interactively
and read GHCR (for private packages use `sudo docker login ghcr.io` with read access).
Keep existing production data mounted under the same project and volume names. Check
`docker compose ls` before migrating an existing deployment.

1. After merging this setup, prepare the clones at the paths above. If an older
   `medical-rag-deploy.timer` is installed, disable it and let the service finish first.
   Do not share a production credentials file, patient data, or storage with staging.
   Use a dedicated Clerk development instance, staging provider credentials and a
   representative PDF subset covering diet and dysphagia. Put the subset in
   `/opt/medical-rag-staging-corpus` outside Git, readable by container UID 10001.
   Staging mounts this directory read-only in place of the tracked PDFs. Set the staging generation
   backend to match production. Configure the staging origin in Clerk.
2. Put a team-only access gateway or authenticated reverse proxy in front of
   `127.0.0.1:8001`. The patient API allows anonymous requests. For private testing,
   an SSH tunnel to that loopback port also works. Avoid publishing staging directly.
3. Start the staging database with the override below. Its ports stay internal and
   its named volume is scoped to the staging project. Use these same Compose flags
   for all staging maintenance. Allow startup ingestion or provision the sample index
   separately. Keep production dependencies running.

   ```bash
   cd /opt/medical-rag-staging
   sudo docker compose -p medical-rag-staging -f docker-compose.yml \
     -f deploy/compose.staging.yml up -d qdrant
   ```

4. On each host, install the scripts and unit templates from its reviewed checkout. Repeat the install
   and daemon reload when those files change. Run staging manually before enabling it.

   ```bash
   sudo install -D -m 755 scripts/deploy.sh /usr/local/libexec/medical-rag-deploy
   sudo install -m 644 scripts/staging_status.py /usr/local/libexec/staging_status.py
   sudo install -m 644 deploy/systemd/medical-rag-deploy@.{service,timer} /etc/systemd/system/
   sudo systemctl daemon-reload
   # Staging VM only
   sudo systemctl start medical-rag-deploy@staging.service
   sudo systemctl enable --now medical-rag-deploy@staging.timer
   ```

5. Follow the release steps above. After the first promotion, start production and
   verify readiness before enabling its timer. A first deployment has no managed
   rollback target. Back up the previous configuration and data before switching.

   ```bash
   sudo systemctl start medical-rag-deploy@production.service
   curl -fsS http://127.0.0.1:8000/ready
   sudo systemctl enable --now medical-rag-deploy@production.timer
   ```

## Checks and recovery

- Only the app is recreated. Compose checks `/ready` for a usable index. Staging also
  requires a 401 from anonymous `/health` and runs q1 and q2 from the evaluation suite
  through the patient API. It checks for expected answer terms, cited source hints,
  valid citation IDs and provider fallback. These are smoke tests, not clinical validation.
- Each VM pins `APP_IMAGE` and `DEPLOY_COMMIT` in its own `.env`. Staging publishes
  a pending status before switching and success after checks pass. If reporting fails
  after a healthy switch, the timer retries publication. Wait for success before
  dispatching promotion. A failed workflow needs a fresh dispatch.
- Failed checks restore the previous healthy release. The timer skips that failed
  digest until the target changes. To retry after a fix, run
  `sudo /usr/local/libexec/medical-rag-deploy staging --retry` or substitute
  `production` and pass `STAGING_REPORTER` via `sudo env STAGING_REPORTER=account-name`. Retry still requires the production tag and staging pass. A pending
  switch or failed rollback triggers recovery before the next fetch.
- Pause either timer with `sudo systemctl stop medical-rag-deploy@production.timer`
  (or `@staging.timer`). Check the corresponding service for a run already in progress.
  Avoid manual builds and pulls in the managed checkouts.
- A missing manifest can mean CI is still running, a failed build, missing registry
  access or no promotion yet. Check CI and the journal. For long ingestion, tune
  `APP_START_PERIOD` in the appropriate `.env` and `DEPLOY_WAIT_TIMEOUT` in the service
  environment (default 300 seconds). The service timeout is 30 minutes including rollback.
- Monitor disk space on both VMs. Retain rollback images locally. The deployer does
  not prune images automatically.
