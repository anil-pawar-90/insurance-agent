"""
Compliance & security utilities:
- PII validation
- Consent management
- Audit logging
- Input sanitization
"""

import re
import logging
import json
import time
from typing import Dict, Any, Optional
from botocore.exceptions import ClientError
import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# CloudWatch Logs client for audit trail
cloudwatch_logs = boto3.client('logs')
LOG_GROUP = "/aws/lambda/insurance-claim-audit"
LOG_STREAM = f"audit-{int(time.time())}"

# ========================================
# 1. PII Validation Patterns
# ========================================
EMAIL_REGEX = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')
PHONE_REGEX = re.compile(r'^\+1\d{10}$')  # E.164 US format
POLICY_REGEX = re.compile(r'^POL-\d{8}$')  # Example: POL-20250101
CLAIM_AMOUNT_MAX = 100_000.00  # Demo cap

def validate_email(email: str) -> bool:
    return bool(EMAIL_REGEX.match(email))

def validate_phone(phone: str) -> bool:
    return bool(PHONE_REGEX.match(phone))

def validate_policy_number(policy: str) -> bool:
    return bool(POLICY_REGEX.match(policy))

def validate_claim_amount(amount: float) -> bool:
    return 0 < amount <= CLAIM_AMOUNT_MAX

# ========================================
# 2. Consent Management
# ========================================
def require_consent(claim_data: Dict) -> bool:
    """
    Ensure customer has given consent.
    In demo: expect 'consent_given': True
    """
    consent = claim_data.get("consent_given", False)
    if not consent:
        logger.warning("Consent not provided")
    return consent

def log_consent(claim_id: str, customer_email: str):
    audit_log(
        event="CONSENT_GRANTED",
        claim_id=claim_id,
        customer_email=customer_email,
        details="Customer agreed to data processing and notifications"
    )

# ========================================
# 3. Input Sanitization
# ========================================
def sanitize_text(text: str) -> str:
    """Remove potential XSS/scripting."""
    if not text:
        return ""
    # Remove <script>, HTML tags, null bytes
    sanitized = re.sub(r'<script.*?>.*?</script>', '', text, flags=re.IGNORECASE)
    sanitized = re.sub(r'<.*?>', '', sanitized)
    sanitized = sanitized.replace('\x00', '')
    return sanitized.strip()

def sanitize_claim_input(claim_data: Dict) -> Dict:
    """Sanitize all text fields."""
    safe = claim_data.copy()
    text_fields = ["damage_description", "customer_name", "incident_location"]
    for field in text_fields:
        if field in safe and safe[field]:
            safe[field] = sanitize_text(safe[field])
    return safe

# ========================================
# 4. Audit Logging to CloudWatch
# ========================================
def audit_log(
    event: str,
    claim_id: Optional[str] = None,
    customer_email: Optional[str] = None,
    details: Optional[str] = None,
    approver_id: Optional[str] = None
):
    """
    Log structured audit event.
    """
    log_entry = {
        "timestamp": int(time.time() * 1000),
        "event": event,
        "claim_id": claim_id,
        "customer_email": customer_email,
        "approver_id": approver_id,
        "details": details or ""
    }

    try:
        cloudwatch_logs.put_log_events(
            logGroupName=LOG_GROUP,
            logStreamName=LOG_STREAM,
            logEvents=[{
                "timestamp": log_entry["timestamp"],
                "message": json.dumps(log_entry)
            }]
        )
        logger.info(f"Audit logged: {event}")
    except ClientError as e:
        if e.response['Error']['Code'] == 'ResourceNotFoundException':
            # Create log group/stream if missing
            cloudwatch_logs.create_log_group(logGroupName=LOG_GROUP)
            cloudwatch_logs.create_log_stream(logGroupName=LOG_GROUP, logStreamName=LOG_STREAM)
            # Retry
            cloudwatch_logs.put_log_events(
                logGroupName=LOG_GROUP,
                logStreamName=LOG_STREAM,
                logEvents=[{
                    "timestamp": log_entry["timestamp"],
                    "message": json.dumps(log_entry)
                }]
            )
        else:
            logger.error(f"Audit log failed: {e}")

# ========================================
# 5. Full Compliance Check
# ========================================
def run_compliance_check(claim_data: Dict, claim_id: str) -> Dict[str, Any]:
    """
    Run all compliance checks before saving.
    Returns dict with pass/fail + messages.
    """
    issues = []
    claim_data = sanitize_claim_input(claim_data)

    # 1. Consent
    if not require_consent(claim_data):
        issues.append("Customer consent is required.")

    # 2. PII
    if not validate_email(claim_data.get("customer_email", "")):
        issues.append("Invalid email format.")
    if not validate_phone(claim_data.get("customer_phone", "")):
        issues.append("Phone must be in +1XXXXXXXXXX format.")
    if not validate_policy_number(claim_data.get("policy_number", "")):
        issues.append("Policy number must be POL-XXXXXXXX.")

    # 3. Amount
    amount = claim_data.get("estimated_amount")
    if amount is not None and not validate_claim_amount(amount):
        issues.append(f"Claim amount must be between $0 and ${CLAIM_AMOUNT_MAX:,}.")

    # 4. Log consent if passed
    if not issues and require_consent(claim_data):
        log_consent(claim_id, claim_data["customer_email"])

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "sanitized_data": claim_data
    }