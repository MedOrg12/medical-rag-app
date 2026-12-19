# Staging and production on one VM

CI publishes `ghcr.io/medorg12/medical-rag-app:sha-<full commit>` after tests and the
image build pass on `main`. The VM polls GitHub and GHCR over outbound connections.
A merge updates staging only. Production requires both the manual promotion tag and
a local record that the exact image digest passed staging.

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
   `Deployed staging <commit> sha256:<digest>`. Review the public staging site over HTTPS. Confirm sign-in and try the changed feature.
3. In GitHub Actions, choose **Promote to production → Run workflow** on **main**.
   Paste the full commit and digest (including `sha256:`) from that successful run.
   The workflow verifies the pair and tags the same manifest as `:production` without
   rebuilding. A workflow success means the tag was published. The VM checks the
   digest against its staging records before it changes production.
4. Check `sudo journalctl -u medical-rag-deploy@production -n 40` for the same commit
   and digest and verify `curl -fsS http://127.0.0.1:8000/ready`.

**Rollback** by promoting a previously successful staging commit and digest through the
same workflow. Old staging passes remain valid even after staging advances. Keep the
matching GHCR images and commit tags. Only the app and checkout roll back. Database,
index and corpus changes must be backward compatible or have a separate recovery plan.

## One-time setup

Use two independent root-controlled clones with full history, their own `.env` files and
separate corpus directories. The installed service executes code from `main` as root.
Protect that branch and restrict checkout, package and workflow write access. Any writer
who can move the GHCR production tag can request a previously staged release. Restrict
the GitHub **production** environment to `main` and configure required reviewers if a
second approval is needed. The workflow itself requires a manual dispatch.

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
2. Point a staging hostname such as `staging.example.org` at the VM's existing public IP.
   Add a virtual host on the existing HTTPS proxy that forwards to `127.0.0.1:8001`.
   Visitors can ask questions without signing in. Keep the existing Clerk admin checks
   and keep the raw app and Qdrant ports private. Only stage PDFs approved for public
   distribution because visitors can open the cited documents.

   [Example Nginx configuration](../deploy/staging.nginx.conf.example) redirects HTTP
   to HTTPS, adds a staging notice and `X-Robots-Tag: noindex, nofollow`, and limits
   `/ask` to 10 requests per minute per IP with a burst of three. Adjust the limit for
   expected traffic and provider budgets. Replace the example hostname and certificate
   paths, confirm Nginx has the HTTP substitution module, and test with `sudo nginx -t`
   before reloading. If another proxy already owns ports 80 and 443, configure the
   equivalent rules there. No additional public IP or access gateway is required.
3. Start the staging database with the override below. Its ports stay internal and
   its named volume is scoped to the staging project. Use these same Compose flags
   for all staging maintenance. Allow startup ingestion or provision the sample index
   separately. Keep production dependencies running.

   ```bash
   cd /opt/medical-rag-staging
   sudo docker compose -p medical-rag-staging -f docker-compose.yml \
     -f deploy/compose.staging.yml up -d qdrant
   ```

4. Install the script and unit templates from the reviewed checkout. Repeat the install
   and daemon reload when those files change. Run staging manually before enabling it.

   ```bash
   sudo install -D -m 755 scripts/deploy.sh /usr/local/libexec/medical-rag-deploy
   sudo install -m 644 deploy/systemd/medical-rag-deploy@.{service,timer} /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl start medical-rag-deploy@staging.service
   sudo systemctl enable --now medical-rag-deploy@staging.timer
   ```

5. Open the public staging URL in a signed-out session. Check the staging notice,
   anonymous chat and the `X-Robots-Tag` response header. Confirm anonymous requests
   to `/health` still receive HTTP 401 and the production site is unchanged.
   Follow the release steps above. After the first promotion, start production and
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
- The script pins `APP_IMAGE` and `DEPLOY_COMMIT` in each `.env` after success and records
  staging passes under `staging/passed/<digest>`. Preserve that directory across VM
  maintenance. A missing pass blocks production. An early promotion request remains
  pending while that digest is tagged and can deploy once staging passes.
- Failed checks restore the previous healthy release. The timer skips that failed
  digest until the target changes. To retry after a fix, run
  `sudo /usr/local/libexec/medical-rag-deploy staging --retry` or substitute
  `production`. Retry still requires the production tag and staging pass. A pending
  switch or failed rollback triggers recovery before the next fetch.
- Pause either timer with `sudo systemctl stop medical-rag-deploy@production.timer`
  (or `@staging.timer`). Check the corresponding service for a run already in progress.
  Avoid manual builds and pulls in the managed checkouts.
- A missing manifest can mean CI is still running, a failed build, missing registry
  access or no promotion yet. Check CI and the journal. For long ingestion, tune
  `APP_START_PERIOD` in the appropriate `.env` and `DEPLOY_WAIT_TIMEOUT` in the service
  environment (default 300 seconds). The service timeout is 30 minutes including rollback.
- Both projects share Docker's image store. Monitor disk space and retain rollback
  images for both environments. The deployer never prunes the other project's images.
