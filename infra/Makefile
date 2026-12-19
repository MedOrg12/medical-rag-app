TF := terraform -chdir=terraform

.PHONY: vpn init plan apply provision tunnel validate

# Keep this running in its own terminal when the project requires VPN access.
vpn:
	@test -n "$$VPN_HOST" || { echo "Set VPN_HOST to your OpenConnect gateway"; exit 1; }
	sudo openconnect -- "$$VPN_HOST"

init:
	$(TF) init -lockfile=readonly
	cd ansible && ansible-galaxy collection install -r requirements.yml

plan:
	$(TF) plan -out=staging.tfplan

apply:
	$(TF) apply staging.tfplan

provision:
	cd ansible && ansible-playbook -i inventory/staging.yml --ask-vault-pass playbooks/site.yml

tunnel:
	@ip=$$($(TF) output -raw app_public_ip) && ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8001:127.0.0.1:8001 "ubuntu@$$ip"

validate:
	$(TF) fmt -check -recursive
	$(TF) init -backend=false -input=false -lockfile=readonly
	$(TF) validate
	$(TF) test
	cd ansible && ansible-playbook --syntax-check -i ../ci/inventory.yml playbooks/site.yml
	cd ansible && ansible-lint --offline
	cd ansible && ansible-playbook -i localhost, ../ci/config.yml
