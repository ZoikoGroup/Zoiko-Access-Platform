"""Outbound internet rules need a written approval on their line (GHE-18 A-06, DEV-801)."""
from pathlib import Path

import pytest

from foundation import egress_policy

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def test_a_new_wide_aws_egress_rule_is_blocked():
    tf = '''
resource "aws_vpc_security_group_egress_rule" "open" {
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
'''
    assert [line for line, _ in egress_policy.scan_terraform(tf)] == [4]


def test_an_approved_rule_with_a_real_reason_passes_and_a_token_reason_does_not():
    ok = ('resource "aws_vpc_security_group_egress_rule" "a" {\n'
          '  cidr_ipv6 = "::/0" # egress-approved: it calls the payment provider\n}\n')
    assert egress_policy.scan_terraform(ok) == []
    token = ok.replace("it calls the payment provider", "ok")
    assert len(egress_policy.scan_terraform(token)) == 1


def test_egress_blocks_firewalls_and_cloud_run_are_checked_too():
    tf = '''
resource "aws_security_group" "x" {
  ingress {
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_security_group_rule" "y" {
  type        = "egress"
  cidr_blocks = ["0.0.0.0/0"]
}
resource "google_compute_firewall" "z" {
  direction          = "EGRESS"
  destination_ranges = ["0.0.0.0/0"]
}
resource "google_cloud_run_v2_job" "j" {
  vpc_access {
    egress = "ALL_TRAFFIC"
  }
}
'''
    # the ingress line (4) is not outbound; every outbound one is caught
    assert [line for line, _ in egress_policy.scan_terraform(tf)] == [7, 12, 16, 20]


def test_routes_and_ingress_are_not_egress_rules():
    tf = '''
resource "aws_route_table" "public" {
  route {
    cidr_block = "0.0.0.0/0"
  }
}
resource "aws_security_group_rule" "in" {
  type        = "ingress"
  cidr_blocks = ["0.0.0.0/0"]
}
'''
    assert egress_policy.scan_terraform(tf) == []


def test_the_deployment_as_written_passes():
    if not DEPLOY.exists():
        pytest.skip("deploy/ is not visible from here")
    problems = [(path.name, found) for path in sorted(DEPLOY.rglob("*.tf"))
                for found in egress_policy.scan_terraform(path.read_text(encoding="utf-8"))]
    assert problems == []
