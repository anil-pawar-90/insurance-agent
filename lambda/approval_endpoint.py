"""
approval_endpoint.py
API Gateway handler for approver decisions.
URL: GET /approve?token=...&decision=APPROVE|REJECT&reason=...

Validates token, updates claim, resumes Step Functions.
"""

import json
import os
import logging
import time
import hmac
import hashlib
import base64
from urllib.parse import parse_qs
from typing import Dict, Any

import boto3
from utils.dynamodb_client import get_claim, update_claim_status

# AWS Clients
sfn = boto3.client('stepfunctions')
dynamodb = boto3.resource('dynamodb')

# Environment
STATE_MACHINE_ARN = os.environ['STATE_MACHINE_ARN']
APPROVAL_SECRET = os.environ.get("APPROVAL_SECRET", "demo-secret-change-in-prod")
TOKEN_EXPIRY = 48 * 3600  # 48 hours

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: Dict, context) -> Dict[str, Any]:
    """
    HTTP handler for approver decision.
    """
    logger.info(f"Approval event: {json.dumps(event)}")

    try:
        # 1. Parse query parameters
        query = parse_qs(event.get("rawQueryString", ""))
        token = query.get("token", [None])[0]
        decision = query.get("decision", [None])[0]
        reason = query.get("reason", [""])[0]

        if not token or not decision:
            return _html_response(400, "Missing token or decision")

        if decision not in ["APPROVE", "REJECT"]:
            return _html_response(400, "Invalid decision. Use APPROVE or REJECT")

        # 2. Validate token
        payload = _validate_token(token)
        if not payload:
            return _html_response(403, "Invalid or expired token")

        claim_id, approver_id, expiry = payload
        if time.time() > expiry:
            return _html_response(403, "Approval link expired")

        # 3. Load claim
        claim = get_claim(claim_id)
        if not claim:
            return _html_response(404, "Claim not found")

        if claim.get("assigned_approver_id") != approver_id:
            return _html_response(403, "Not authorized for this claim")

        if claim.get("approver_status") in ["APPROVED", "REJECTED"]:
            return _html_response(200, f"Claim already {claim['approver_status'].lower()}")

        # 4. Update claim
        status = "APPROVED" if decision == "APPROVE" else "REJECTED"
        updates = {
            "approver_status": status,
            "approval_decision_at": int(time.time() * 1000),
            "approval_reason": reason or f"Manually {status.lower()} by approver"
        }
        update_claim_status(claim_id, status, updates)

        # 5. Resume Step Functions (send task success)
        execution_name = f"claim-{claim_id}"
        try:
            sfn.send_task_success(
                taskToken=claim.get("stepfunctions_task_token", ""),
                output=json.dumps({
                    "decision": status,
                    "reason": updates["approval_reason"],
                    "approved_by": approver_id
                })
            )
        except sfn.exceptions.InvalidToken:
            logger.warning("Task token missing or expired — workflow may continue via polling")

        # 6. Return confirmation
        action = "approved" if decision == "APPROVE" else "rejected"
        return _html_response(
            200,
            f"<h2>Claim {action.upper()}!</h2>"
            f"<p>Claim <strong>{claim_id}</strong> has been <strong>{action}</strong>.</p>"
            f"<p>Reason: {reason or 'None provided'}</p>"
            f"<hr><small>Approval by {approver_id}</small>"
        )

    except Exception as e:
        logger.error(f"Approval failed: {e}", exc_info=True)
        return _html_response(500, "Internal error")


def _validate_token(token: str) -> tuple:
    """
    Validate signed token: claim_id|approver_id|expiry|signature
    Returns (claim_id, approver_id, expiry) or None
    """
    try:
        decoded = base64.urlsafe_b64decode(token).decode()
        parts = decoded.split("|")
        if len(parts) != 4:
            return None

        payload, signature = "|".join(parts[:3]), parts[3]
        expected = hmac.new(
            APPROVAL_SECRET.encode(),
            payload.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(signature, expected):
            return None

        claim_id, approver_id, expiry_str = parts[:3]
        expiry = int(expiry_str)
        return claim_id, approver_id, expiry

    except Exception:
        return None


def _html_response(status_code: int, body: str) -> Dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "text/html",
            "Cache-Control": "no-store"
        },
        "body": f"""
        <!DOCTYPE html>
        <html><head><title>Claim Decision</title>
        <style>body {{ font-family: Arial; padding: 2rem; text-align: center; }}</style>
        </head><body>
        {body}
        </body></html>
        """
    }