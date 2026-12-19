output "app_public_ip" {
  description = "Staging SSH endpoint for administrators and the team tunnel."
  value       = openstack_networking_floatingip_v2.app.address
}

output "app_private_ip" {
  description = "Tenant-network address of the app host."
  value       = openstack_networking_port_v2.app.all_fixed_ips[0]
}

output "ansible_inventory" {
  description = "Generated inventory consumed by infra/ansible."
  value       = local_file.ansible_inventory.filename
}

output "ssh" {
  value = "ssh ubuntu@${openstack_networking_floatingip_v2.app.address}"
}
