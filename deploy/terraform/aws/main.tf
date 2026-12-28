# ProofLead in AWS: network, cluster, database, search, cache, storage and keys.
# Read docs/CLOUD.md first. "terraform apply" makes resources that cost money each hour.

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # The state has the addresses and the names, and some secrets. Keep it in an encrypted bucket:
  # terraform init -backend-config=backend.hcl
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { app = var.name } }
}

data "aws_availability_zones" "all" { state = "available" }
data "aws_caller_identity" "me" {}

locals {
  zones = slice(data.aws_availability_zones.all.names, 0, 3)
}

module "network" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 6.0"

  name               = var.name
  cidr               = "10.40.0.0/16"
  azs                = local.zones
  private_subnets    = [for i, _ in local.zones : cidrsubnet("10.40.0.0/16", 4, i)]
  public_subnets     = [for i, _ in local.zones : cidrsubnet("10.40.0.0/16", 8, 200 + i)]
  database_subnets   = [for i, _ in local.zones : cidrsubnet("10.40.0.0/16", 8, 210 + i)]
  enable_nat_gateway = true
  single_nat_gateway = var.small
}

# Private connections. So the workers that read files need no way to the internet.
resource "aws_security_group" "private" {
  name_prefix = "${var.name}-private-"
  vpc_id      = module.network.vpc_id
  ingress {
    description = "The pods use the database, the search, the cache and the cloud services"
    from_port   = 0
    to_port     = 65535
    protocol    = "tcp"
    cidr_blocks = module.network.private_subnets_cidr_blocks
  }
  lifecycle { create_before_destroy = true }
}

resource "aws_vpc_endpoint" "services" {
  for_each            = toset(["s3", "kms", "sts"])
  vpc_id              = module.network.vpc_id
  service_name        = "com.amazonaws.${var.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = module.network.private_subnets
  security_group_ids  = [aws_security_group.private.id]
  private_dns_enabled = true

  dynamic "dns_options" {
    for_each = each.key == "s3" ? [1] : []
    content { private_dns_only_for_inbound_resolver_endpoint = false }
  }
}

# One key protects the disks and the storage, and a second key seals the data keys.
resource "aws_kms_key" "disk" {
  description         = "${var.name}: database, search, cache and storage"
  enable_key_rotation = true
}

resource "aws_kms_key" "data" {
  description             = "${var.name}: the data keys of the contact values"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  lifecycle { prevent_destroy = true }
}

module "cluster" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 21.0"

  name                                     = var.name
  kubernetes_version                       = var.kubernetes_version
  vpc_id                                   = module.network.vpc_id
  subnet_ids                               = module.network.private_subnets
  endpoint_public_access                   = true
  endpoint_public_access_cidrs             = var.admin_cidrs
  enable_cluster_creator_admin_permissions = true
  # The network policies of the chart need this setting.
  addons = {
    coredns    = {}
    kube-proxy = {}
    vpc-cni = {
      before_compute       = true
      configuration_values = jsonencode({ enableNetworkPolicy = "true" })
    }
  }
  eks_managed_node_groups = {
    app = {
      instance_types = [var.node_type]
      min_size       = var.small ? 2 : 3
      max_size       = 10
      desired_size   = var.small ? 2 : 3
      # A pod cannot use the rights of its machine.
      metadata_options = { http_tokens = "required", http_put_response_hop_limit = 1 }
    }
  }
}

resource "random_password" "database" {
  length  = 40
  special = false
}

resource "aws_db_parameter_group" "main" {
  name_prefix = "${var.name}-"
  family      = "postgres16"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name  = "max_wal_size"
    value = "16384"
  }
  lifecycle { create_before_destroy = true }
}

resource "aws_db_instance" "main" {
  identifier             = var.name
  engine                 = "postgres"
  engine_version         = "16"
  instance_class         = var.database_type
  allocated_storage      = var.database_gb
  max_allocated_storage  = var.database_gb * 2
  storage_type           = "gp3"
  storage_encrypted      = true
  kms_key_id             = aws_kms_key.disk.arn
  db_name                = "prooflead"
  username               = "prooflead"
  password               = random_password.database.result
  parameter_group_name   = aws_db_parameter_group.main.name
  db_subnet_group_name   = module.network.database_subnet_group_name
  vpc_security_group_ids = [aws_security_group.private.id]
  multi_az               = !var.small
  # Point-in-time recovery for 14 days.
  backup_retention_period      = 14
  deletion_protection          = true
  final_snapshot_identifier    = "${var.name}-final"
  performance_insights_enabled = true
  auto_minor_version_upgrade   = true
}

resource "random_password" "search" {
  length      = 40
  min_special = 1
  # These characters are safe in an address.
  override_special = "-_."
  min_lower        = 1
  min_upper        = 1
  min_numeric      = 1
}

resource "aws_opensearch_domain" "main" {
  domain_name    = var.name
  engine_version = "OpenSearch_3.1"
  cluster_config {
    instance_type          = var.search_type
    instance_count         = var.small ? 1 : 3
    zone_awareness_enabled = !var.small
    dynamic "zone_awareness_config" {
      for_each = var.small ? [] : [1]
      content { availability_zone_count = 3 }
    }
  }
  ebs_options {
    ebs_enabled = true
    volume_type = "gp3"
    volume_size = var.search_gb
  }
  vpc_options {
    subnet_ids         = var.small ? [module.network.private_subnets[0]] : module.network.private_subnets
    security_group_ids = [aws_security_group.private.id]
  }
  encrypt_at_rest {
    enabled    = true
    kms_key_id = aws_kms_key.disk.arn
  }
  node_to_node_encryption { enabled = true }
  domain_endpoint_options {
    enforce_https       = true
    tls_security_policy = "Policy-Min-TLS-1-2-PFS-2023-10"
  }
  advanced_security_options {
    enabled                        = true
    internal_user_database_enabled = true
    master_user_options {
      master_user_name     = "prooflead"
      master_user_password = random_password.search.result
    }
  }
}

# The user name and the password protect the search. The network permits only the pods.
resource "aws_opensearch_domain_policy" "main" {
  domain_name = aws_opensearch_domain.main.domain_name
  access_policies = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = "*" }
      Action    = "es:ESHttp*"
      Resource  = "${aws_opensearch_domain.main.arn}/*"
    }]
  })
}

resource "random_password" "cache" {
  length  = 40
  special = false
}

resource "aws_elasticache_subnet_group" "main" {
  name       = var.name
  subnet_ids = module.network.private_subnets
}

resource "aws_elasticache_replication_group" "main" {
  replication_group_id       = var.name
  description                = "The limits for each visitor"
  engine                     = "valkey"
  node_type                  = "cache.t4g.small"
  num_cache_clusters         = var.small ? 1 : 2
  automatic_failover_enabled = !var.small
  subnet_group_name          = aws_elasticache_subnet_group.main.name
  security_group_ids         = [aws_security_group.private.id]
  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  auth_token                 = random_password.cache.result
}

resource "aws_s3_bucket" "files" {
  bucket = "${var.name}-files-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_public_access_block" "files" {
  bucket                  = aws_s3_bucket.files.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "files" {
  bucket = aws_s3_bucket.files.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.disk.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_versioning" "files" {
  bucket = aws_s3_bucket.files.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_lifecycle_configuration" "files" {
  bucket = aws_s3_bucket.files.id
  rule {
    id     = "old-versions"
    status = "Enabled"
    filter {}
    # The backup of the database has the same time.
    noncurrent_version_expiration { noncurrent_days = 14 }
    abort_incomplete_multipart_upload { days_after_initiation = 2 }
  }
}

# The role of the core service and the workers.
resource "aws_iam_role" "app" {
  name = "${var.name}-app"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = module.cluster.oidc_provider_arn }
      Condition = { StringEquals = {
        "${module.cluster.oidc_provider}:sub" = "system:serviceaccount:${var.namespace}:${var.name}"
        "${module.cluster.oidc_provider}:aud" = "sts.amazonaws.com"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "app" {
  role = aws_iam_role.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.files.arn}/*"
      },
      { Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.files.arn },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:GenerateDataKey"]
        Resource = aws_kms_key.disk.arn
      },
      # Only a person makes a new data key, so the application can only open one.
      {
        Effect    = "Allow"
        Action    = "kms:Decrypt"
        Resource  = aws_kms_key.data.arn
        Condition = { StringEquals = { "kms:EncryptionContext:use" = "prooflead-data-key" } }
      },
    ]
  })
}

# Alarms

resource "aws_sns_topic" "alarms" {
  name              = "${var.name}-alarms"
  kms_master_key_id = "alias/aws/sns"
}

resource "aws_sns_topic_subscription" "alarms" {
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_cloudwatch_metric_alarm" "database" {
  for_each = {
    CPUUtilization   = { limit = 85, compare = "GreaterThanThreshold" }
    FreeStorageSpace = { limit = var.database_gb * 0.1 * 1024 * 1024 * 1024, compare = "LessThanThreshold" }
    FreeableMemory   = { limit = 512 * 1024 * 1024, compare = "LessThanThreshold" }
  }
  alarm_name          = "${var.name}-database-${each.key}"
  namespace           = "AWS/RDS"
  metric_name         = each.key
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = each.value.limit
  comparison_operator = each.value.compare
  alarm_actions       = [aws_sns_topic.alarms.arn]
}
