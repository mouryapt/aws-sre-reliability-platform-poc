terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

variable "aws_region" {
  description = "AWS region for deployment"
  type        = string
  default     = "eu-west-2"
}

variable "cluster_name" {
  description = "EKS cluster name"
  type        = string
  default     = "sre-reliability-platform"
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "production"
}

# ── VPC ────────────────────────────────────────────────────────────────────────

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.0"

  name = "${var.cluster_name}-vpc"
  cidr = "10.0.0.0/16"

  azs             = ["${var.aws_region}a", "${var.aws_region}b", "${var.aws_region}c"]
  private_subnets = ["10.0.1.0/24", "10.0.2.0/24", "10.0.3.0/24"]
  public_subnets  = ["10.0.101.0/24", "10.0.102.0/24", "10.0.103.0/24"]

  enable_nat_gateway   = true
  single_nat_gateway   = false
  enable_dns_hostnames = true

  public_subnet_tags = {
    "kubernetes.io/role/elb" = 1
  }

  private_subnet_tags = {
    "kubernetes.io/role/internal-elb" = 1
  }

  tags = {
    Environment = var.environment
    ManagedBy   = "terraform"
    Project     = "sre-reliability-platform"
  }
}

# ── EKS Cluster ────────────────────────────────────────────────────────────────

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.0"

  cluster_name    = var.cluster_name
  cluster_version = "1.29"

  vpc_id                         = module.vpc.vpc_id
  subnet_ids                     = module.vpc.private_subnets
  cluster_endpoint_public_access = true

  eks_managed_node_groups = {
    general = {
      min_size     = 2
      max_size     = 6
      desired_size = 3

      instance_types = ["t3.medium"]
      capacity_type  = "ON_DEMAND"

      labels = {
        role = "general"
      }

      tags = {
        Environment = var.environment
      }
    }
  }

  tags = {
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

# ── SNS Topic for Incident Alerts ─────────────────────────────────────────────

resource "aws_sns_topic" "incident_alerts" {
  name = "${var.cluster_name}-incident-alerts"

  tags = {
    Environment = var.environment
    Purpose     = "incident-remediation"
  }
}

# ── Lambda IAM Role ────────────────────────────────────────────────────────────

resource "aws_iam_role" "lambda_incident_role" {
  name = "${var.cluster_name}-lambda-incident-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "lambda_incident_policy" {
  name = "${var.cluster_name}-lambda-incident-policy"
  role = aws_iam_role.lambda_incident_role.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:*"
      },
      {
        Effect = "Allow"
        Action = [
          "ec2:DescribeInstances",
          "ec2:RebootInstances",
          "autoscaling:DescribeAutoScalingGroups",
          "autoscaling:SetDesiredCapacity",
          "autoscaling:TerminateInstanceInAutoScalingGroup",
          "ssm:SendCommand",
          "ssm:GetCommandInvocation",
          "cloudwatch:GetMetricStatistics",
          "cloudwatch:DescribeAlarms",
          "sns:Publish"
        ]
        Resource = "*"
      }
    ]
  })
}

# ── Lambda Function: Incident Auto-Remediation ────────────────────────────────

data "archive_file" "lambda_zip" {
  type        = "zip"
  source_file = "${path.module}/../src/incident_automation.py"
  output_path = "${path.module}/lambda_incident_automation.zip"
}

resource "aws_lambda_function" "incident_automation" {
  filename         = data.archive_file.lambda_zip.output_path
  function_name    = "${var.cluster_name}-incident-automation"
  role             = aws_iam_role.lambda_incident_role.arn
  handler          = "incident_automation.lambda_handler"
  runtime          = "python3.11"
  source_code_hash = data.archive_file.lambda_zip.output_base64sha256
  timeout          = 300

  environment {
    variables = {
      ENVIRONMENT     = var.environment
      CLUSTER_NAME    = var.cluster_name
      SNS_TOPIC_ARN   = aws_sns_topic.incident_alerts.arn
    }
  }

  tags = {
    Environment = var.environment
    Purpose     = "incident-remediation"
  }
}

resource "aws_lambda_permission" "allow_sns" {
  statement_id  = "AllowSNSTrigger"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.incident_automation.function_name
  principal     = "sns.amazonaws.com"
  source_arn    = aws_sns_topic.incident_alerts.arn
}

resource "aws_sns_topic_subscription" "lambda_subscription" {
  topic_arn = aws_sns_topic.incident_alerts.arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.incident_automation.arn
}

# ── CloudWatch Alarms (SLO-based) ─────────────────────────────────────────────

resource "aws_cloudwatch_metric_alarm" "api_error_rate_critical" {
  alarm_name          = "${var.cluster_name}-api-error-rate-critical"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "5XXError"
  namespace           = "AWS/ApiGateway"
  period              = 60
  statistic           = "Average"
  threshold           = 0.01
  alarm_description   = "API error rate exceeds 1% — SLO breach risk"
  alarm_actions       = [aws_sns_topic.incident_alerts.arn]
  ok_actions          = [aws_sns_topic.incident_alerts.arn]

  dimensions = {
    Stage = "prod"
  }

  tags = {
    Environment = var.environment
    SLO         = "error-rate"
    Severity    = "critical"
  }
}

resource "aws_cloudwatch_metric_alarm" "api_latency_p99" {
  alarm_name          = "${var.cluster_name}-api-latency-p99"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 3
  metric_name         = "IntegrationLatency"
  namespace           = "AWS/ApiGateway"
  period              = 60
  extended_statistic  = "p99"
  threshold           = 500
  alarm_description   = "API p99 latency exceeds 500ms SLO target"
  alarm_actions       = [aws_sns_topic.incident_alerts.arn]

  dimensions = {
    Stage = "prod"
  }

  tags = {
    Environment = var.environment
    SLO         = "latency"
    Severity    = "warning"
  }
}

resource "aws_cloudwatch_metric_alarm" "eks_node_cpu_saturation" {
  alarm_name          = "${var.cluster_name}-node-cpu-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 5
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  period              = 60
  statistic           = "Average"
  threshold           = 85
  alarm_description   = "EKS node CPU utilisation > 85% — scale-out may be required"
  alarm_actions       = [aws_sns_topic.incident_alerts.arn]

  tags = {
    Environment = var.environment
    Severity    = "warning"
  }
}

# ── CloudWatch Dashboard ───────────────────────────────────────────────────────

resource "aws_cloudwatch_dashboard" "slo_dashboard" {
  dashboard_name = "${var.cluster_name}-slo-dashboard"

  dashboard_body = jsonencode({
    widgets = [
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "API Error Rate (SLO: < 0.1%)"
          metrics = [
            ["AWS/ApiGateway", "5XXError", "Stage", "prod"]
          ]
          period = 60
          stat   = "Average"
          view   = "timeSeries"
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "API Latency p99 (SLO: < 500ms)"
          metrics = [
            ["AWS/ApiGateway", "IntegrationLatency", "Stage", "prod", { stat = "p99" }]
          ]
          period = 60
          view   = "timeSeries"
        }
      }
    ]
  })
}

# ── Outputs ────────────────────────────────────────────────────────────────────

output "cluster_name" {
  description = "EKS cluster name"
  value       = module.eks.cluster_name
}

output "cluster_endpoint" {
  description = "EKS cluster endpoint"
  value       = module.eks.cluster_endpoint
  sensitive   = true
}

output "lambda_function_arn" {
  description = "Incident automation Lambda ARN"
  value       = aws_lambda_function.incident_automation.arn
}

output "sns_topic_arn" {
  description = "Incident alerts SNS topic ARN"
  value       = aws_sns_topic.incident_alerts.arn
}
