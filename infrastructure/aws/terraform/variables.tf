variable "project_name" {
  description = "Project prefix for AWS resources."
  type        = string
  default     = "agentic-commerce"
}

variable "environment" {
  description = "Target deployment environment (staging or production)."
  type        = string
  default     = "staging"

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be either 'staging' or 'production'."
  }
}

variable "aws_region" {
  description = "AWS deployment region (Mumbai for India data residency)."
  type        = string
  default     = "ap-south-1"
}

variable "vpc_cidr" {
  description = "VPC CIDR block."
  type        = string
  default     = "10.42.0.0/16"
}

variable "rds_instance_class" {
  description = "RDS PostgreSQL 16 instance class."
  type        = string
  default     = "db.t4g.medium"
}

variable "rds_allocated_storage_gb" {
  description = "Initial RDS storage in GB."
  type        = number
  default     = 50
}

variable "rds_max_allocated_storage_gb" {
  description = "Autoscaling ceiling for RDS storage in GB."
  type        = number
  default     = 200
}

variable "rds_multi_az" {
  description = "Enable Multi-AZ RDS deployment (recommended true for production)."
  type        = bool
  default     = false
}

variable "rds_backup_retention_days" {
  description = "Automated RDS backup retention in days."
  type        = number
  default     = 7
}

variable "redis_node_type" {
  description = "ElastiCache Redis 7 node type."
  type        = string
  default     = "cache.t4g.small"
}

variable "acm_certificate_arn" {
  description = "Optional ACM TLS certificate ARN in ap-south-1 for HTTPS listener."
  type        = string
  default     = ""
}

variable "cors_origins" {
  description = "Comma-separated allowed HTTPS CORS origins for FastAPI."
  type        = string
  default     = "https://app.example.in"
}

variable "backend_image_tag" {
  description = "Immutable container image tag for backend ECS task."
  type        = string
  default     = "latest"
}

variable "frontend_image_tag" {
  description = "Immutable container image tag for frontend ECS task."
  type        = string
  default     = "latest"
}

variable "backend_desired_count" {
  description = "Desired number of backend ECS Fargate tasks."
  type        = number
  default     = 2
}

variable "frontend_desired_count" {
  description = "Desired number of frontend ECS Fargate tasks."
  type        = number
  default     = 2
}
