# Arbutus staging VM

This Terraform root owns **staging only**. It reuses an existing OpenStack network and
creates one Ubuntu VM, a boot disk, a protected Cinder data volume, a floating IP, a key
pair and a security group allowing SSH from the specified IPv4 ranges. It has no
production inventory, production credentials or production resources.

Ansible installs Docker and the [release pipeline](../docs/DEPLOYMENT.md). The app
listens on loopback port 8001. Qdrant is reachable only inside the staging Compose
network. Both use Docker volumes under `/data/docker` on the attached data disk.
Container images can still consume root disk space. The VM needs outbound access
to GitHub, GHCR, Docker, package repositories and any configured providers.

## Prepare the operator workstation

Use Terraform 1.9 or later, Python 3.12 with Ansible and ansible-lint, GNU Make,
OpenSSH and optionally OpenConnect. Run commands from `infra/`. Use the reviewed,
merged checkout after the deployment workflow and its image are on `main`.

1. If your organization requires a VPN, run `VPN_HOST=vpn.example.org make vpn`
   with its actual OpenConnect gateway and leave that terminal connected. Authenticate
   interactively. The VPN runs on your workstation. Arbutus provisioning uses OpenStack.
2. Source your Arbutus application-credential openrc from outside the repository.
   Confirm the project and region before planning. Put the public key corresponding to
   your SSH agent, the tenant network name and the actual VPN egress or administrator
   CIDRs in `terraform/terraform.tfvars` using `terraform/terraform.tfvars.example`.
   Confirm the image pattern, flavor, floating IP pool and volume quotas in that project.
3. Run `make init` and `make validate`. Validation uses mock providers and a temporary
   local checkout. It does not contact the cloud or deploy an app.

## Plan and provision

```bash
make plan
# Inspect every resource and the SSH allowlist before applying the saved plan.
make apply
terraform -chdir=terraform output ssh
```

The local state is `terraform/state/staging/terraform.tfstate`. Protect and back it up,
and coordinate a single operator. Keep any future production root and state separate.
The data disk has `prevent_destroy`, so a destroy plan that includes it fails.
Terraform writes `ansible/inventory/staging.yml`. Check the VM's SSH host fingerprint
against its console and connect once before provisioning. Host key checking stays on.

Prepare staging-only credentials and PDFs on the controller.

```bash
mkdir -p ansible/inventory/group_vars/staging ansible/corpus
ansible-vault create ansible/inventory/group_vars/staging/vault.yml
```

Use [the vault example](ansible/vault.yml.example) as the schema. The staging GitHub
account needs repository Contents read for private clones and Commit statuses write.
Use a separate token with package read access for GHCR. Configure the same account
login as `STAGING_REPORTER` in the GitHub production environment and on the production
host as described in the release guide. This playbook never changes either setting.

Use development Clerk credentials and the appropriate staging model settings. The
example uses hash embeddings and extractive answers to run without a GPU. To exercise
a hosted model, configure the staging provider with separate credentials before
ingestion. Place approved sample PDFs covering nutrition and dysphagia in
`ansible/corpus/`. Avoid patient data. The role copies added and updated PDFs. Remove
obsolete files and re-ingest explicitly when changing a previously indexed corpus.

```bash
make provision
make tunnel
```

Open `http://127.0.0.1:8001` while the SSH tunnel is active. The staging journal
(`sudo journalctl -u medical-rag-deploy@staging`) records automatic releases.
Use the [manual promotion workflow](../docs/DEPLOYMENT.md#release-a-change) after review.

## Maintenance

- The playbook checks the staging hostname and the Terraform-provided virtio device
  path before formatting a new disk. If the guest exposes a different bus, stop and
  verify the Cinder attachment before adapting the device mapping.
- Re-run `make provision` to update the installed scripts, units and staging settings.
  It pauses the timer and waits for a running release. An interrupted run can leave the
  timer stopped. Fix the cause and rerun provisioning. The deployer keeps ownership
  of the detached checkout, image digest and commit fields.
- The timer updates the application only. When provisioning changes Docker or Qdrant,
  plan a staging maintenance window. Never point this playbook at the production VM.
