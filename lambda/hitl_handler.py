"""
hitl_handler.py
Human-in-the-Loop (HITL) for high-risk claims.
- Assign approver
- Send approval request
- Check status
- Handle timeout
"""

import json
import os
import logging
import time
import boto3
from typing import Dict, Any
from urllib.parse import urlencode

from utils.dynamodb_client import (
    get_claim, update_claim_status, assign_approver, get_pending_approvals
)
from utils.notification_client import notify_approver_fraud

# AWS Clients
dynamodb = boto3.resource('dynamodb')
apigw = boto3.client('apigatewaymanagementapi')

# Environment
APPROVERS_TABLE = os.environ['APPROVERS_TABLE']
API_ENDPOINT = os.environ['APPROVAL_API_ENDPOINT']  # e.g., https://abc123.execute-api.region.amazonaws.com/prod
HITL_TIMEOUT_SECONDS = 48 * 3600  # 48 hours

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: Dict, context) -> Dict[str, Any]:
    """
    Step Functions task: HITL actions.
    Input:
      - action: "ASSIGN_APPROVER" or "CHECK_STATUS"
      - claim_id
      - reason (optional)
      - fraud_score (optional)
    """
    action = event["action"]
    claim_id = event["claim_id"]

    if action == "ASSIGN_APPROVER":
        return _assign_approver_and_notify(event)
    elif action == "CHECK_STATUS":
        return _check_approval_status(claim_id)
    else:
        raise ValueError(f"Unknown HITL action: {action}")


def _assign_approver_and_notify(event: Dict) -> Dict:
    """Assign approver and send notification."""
    claim_id = event["claim_id"]
    reason = event.get("reason", "HIGH_RISK")
    fraud_score = event.get("fraud_score", 0)

    claim = get_claim(claim_id)
    if not claim:
        raise ValueError(f"Claim {claim_id} not found")

    # 1. Pick approver (round-robin or load-balanced)
    approver = _get_next_approver()
    if not approver:
        raise RuntimeError("No approvers available")

    approver_id = approver["approver_id"]
    approver_email = approver["email"]
    approver_phone = approver.get("phone")

    # 2. Generate secure approval URL
    approval_token = _generate_approval_token(claim_id, approver_id)
    approval_url = f"{API_ENDPOINT}/approve?{urlencode({'token': approval_token})}"

    # 3. Update claim
    assign_approver(claim_id, approver_id, approver_email)

    # 4. Notify approver
    notify_approver_fraud(
        claim_id=claim_id,
        fraud_score=fraud_score,
        customer_email=claim.get("customer_email", "N/A"),
        amount=claim.get("estimated_amount", 0),
        approver_email=approver_email,
        approval_url=approval_url
    )

    logger.info(f"Approver {approver_id} assigned to claim {claim_id}")

    return {
        "approver_id": approver_id,
        "approval_url": approval_url,
        "timeout_seconds": HITL_TIMEOUT_SECONDS,
        "assigned_at": int(time.time())
    }


def _check_approval_status(claim_id: str) -> Dict:
    """Check if approver has made a decision."""
    claim = get_claim(claim_id)
    if not claim:
        raise ValueError(f"Claim {claim_id} not found")

    approver_status = claim.get("approver_status", "PENDING")

    if approver_status == "APPROVED":
        return {
            "decision": "APPROVED",
            "reason": claim.get("approval_reason", "Approved by human reviewer"),
            "approved_by": claim.get("assigned_approver_id")
        }
    elif approver_status == "REJECTED":
        return {
            "decision": "REJECTED",
            "reason": claim.get("rejection_reason", "Rejected by human reviewer"),
            "rejected_by": claim.get("assigned_approver_id")
        }
    else:
        # Still pending
        return {
            "decision": "PENDING",
            "timeout_seconds": HITL_TIMEOUT_SECONDS
        }


def _get_next_approver() -> Dict:
    """Simple round-robin from approvers table."""
    table = dynamodb.Table(APPROVERS_TABLE)
    try:
        response = table.scan(Limit=5)  # Small demo table
        approvers = response["Items"]
        if not approvers:
            return None
        # Pick first for demo
        return approvers[0]
    except Exception as e:
        logger.error(f"Failed to get approver: {e}")
        return None


def _generate_approval_token(claim_id: str, approver_id: str) -> str:
    """Generate short-lived signed token (in prod: use JWT + KMS)."""
    import hashlib
    import hmac
    import base64

    payload = f"{claim_id}|{approver_id}|{int(time.time() + HITL_TIMEOUT_SECONDS)}"
    secret = os.environ.get("APPROVAL_SECRET", "demo-secret-change-in-prod")
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(f"{payload}|{signature.hex()}".encode()).decode()
    return token