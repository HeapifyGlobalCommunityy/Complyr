terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

# ── KMS Key for Regulatory Corpus, Exports & Logs ─────────────────────────────
resource "aws_kms_key" "complyr" {
  description             = "Complyr CMK for regulatory PDFs, evidence bundles, and logs (${var.environment})"
  deletion_window_in_days = 30
  enable_key_rotation     = true
}

# ── S3 Bucket with Object Lock (WORM) in India Region ─────────────────────────
resource "aws_s3_bucket" "regulatory_worm" {
  bucket              = "complyr-regulatory-worm-${var.environment}-${var.aws_region}"
  object_lock_enabled = true
}

resource "aws_s3_bucket_public_access_block" "regulatory_worm" {
  bucket                  = aws_s3_bucket.regulatory_worm.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "regulatory_worm" {
  bucket = aws_s3_bucket.regulatory_worm.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "regulatory_worm" {
  bucket = aws_s3_bucket.regulatory_worm.id
  rule {
    apply_server_side_encryption_by_default {
      kms_master_key_id = aws_kms_key.complyr.arn
      sse_algorithm     = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_object_lock_configuration" "regulatory_worm" {
  bucket = aws_s3_bucket.regulatory_worm.id
  rule {
    default_retention {
      mode  = "COMPLIANCE"
      years = var.worm_retention_years
    }
  }
}

# ── 180-Day CERT-In Log Group (India Region) ──────────────────────────────────
resource "aws_cloudwatch_log_group" "complyr_api" {
  name              = "/complyr/${var.environment}/api"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.complyr.arn
}

# ── Secrets Manager Placeholders (populate values out-of-band) ────────────────
locals {
  secret_names = [
    "complyr/${var.environment}/database_url",
    "complyr/${var.environment}/redis_url",
    "complyr/${var.environment}/prag_redaction_secret",
    "complyr/${var.environment}/nvidia_api_key",
  ]
}

resource "aws_secretsmanager_secret" "complyr" {
  for_each   = toset(local.secret_names)
  name       = each.value
  kms_key_id = aws_kms_key.complyr.arn
}
