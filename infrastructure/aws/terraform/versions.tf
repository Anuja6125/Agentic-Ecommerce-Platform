terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
  }

  # Configure remote encrypted S3 state in ap-south-1 before running terraform apply:
  # backend "s3" {
  #   bucket         = "<your-tfstate-bucket-ap-south-1>"
  #   key            = "agentic-commerce/staging/terraform.tfstate"
  #   region         = "ap-south-1"
  #   dynamodb_table = "<your-tfstate-lock-table>"
  #   encrypt        = true
  # }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = var.project_name
      Environment = var.environment
      ManagedBy   = "terraform"
      Region      = var.aws_region
    }
  }
}
