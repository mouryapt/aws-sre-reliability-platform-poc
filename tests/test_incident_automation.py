"""
Tests for IncidentRemediator and lambda_handler — incident auto-remediation.
10 tests covering alarm parsing, severity detection, action dispatch, and SNS notification.
"""

import json
import pytest
from unittest.mock import MagicMock, patch
from src.incident_automation import IncidentRemediator, lambda_handler


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_clients():
    return {
        "ec2_client": MagicMock(),
        "autoscaling_client": MagicMock(),
        "ssm_client": MagicMock(),
        "sns_client": MagicMock(),
        "cloudwatch_client": MagicMock()
    }


@pytest.fixture
def remediator(mock_clients):
    return IncidentRemediator(**mock_clients)


@pytest.fixture
def cpu_alarm():
    return {
        "AlarmName": "sre-reliability-platform-node-cpu-high-critical",
        "NewStateValue": "ALARM",
        "NewStateReason": "Threshold crossed",
        "Dimensions": [{"Name": "AutoScalingGroupName", "Value": "sre-reliability-platform-general"}]
    }


@pytest.fixture
def error_rate_alarm():
    return {
        "AlarmName": "sre-reliability-platform-api-error-rate-critical",
        "NewStateValue": "ALARM",
        "NewStateReason": "Error rate exceeded 1%"
    }


@pytest.fixture
def ok_alarm():
    return {
        "AlarmName": "sre-reliability-platform-api-error-rate-critical",
        "NewStateValue": "OK",
        "NewStateReason": "Threshold no longer crossed"
    }


def make_sns_event(alarm_dict):
    return {
        "Records": [
            {
                "EventSource": "aws:sns",
                "Sns": {"Message": json.dumps(alarm_dict)}
            }
        ]
    }


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_parse_alarm_valid_json(remediator, cpu_alarm):
    result = remediator.parse_alarm_from_sns(json.dumps(cpu_alarm))
    assert result["AlarmName"] == cpu_alarm["AlarmName"]


def test_parse_alarm_invalid_json(remediator):
    result = remediator.parse_alarm_from_sns("not-valid-json")
    assert result == {}


def test_get_alarm_severity_critical(remediator):
    assert remediator.get_alarm_severity("my-alarm-critical") == "critical"


def test_get_alarm_severity_warning(remediator):
    assert remediator.get_alarm_severity("my-alarm-warning") == "warning"


def test_get_alarm_severity_unknown(remediator):
    assert remediator.get_alarm_severity("my-alarm-general") == "unknown"


def test_determine_action_cpu_alarm(remediator, cpu_alarm):
    action = remediator.determine_remediation_action(cpu_alarm)
    assert action == "scale_out"


def test_determine_action_error_rate_alarm(remediator, error_rate_alarm):
    action = remediator.determine_remediation_action(error_rate_alarm)
    assert action == "scale_out"


def test_handle_alarm_skips_ok_state(remediator, ok_alarm):
    result = remediator.handle_alarm(ok_alarm)
    assert result["status"] == "skipped"


def test_scale_out_asg_success(remediator, mock_clients):
    mock_clients["autoscaling_client"].describe_auto_scaling_groups.return_value = {
        "AutoScalingGroups": [{
            "DesiredCapacity": 3,
            "MaxSize": 6,
            "AutoScalingGroupName": "test-asg"
        }]
    }
    result = remediator.scale_out_asg("test-asg", increment=2)
    assert result["status"] == "success"
    assert result["new_desired"] == 5


def test_lambda_handler_processes_sns_records(mock_clients):
    with patch("src.incident_automation.boto3") as mock_boto3:
        mock_boto3.client.return_value = MagicMock()
        alarm = {
            "AlarmName": "test-alarm-warning",
            "NewStateValue": "OK"
        }
        event = make_sns_event(alarm)
        response = lambda_handler(event, None)
        assert response["statusCode"] == 200
        body = json.loads(response["body"])
        assert body["processed"] == 1
