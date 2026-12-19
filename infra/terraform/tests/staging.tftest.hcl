mock_provider "openstack" {}
mock_provider "local" {}

variables {
  admin_cidrs           = ["192.0.2.10/32"]
  existing_network_name = "test"
  ssh_public_key        = "ssh-ed25519 sample"
}

run "staging_only" {
  command = plan

  assert {
    condition     = openstack_compute_instance_v2.app.name == "medical-rag-staging-app"
    error_message = "Only the staging instance should be managed."
  }

  assert {
    condition     = length(openstack_networking_secgroup_rule_v2.ssh) == 1 && openstack_networking_secgroup_rule_v2.ssh["192.0.2.10/32"].port_range_max == 22
    error_message = "SSH must be scoped to the configured address."
  }
}

run "reject_world_ssh" {
  command = plan
  variables {
    admin_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.admin_cidrs]
}
