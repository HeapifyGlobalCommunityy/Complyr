variable "aws_region" {
  description = "AWS region (must be an India region for RBI/DPDP/CERT-In residency)"
  type        = string
  default     = "ap-south-1"

  validation {
    condition     = contains(["ap-south-1", "ap-south-2"], var.aws_region)
    error_message = "Only approved India AWS regions (ap-south-1, ap-south-2) are permitted."
  }
}

variable "environment" {
  description = "Deployment environment name (e.g. staging, prod)"
  type        = string
  default     = "prod"
}

variable "worm_retention_years" {
  description = "Object Lock WORM retention period in years (verify statutory minimum with compliance counsel)"
  type        = number
  default     = 7
}

variable "log_retention_days" {
  description = "CERT-In Directions (2022) rolling log retention in days (minimum 180; verify with compliance counsel)"
  type        = number
  default     = 180

  validation {
    condition     = var.log_retention_days >= 180
    error_message = "CERT-In guidelines require at least 180 days of log retention."
  }
}
