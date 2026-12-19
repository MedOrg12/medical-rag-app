locals {
  name            = "medical-rag-staging"
  tags            = ["medical-rag", "staging", "terraform"]
  app_data_device = "/dev/disk/by-id/virtio-${substr(openstack_blockstorage_volume_v3.app_data.id, 0, 20)}"
}

data "openstack_networking_network_v2" "existing" {
  name = var.existing_network_name
}

data "openstack_images_image_v2" "ubuntu" {
  name_regex  = var.image_name_regex
  most_recent = true
  visibility  = "public"
}

data "openstack_compute_flavor_v2" "app" {
  name = var.app_flavor
}

data "openstack_networking_network_v2" "external" {
  name     = var.external_network_name
  external = true
}

resource "openstack_compute_keypair_v2" "admin" {
  name       = "${local.name}-admin"
  public_key = var.ssh_public_key
}

# ---------------------------------------------------------------------------
# Security groups
# ---------------------------------------------------------------------------

resource "openstack_networking_secgroup_v2" "ssh" {
  name        = "${local.name}-ssh"
  description = "SSH from admin ranges"
  tags        = local.tags
}

resource "openstack_networking_secgroup_rule_v2" "ssh" {
  for_each          = toset(var.admin_cidrs)
  security_group_id = openstack_networking_secgroup_v2.ssh.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 22
  port_range_max    = 22
  remote_ip_prefix  = each.value
}

resource "openstack_blockstorage_volume_v3" "app_data" {
  name        = "${local.name}-app-data"
  description = "Qdrant storage, RAG index and caches"
  size        = var.app_data_volume_gb
  volume_type = var.volume_type

  lifecycle {
    # Destroying this loses the vector store; recreate it deliberately.
    prevent_destroy = true
  }
}

resource "openstack_networking_port_v2" "app" {
  name           = "${local.name}-app"
  network_id     = data.openstack_networking_network_v2.existing.id
  admin_state_up = true
  security_group_ids = [
    openstack_networking_secgroup_v2.ssh.id,
  ]
  tags = local.tags
}

resource "openstack_compute_instance_v2" "app" {
  name                = "${local.name}-app"
  flavor_id           = data.openstack_compute_flavor_v2.app.id
  key_pair            = openstack_compute_keypair_v2.admin.name
  user_data           = templatefile("${path.module}/templates/cloud-init.yaml.tftpl", { hostname = "${local.name}-app" })
  tags                = local.tags
  stop_before_destroy = true

  block_device {
    uuid                  = data.openstack_images_image_v2.ubuntu.id
    source_type           = "image"
    destination_type      = "volume"
    volume_size           = var.app_root_disk_gb
    boot_index            = 0
    delete_on_termination = true
  }

  network {
    port = openstack_networking_port_v2.app.id
  }

  lifecycle {
    # A newer image should not replace a running host; rebuild deliberately with `terraform taint`.
    ignore_changes = [block_device[0].uuid, user_data]
  }
}

resource "openstack_compute_volume_attach_v2" "app_data" {
  instance_id = openstack_compute_instance_v2.app.id
  volume_id   = openstack_blockstorage_volume_v3.app_data.id
}

resource "openstack_networking_floatingip_v2" "app" {
  pool        = data.openstack_networking_network_v2.external.name
  description = "${local.name}-app"
  tags        = local.tags
}

resource "openstack_networking_floatingip_associate_v2" "app" {
  floating_ip = openstack_networking_floatingip_v2.app.address
  port_id     = openstack_networking_port_v2.app.id
}

resource "local_file" "ansible_inventory" {
  filename        = abspath("${path.module}/../ansible/inventory/staging.yml")
  file_permission = "0600"
  content = yamlencode({
    staging = {
      hosts = {
        medical-rag-staging = {
          ansible_host       = openstack_networking_floatingip_v2.app.address
          ansible_user       = "ubuntu"
          data_volume_device = local.app_data_device
        }
      }
    }
  })
}
