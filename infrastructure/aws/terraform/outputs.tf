output "alb_dns_name" {
  description = "Application Load Balancer DNS name (map Route 53 ALIAS record here)."
  value       = aws_lb.main.dns_name
}

output "rds_endpoint" {
  description = "Private Amazon RDS PostgreSQL 16 endpoint in ap-south-1."
  value       = aws_db_instance.postgres.endpoint
}

output "rds_master_secret_arn" {
  description = "AWS-managed Secrets Manager ARN for RDS master credentials."
  value       = aws_db_instance.postgres.master_user_secret[0].secret_arn
}

output "redis_primary_endpoint" {
  description = "Private Amazon ElastiCache Redis 7 endpoint."
  value       = aws_elasticache_replication_group.redis.primary_endpoint_address
}

output "s3_media_bucket" {
  description = "Encrypted S3 bucket for short-lived voice/image uploads."
  value       = aws_s3_bucket.media.bucket
}

output "ecr_backend_url" {
  description = "ECR repository URL for FastAPI backend image."
  value       = aws_ecr_repository.backend.repository_url
}

output "ecr_frontend_url" {
  description = "ECR repository URL for Next.js frontend image."
  value       = aws_ecr_repository.frontend.repository_url
}

output "app_secrets_arn" {
  description = "Secrets Manager ARN for application secrets."
  value       = aws_secretsmanager_secret.app_secrets.arn
}
