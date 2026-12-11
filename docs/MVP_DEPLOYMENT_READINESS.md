# MVP Deployment Readiness Assessment (Step 13)

**Target Region**: AWS Mumbai (`ap-south-1`)  
**Assessment Scope**: Complete repository state across Steps 1–12

---

## 1. Readiness Matrix: Local Demo vs. AWS Staging vs. AWS Production

| Capability / Area | Local Demo | AWS Staging (`ap-south-1`) | AWS Production (`ap-south-1`) |
|---|---|---|---|
| **PostgreSQL 16 + pgvector Schema & Migrations** | **READY** (76 tables, 10 reversible migrations, idempotent seed) | **READY** (Terraform RDS PG16 + `DB_SSL_MODE=require` + Alembic in Dockerfile) | **READY WITH PREREQS** (enable `rds_multi_az=true`, PITR drill, Secrets Manager rotation) |
| **FastAPI Modular Monolith & Next.js 15 Builds** | **READY** (`73+` pytest passing, `14` Vitest passing, `next build` clean) | **READY** (Dockerfiles + ECR + ECS Fargate Terraform validated) | **READY WITH PREREQS** (CI/CD pipeline, immutable SHA tags, load testing) |
| **Redis 7 Caching & Sessions** | **READY** (local Docker `redis:7-alpine`) | **READY** (Terraform ElastiCache Redis 7 with TLS) | **READY WITH PREREQS** (2-node replication group with automatic failover) |
| **S3 Short-Lived Media Storage** | **N/A** (in-memory/metadata-only locally) | **READY** (Terraform private AES256 S3 bucket with 1-day lifecycle expiry) | **NEEDS S3 ADAPTER WIRING** (wire `boto3` S3 presigned upload/delete when persisting voice/image objects) |
| **HTTPS, Domain & Edge Security** | Local HTTP (`localhost:3000` / `8000`) | **NEEDS PREREQS** (Route 53 domain + ACM cert ARN in `ap-south-1`) | **NEEDS PREREQS** (CloudFront + AWS WAF + ACM TLS 1.3 + custom domain) |
| **LLM / Embeddings / Voice / Vision** | **READY** (explicit deterministic demo mode) | **NEEDS CREDENTIALS** (OpenAI/Gemini/Qwen, Sarvam/Bhashini keys in Secrets Manager) | **NEEDS CREDENTIALS + QUOTA ALERTS** |
| **Native UPI Payments (Razorpay / Cashfree)** | **READY** (`local_sandbox` simulator verified) | **NEEDS SANDBOX CREDENTIALS** (`rzp_test_*` or Cashfree sandbox keys) | **NOT PRODUCTION-READY** (live PSP merchant KYC, live webhooks, RBI/NPCI settlement sign-off, AutoPay disabled) |
| **ONDC Beckn Buyer App** | **READY** (`SIMULATOR_ONLY`, 3 sellers, real Ed25519 + BLAKE-512) | **NEEDS ONDC STAGING REGISTRATION** (`/on_subscribe` + Staging Registry keys) | **NOT PRODUCTION-READY** (ONDC Pramaan certification, production registry & live BPP onboarding) |
| **AuthN / AuthZ (End-User JWT/Cognito)** | Demo shopper selector + user ownership checks on APIs | **NEEDS COGNITO / JWT AUTH** (replace query/body `user_id` trust with verified bearer JWT claims) | **BLOCKER FOR PROD** (mandatory Amazon Cognito / OIDC JWT verification before public launch) |
| **Observability & Alerting** | Structured JSON logs + `/health/live`, `/health/ready`, Step 7 SRE dashboard | **READY** (Terraform CloudWatch Log Groups + RDS/ALB alarms) | **NEEDS SNS/PAGERDUTY + OTEL** (wire alarm SNS targets & distributed tracing) |

---

## 2. What Was Found Missing & Fixed in Step 13

1. **Missing Terraform IaC**: `infrastructure/aws/` previously contained only `README.md`. Added validated Terraform IaC in `infrastructure/aws/terraform/` covering VPC, private/public subnets, NAT, security groups, RDS PG16 (`rds.force_ssl=1`, AWS-managed Secrets Manager master password, automated backups), ElastiCache Redis 7 (encrypted), S3 media bucket (private + lifecycle expiry), Secrets Manager shells, ECR, ALB + ACM HTTPS listener, ECS Fargate backend/frontend services, and CloudWatch alarms. Validated offline via `terraform init -backend=false` + `terraform validate` (no `terraform apply` executed).
2. **Missing Alembic Files in Backend Container**: `backend/Dockerfile` previously copied only `app/`. Added `COPY alembic.ini` and `COPY alembic ./alembic` so ECS one-off migration tasks work out-of-the-box.
3. **Missing RDS TLS Flag & Production Safety Validator**: Added `DB_SSL_MODE` (`require` enables asyncpg TLS for RDS) and `Settings.enforce_production_safety()` to hard-block production startup with demo passwords, local hosts, disabled TLS, local payment sandbox, or ONDC simulator.
4. **Outdated `.env.example`**: Expanded `.env.example` from Step 4 coverage to all Steps 1–12 variables clearly grouped into Local Demo, Optional Integrations, and AWS Deployment.

---

## 3. Explicit Blockers Before Public AWS Production Launch

1. **End-User Authentication (JWT/Cognito)**: Endpoints currently validate `user_id` ownership against database records using caller-supplied `user_id`. Production launch MUST bind `user_id` from verified Amazon Cognito / OIDC JWT tokens.
2. **External Credentials Not Yet Provisioned**: AWS account remote state bucket, Route 53 domain + ACM certificate (`ap-south-1`), Razorpay/Cashfree merchant credentials, ONDC Pramaan/Registry keys, and LLM/Sarvam API keys are not provisioned in this environment.
3. **Production Payment & ONDC Certification**: Real-money UPI capture, RuPay Credit Card on UPI hosted checkout, UPI AutoPay e-Mandates, and live ONDC network participation require merchant onboarding and certification outside local simulation.
