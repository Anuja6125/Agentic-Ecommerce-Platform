# AWS Mumbai (`ap-south-1`) Deployment Guide

> **Safety Notice**: Do NOT run `terraform apply` or provision billable AWS infrastructure until you have reviewed cost estimates, created your remote Terraform state bucket, and obtained explicit deployment approval.

---

## 1. Prerequisites

- AWS Account with IAM permissions in **`ap-south-1` (Mumbai)** (required for Indian RBI payment localization & DPDP alignment).
- Remote Terraform state S3 bucket (encrypted, versioned) + DynamoDB lock table in `ap-south-1`.
- Registered domain name + ACM TLS certificate issued in `ap-south-1` (for HTTPS listener on ALB).
- Populated secrets in AWS Secrets Manager (never committed to Git or Terraform `.tfvars`):
  - `agentic-commerce-<env>/app-secrets`: `DATABASE_URL`, `OPS_API_KEY`, `INTERNAL_TRACKING_API_KEY`, optional `OPENAI_API_KEY` / `GEMINI_API_KEY` / `SARVAM_API_KEY`
  - `agentic-commerce-<env>/payment-secrets`: Razorpay test/live or Cashfree sandbox/live credentials + webhook secrets
  - `agentic-commerce-<env>/ondc-secrets`: `ONDC_SIGNING_PRIVATE_KEY_B64`, `ONDC_SIGNING_PUBLIC_KEY_B64`, `ONDC_GATEWAY_URL`, `ONDC_REGISTRY_URL`

---

## 2. Switching from Local PostgreSQL to AWS RDS (Environment Variables Only)

No application code changes are required. Set these environment variables in your ECS Task Definition / Secrets Manager:

```env
APP_ENV=staging          # or production
AWS_REGION=ap-south-1
DATABASE_URL=postgresql+asyncpg://agentic_admin:<rds-secret-password>@<rds-endpoint>:5432/agentic_commerce
DB_SSL_MODE=require
REDIS_URL=rediss://<elasticache-primary-endpoint>:6379/0
S3_MEDIA_BUCKET=agentic-commerce-<env>-media-<account-id>
CORS_ORIGINS=https://<your-domain>
```

Before running migrations on a brand-new RDS PostgreSQL 16 instance, enable the two required extensions once using the RDS master user:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
```

---

## 3. Infrastructure Provisioning Workflow (`infrastructure/aws/terraform/`)

1. Configure your remote backend in `infrastructure/aws/terraform/versions.tf`.
2. Copy `terraform.tfvars.example` to `staging.tfvars` (do NOT commit secrets) and set `acm_certificate_arn` and `cors_origins`.
3. Validate and review plan (read-only):
   ```powershell
   cd infrastructure/aws/terraform
   terraform init
   terraform validate
   terraform plan -var-file="staging.tfvars" -out=tfplan
   ```
4. Only after explicit approval:
   ```powershell
   terraform apply tfplan
   ```

---

## 4. Container Build, Push & Database Migration Workflow

1. Build & push immutable images to ECR (`ap-south-1`):
   ```powershell
   aws ecr get-login-password --region ap-south-1 | docker login --username AWS --password-stdin <account-id>.dkr.ecr.ap-south-1.amazonaws.com
   docker build -t <ecr-backend-url>:<git-sha> ./backend
   docker push <ecr-backend-url>:<git-sha>
   docker build --build-arg NEXT_PUBLIC_API_URL=https://<your-domain> -t <ecr-frontend-url>:<git-sha> ./frontend
   docker push <ecr-frontend-url>:<git-sha>
   ```
2. Take a pre-migration manual RDS snapshot (`aws rds create-db-snapshot`).
3. Run Alembic migrations as a one-off ECS Fargate task inside the private app subnets using the newly pushed backend image:
   ```text
   Command override: ["alembic", "upgrade", "head"]
   ```
4. Deploy the updated ECS `backend` and `frontend` services and verify `/health/live`, `/health/ready`, and `/api/health`.

---

## 5. Local Development & Demo Startup Commands

```powershell
# 1. Start local PostgreSQL 16 (pgvector) & Redis 7
docker compose up -d postgres redis

# 2. Apply all 10 migrations & seed demo data (idempotent)
cd backend
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.db.seed

# 3. Start FastAPI backend (port 8000)
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# 4. In a second terminal, start Next.js frontend (port 3000)
cd ..\frontend
npm run build
npm run start
```
