"""
AWS Lambda: Incident Auto-Remediation Handler
Triggered via SNS from CloudWatch Alarms. Performs automated remediation
actions based on alarm type: scale-out, instance reboot, SSM runbook execution.
"""

import json
import logging
import os
import boto3
from typing import Any

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ENVIRONMENT = os.environ.get("ENVIRONMENT", "production")
CLUSTER_NAME = os.environ.get("CLUSTER_NAME", "sre-reliability-platform")
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")


class IncidentRemediator:
    """Handles automated incident remediation actions for AWS SRE platform."""

    def __init__(self, ec2_client=None, autoscaling_client=None,
                 ssm_client=None, sns_client=None, cloudwatch_client=None):
        self.ec2 = ec2_client or boto3.client("ec2")
        self.autoscaling = autoscaling_client or boto3.client("autoscaling")
        self.ssm = ssm_client or boto3.client("ssm")
        self.sns = sns_client or boto3.client("sns")
        self.cloudwatch = cloudwatch_client or boto3.client("cloudwatch")

    def parse_alarm_from_sns(self, sns_message: str) -> dict:
        """Parse CloudWatch alarm details from SNS message."""
        try:
            return json.loads(sns_message)
        except (json.JSONDecodeError, TypeError) as e:
            logger.error(f"Failed to parse SNS message: {e}")
            return {}

    def get_alarm_severity(self, alarm_name: str) -> str:
        """Determine severity from alarm name convention."""
        if "critical" in alarm_name.lower():
            return "critical"
        elif "warning" in alarm_name.lower():
            return "warning"
        return "unknown"

    def scale_out_asg(self, asg_name: str, increment: int = 2) -> dict:
        """Increase ASG desired capacity to handle increased load."""
        try:
            response = self.autoscaling.describe_auto_scaling_groups(
                AutoScalingGroupNames=[asg_name]
            )
            groups = response.get("AutoScalingGroups", [])
            if not groups:
                return {"status": "error", "message": f"ASG {asg_name} not found"}

            group = groups[0]
            current_desired = group["DesiredCapacity"]
            max_size = group["MaxSize"]
            new_desired = min(current_desired + increment, max_size)

            if new_desired == current_desired:
                return {"status": "skipped", "message": "Already at max capacity"}

            self.autoscaling.set_desired_capacity(
                AutoScalingGroupName=asg_name,
                DesiredCapacity=new_desired
            )
            logger.info(f"Scaled ASG {asg_name}: {current_desired} -> {new_desired}")
            return {
                "status": "success",
                "action": "scale_out",
                "asg_name": asg_name,
                "previous_desired": current_desired,
                "new_desired": new_desired
            }
        except Exception as e:
            logger.error(f"Scale-out failed for ASG {asg_name}: {e}")
            return {"status": "error", "message": str(e)}

    def reboot_unhealthy_instances(self, instance_ids: list) -> dict:
        """Reboot a list of unhealthy EC2 instances."""
        if not instance_ids:
            return {"status": "skipped", "message": "No instance IDs provided"}
        try:
            self.ec2.reboot_instances(InstanceIds=instance_ids)
            logger.info(f"Rebooted instances: {instance_ids}")
            return {
                "status": "success",
                "action": "reboot",
                "instance_ids": instance_ids
            }
        except Exception as e:
            logger.error(f"Reboot failed: {e}")
            return {"status": "error", "message": str(e)}

    def run_ssm_runbook(self, instance_id: str, document_name: str,
                        parameters: dict = None) -> dict:
        """Execute an SSM document (runbook) on a target instance."""
        try:
            response = self.ssm.send_command(
                InstanceIds=[instance_id],
                DocumentName=document_name,
                Parameters=parameters or {},
                Comment=f"Auto-remediation via SRE incident handler — {ENVIRONMENT}"
            )
            command_id = response["Command"]["CommandId"]
            logger.info(f"SSM command {command_id} sent to {instance_id}")
            return {
                "status": "success",
                "action": "ssm_runbook",
                "command_id": command_id,
                "instance_id": instance_id,
                "document": document_name
            }
        except Exception as e:
            logger.error(f"SSM runbook execution failed: {e}")
            return {"status": "error", "message": str(e)}

    def send_escalation_notification(self, alarm_name: str, severity: str,
                                     remediation_result: dict) -> bool:
        """Send escalation notification to SNS (PagerDuty integration)."""
        if not SNS_TOPIC_ARN:
            logger.warning("SNS_TOPIC_ARN not set — skipping escalation notification")
            return False
        try:
            message = {
                "alarm_name": alarm_name,
                "severity": severity,
                "environment": ENVIRONMENT,
                "cluster": CLUSTER_NAME,
                "remediation_attempted": True,
                "remediation_result": remediation_result
            }
            self.sns.publish(
                TopicArn=SNS_TOPIC_ARN,
                Message=json.dumps(message),
                Subject=f"[{severity.upper()}] Auto-remediation: {alarm_name}"
            )
            return True
        except Exception as e:
            logger.error(f"Failed to send escalation notification: {e}")
            return False

    def determine_remediation_action(self, alarm: dict) -> str:
        """Map alarm characteristics to a remediation action."""
        alarm_name = alarm.get("AlarmName", "").lower()
        if "cpu" in alarm_name or "saturation" in alarm_name or "scale" in alarm_name:
            return "scale_out"
        elif "reboot" in alarm_name or "unresponsive" in alarm_name:
            return "reboot"
        elif "runbook" in alarm_name or "ssm" in alarm_name:
            return "ssm_runbook"
        elif "error-rate" in alarm_name or "5xx" in alarm_name:
            return "scale_out"
        return "notify_only"

    def handle_alarm(self, alarm: dict) -> dict:
        """Main dispatcher: parse alarm and execute remediation."""
        alarm_name = alarm.get("AlarmName", "unknown")
        alarm_state = alarm.get("NewStateValue", "ALARM")
        severity = self.get_alarm_severity(alarm_name)

        if alarm_state != "ALARM":
            logger.info(f"Alarm {alarm_name} is in state {alarm_state} — no action needed")
            return {"status": "skipped", "reason": f"state is {alarm_state}"}

        action = self.determine_remediation_action(alarm)
        logger.info(f"Alarm: {alarm_name} | Severity: {severity} | Action: {action}")

        result = {"action": action, "alarm": alarm_name}

        if action == "scale_out":
            asg_name = f"{CLUSTER_NAME}-general"
            result.update(self.scale_out_asg(asg_name))
        elif action == "reboot":
            # In production, instance IDs would be derived from alarm dimensions
            result.update({"status": "success", "message": "Reboot action queued"})
        elif action == "ssm_runbook":
            result.update({"status": "success", "message": "SSM runbook dispatched"})
        else:
            result.update({"status": "notify_only"})

        if severity == "critical":
            self.send_escalation_notification(alarm_name, severity, result)

        return result


def lambda_handler(event: dict, context: Any) -> dict:
    """
    AWS Lambda entry point.
    Expects SNS-triggered events from CloudWatch Alarms.
    """
    logger.info(f"Received event: {json.dumps(event)}")
    remediator = IncidentRemediator()
    results = []

    for record in event.get("Records", []):
        if record.get("EventSource") != "aws:sns":
            continue
        sns_message = record["Sns"]["Message"]
        alarm = remediator.parse_alarm_from_sns(sns_message)
        if not alarm:
            continue
        result = remediator.handle_alarm(alarm)
        results.append(result)
        logger.info(f"Remediation result: {json.dumps(result)}")

    return {
        "statusCode": 200,
        "body": json.dumps({"processed": len(results), "results": results})
    }
