terraform {
  required_version = ">= 1.7"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.50" }
  }

  backend "s3" {
    bucket = "tender-intel-tfstate"
    key    = "dev/terraform.tfstate"
    region = "ap-south-1"
  }
}

provider "aws" {
  region = var.region
}

variable "region" { default = "ap-south-1" }
variable "env" { default = "dev" }

resource "aws_s3_bucket" "documents" {
  bucket = "tender-intel-${var.env}-documents"
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_sqs_queue" "queues" {
  for_each                   = toset(["crawl", "parse", "extract", "digest"])
  name                       = "tender-intel-${var.env}-${each.key}"
  visibility_timeout_seconds = 1800
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue" "dlq" {
  for_each = toset(["crawl", "parse", "extract", "digest"])
  name     = "tender-intel-${var.env}-${each.key}-dlq"
}

resource "aws_db_instance" "postgres" {
  identifier          = "tender-intel-${var.env}"
  engine              = "postgres"
  engine_version      = "16"
  instance_class      = "db.t4g.micro"
  allocated_storage   = 20
  storage_encrypted   = true
  db_name             = "tender_intel"
  username            = "tender"
  manage_master_user_password = true
  skip_final_snapshot = var.env != "prod"
  backup_retention_period = var.env == "prod" ? 14 : 1
}
