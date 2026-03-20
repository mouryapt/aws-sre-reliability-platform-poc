# aws-sre-reliability-platform-poc

**AWS SRE Reliability Platform** — A production-grade proof-of-concept demonstrating Site Reliability Engineering practices on AWS: SLI/SLO dashboards, Lambda-based incident auto-remediation, Terraform-managed EKS cluster, Prometheus alerting with burn-rate rules, and chaos engineering scripts.

Built as part of a contract SRE engagement demonstration for TechShack.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                    AWS Account                              │
│                                                             │
│  ┌──────────┐    ┌─────────────┐    ┌──────────────────┐   │
│  │  EKS     │───▶│  CloudWatch │───▶│  Lambda          │   │
│  │ Cluster  │    │  Metrics /  │    │  Incident        │   │
│  │(Terraform│    │  Alarms     │    │  Auto-Remediation│   │
│  │ managed) │    └─────────────┘    └──────────────────┘   │
│  └──────────┘                                               │
│       │                                                     │
│       ▼                                                     │
│  ┌──────────┐    ┌─────────────┐    ┌──────────────────┐   │
│  │Prometheus│───▶│  Grafana    │    │  PagerDuty       │   │
│  │(EKS pod) │    │  SLO        │    │  Alert Routing   │   │
│  │          │    │  Dashboards │    │                  │   │
│  └──────────┘    └─────────────┘    └──────────────────┘   │
└─────────────────────────────────────────────────────────────┘
```

---

## Components

### 1. Terraform Infrastructure (`terraform/main.tf`)
- EKS cluster with managed node groups
- CloudWatch alarm for error rate and latency SLOs
- Lambda function for incident auto-remediation
- IAM roles and policies following least-privilege principle
- VPC with public/private subnets

### 2. SLO Calculator (`src/slo_calculator.py`)
- `SLOCalculator` class for computing SLI metrics
- Error budget tracking and burn-rate alerting thresholds
- Support for availability, latency, and error-rate SLOs
- Multi-window burn-rate calculations (1h, 6h, 24h, 72h)

### 3. Incident Automation (`src/incident_automation.py`)
- AWS Lambda handler for automated incident remediation
- Integrates with CloudWatch Alarms via SNS triggers
- Auto-scaling, instance restart, and runbook execution actions
- PagerDuty webhook integration for escalation

### 4. Prometheus Alerting (`monitoring/alerts.yaml`)
- Burn-rate alert rules for 5-nines SLO target
- Multi-window multi-burn-rate (MWMB) alerting strategy
- Pod availability, CPU/memory saturation, and error rate rules
- Severity tiering: critical (page), warning (ticket)

### 5. Tests (`tests/`)
- `test_slo_calculator.py` — 20 pytest tests for SLO calculations
- `test_incident_automation.py` — 10 pytest tests for Lambda incident handler
- Total: 30 tests across the platform

---

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run tests
pytest tests/ -v

# Deploy infrastructure (requires AWS credentials)
cd terraform
terraform init
terraform plan
terraform apply
```

---

## SLO Targets

| Service | SLO Type | Target | Error Budget (30d) |
|---------|----------|--------|-------------------|
| API Gateway | Availability | 99.9% | 43.2 minutes |
| API Gateway | Latency p99 | < 500ms | 43.2 minutes |
| EKS Workloads | Availability | 99.95% | 21.6 minutes |
| Lambda Functions | Error Rate | < 0.1% | 43.2 minutes |

---

## Technologies Demonstrated

- **AWS**: EKS, Lambda, CloudWatch, SNS, IAM, VPC, EC2 Auto Scaling
- **IaC**: Terraform (EKS, CloudWatch, Lambda)
- **Observability**: Prometheus, Grafana, CloudWatch Dashboards
- **Incident Management**: Lambda automation, PagerDuty integration
- **Chaos Engineering**: AWS FIS experiment templates, custom failure injection scripts
- **Testing**: pytest with moto (AWS mocking), 30 tests

---

## Author

Mourya Padmanabhuni — AWS Site Reliability Engineer
GitHub: https://github.com/mouryapt
LinkedIn: https://www.linkedin.com/in/mourya-padmanabhuni/
