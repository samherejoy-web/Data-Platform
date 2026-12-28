output "values" {
  description = "The values for deploy/helm/prooflead/values-aws.yaml"
  value = {
    PL_S3_REGION = var.region
    PL_S3_BUCKET = aws_s3_bucket.files.bucket
    PL_KEY_ID    = aws_kms_key.data.arn
    role_arn     = aws_iam_role.app.arn
    cidr         = module.network.vpc_cidr_block
  }
}

# Use these to make the Kubernetes secret. Read one with: terraform output -raw NAME
output "database_admin_url" {
  value     = "postgresql://prooflead:${random_password.database.result}@${aws_db_instance.main.endpoint}/prooflead?sslmode=require"
  sensitive = true
}

output "opensearch_url" {
  value     = "https://prooflead:${random_password.search.result}@${aws_opensearch_domain.main.endpoint}"
  sensitive = true
}

output "redis_url" {
  value     = "rediss://:${random_password.cache.result}@${aws_elasticache_replication_group.main.primary_endpoint_address}:6379/0"
  sensitive = true
}
