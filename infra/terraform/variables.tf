variable "ssh_public_key" {
  description = "OpenSSH public key installed on every instance as the 'ubuntu' user."
  type        = string
}

variable "admin_cidrs" {
  description = "IPv4 ranges for SSH access via VPN or a trusted administrator address."
  type        = set(string)
  validation {
    condition = length(var.admin_cidrs) > 0 && alltrue([
      for cidr in var.admin_cidrs : can(cidrnetmask(cidr)) && !endswith(cidr, "/0")
    ])
    error_message = "Provide restricted IPv4 SSH ranges."
  }
}

variable "existing_network_name" {
  description = "Existing tenant network with outbound access."
  type        = string
}

variable "external_network_name" {
  description = "Provider network that hands out floating IPs. On Arbutus this is 'Public-Network'."
  type        = string
  default     = "Public-Network"
}

variable "image_name_regex" {
  description = "Regex matched against Glance image names; the newest match is used. Arbutus publishes images such as 'Ubuntu-24.04-Noble-x64-2024-06'."
  type        = string
  default     = "^Ubuntu-24\\.04"
}

variable "app_flavor" {
  description = "Flavor for the API + Qdrant host. Arbutus 'p' flavors are persistent/general purpose (p4-6gb, p8-12gb, p16-24gb); 'c' flavors are compute (c4-15gb-83, c8-30gb-186)."
  type        = string
  default     = "p8-12gb"
}

variable "app_root_disk_gb" {
  description = "Root (boot-from-volume) disk size for the app host."
  type        = number
  default     = 40
}

variable "app_data_volume_gb" {
  description = "Size of the persistent data volume that holds Qdrant storage, the JSON index and caches. Survives instance rebuilds."
  type        = number
  default     = 100
}

variable "volume_type" {
  description = "Cinder volume type for data volumes. null uses the project default; Arbutus also offers faster SSD-backed types (list with `openstack volume type list`)."
  type        = string
  default     = null
}
