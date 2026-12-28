variable "name" {
  description = "The name of the installation. The Helm release and its service account have the same name."
  type        = string
  default     = "prooflead"
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "namespace" {
  description = "The Kubernetes namespace of the Helm release"
  type        = string
  default     = "prooflead"
}

variable "small" {
  description = "True: one machine of each kind, for a test. The loss of a machine then stops the site."
  type        = bool
  default     = true
}

variable "admin_cidrs" {
  description = "The addresses that can use the API of the cluster, for example [\"203.0.113.7/32\"]"
  type        = list(string)
  validation {
    condition     = length(var.admin_cidrs) > 0 && !contains(var.admin_cidrs, "0.0.0.0/0")
    error_message = "Give one or more addresses. The full internet is not permitted."
  }
}

variable "alarm_email" {
  type = string
}

variable "kubernetes_version" {
  type    = string
  default = "1.34"
}

variable "node_type" {
  type    = string
  default = "m7g.large"
}

# docs/SCALE.md has the calculation for the sizes.
variable "database_type" {
  type    = string
  default = "db.t4g.medium"
}

variable "database_gb" {
  type    = number
  default = 100
}

variable "search_type" {
  type    = string
  default = "t3.medium.search"
}

variable "search_gb" {
  type    = number
  default = 50
}
