variable "region" {
  type    = string
  default = "us-east-1"
}
variable "github_repository" {
  type        = string
  description = "Exact case-sensitive GitHub owner/repo"
  validation {
    condition     = can(regex("^[A-Za-z0-9-]+(@[0-9]+)?/[A-Za-z0-9_.-]+(@[0-9]+)?$", var.github_repository))
    error_message = "Specify an exact GitHub owner/repo."
  }
}
variable "existing_oidc_provider_arn" {
  type        = string
  default     = null
  description = "Reuse an existing GitHub OIDC provider if present."
}
variable "api_cidrs" {
  type        = list(string)
  default     = []
  description = "Trusted operator or fixed runner egress CIDRs. Empty enables private-only EKS."
  validation {
    condition     = alltrue([for c in var.api_cidrs : can(cidrnetmask(c)) && try(tonumber(split("/", c)[1]) >= 16, false)])
    error_message = "Use restricted IPv4 CIDRs (/16 or narrower)."
  }
}
variable "kubernetes_version" {
  type    = string
  default = "1.35"
}
variable "ha" {
  type        = bool
  default     = false
  description = "Use a NAT in each AZ, three EC2 workers and Multi-AZ PostgreSQL."
}
variable "db_deletion_protection" {
  type    = bool
  default = true
}
variable "final_snapshot_identifier" {
  type        = string
  default     = "clouddeploy-final"
  description = "Use an unused name before teardown. Snapshots are billable until removed."
}
