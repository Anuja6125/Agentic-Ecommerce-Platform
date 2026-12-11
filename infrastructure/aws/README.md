# AWS Mumbai (`ap-south-1`) Deployment Target

This directory holds infrastructure artifacts for deploying the Agentic Commerce Platform MVP to **AWS Mumbai (`ap-south-1`)**, ensuring Indian data residency (RBI payment data localization & DPDP Act alignment) and low latency for Indian consumers and UPI rails.

## Target MVP Topology (`ap-south-1`)

- **Ingress & TLS**: Amazon CloudFront + AWS WAF + Application Load Balancer (HTTPS with ACM).
- **Compute**: Amazon ECS on AWS Fargate running two initial services:
  - `frontend` (Next.js 15 standalone container)
  - `backend` (FastAPI modular monolith container, auto-scaled by CPU/request count)
- **Database**: Amazon RDS for PostgreSQL 16 (Multi-AZ for staging/prod, Single-AZ for MVP demo) with the `pgvector` extension enabled and private subnet placement.
- **Cache & Sessions**: Amazon ElastiCache for Redis (Valkey/Redis 7) in private subnets.
- **Secrets & Config**: AWS Secrets Manager + SSM Parameter Store injected into ECS task definitions (zero secrets in Git or container images).
- **Observability**: Amazon CloudWatch Logs (JSON structured logs from FastAPI), X-Ray / OpenTelemetry traces, and health checks mapped to `/health/live`, `/health/ready`, and `/api/health`.

## Future Microservice Extraction Path

Because each of the 8 backend modules owns its own FastAPI router, Pydantic contract, and PostgreSQL schema (`gateway`, `memory`, `catalog`, `commerce`, `ledger`, `payments`), high-load modules such as `hybrid_catalog_search`, `multi_agent_orchestrator`, or `payment_settlement` can be split into independent ECS services behind ALB path routing or AWS Cloud Map service discovery without changing frontend contracts.
