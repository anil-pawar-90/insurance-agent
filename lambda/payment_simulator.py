"""
payment_simulator.py
Simulates payment processing for approved claims.
- Logs transaction to S3 (audit)
- Updates claim status
- Notifies customer
"""

import json
import os
import logging
import time
import boto3

from utils.dynamodb_client import get_claim, update_claim_status
from utils.notification_client import notify_payment_processed

# AWS Clients
s3 = boto3.client('s3')
dynamodb = boto3.resource('dynamodb')

# Environment
PAYMENT_BUCKET = os.environ['PAYMENT_BUCKET']  # Same as DOC_BUCKET or separate
PAYMENT_PREFIX = "payments/"

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: Dict, context) -> Dict:
    """
    Step Functions task: Simulate payment.
    Input: { "claim_id": "...", "amount": 1234.56 }
    Output: { "payment_ref": "...", "amount": 1234.56, "status": "SENT" }
    """
    claim_id = event["claim_id"]
    amount = float(event["amount"])

    logger.info(f"Simulating payment for claim {claim_id}: ${amount}")

    # 1. Load claim
    claim = get_claim(claim_id)
    if not claim:
        raise ValueError(f"Claim {claim_id} not found")

    # 2. Generate payment reference
    payment_ref = _generate_payment_ref(claim_id)

    # 3. Log payment to S3 (immutable audit)
    payment_record = {
        "payment_ref": payment_ref,
        "claim_id": claim_id,
        "amount": amount,
        "customer_email": claim.get("customer_email"),
        "customer_name": claim.get("customer_name", "N/A"),
        "policy_number": claim.get("policy_number"),
        "paid_at": int(time.time() * 1000),
        "status": "SENT",
        "method": "ACH_SIMULATED"
    }

    s3_key = f"{PAYMENT_PREFIX}{claim_id}/{payment_ref}.json"
    s3.put_object(
        Bucket=PAYMENT_BUCKET,
        Key=s3_key,
        Body=json.dumps(payment_record, indent=2),
        ContentType="application/json"
    )

    # 4. Update claim status
    update_claim_status(
        claim_id,
        "PAID",
        {
            "payment_ref": payment_ref,
            "payment_amount": amount,
            "payment_status": "SENT",
            "paid_at": payment_record["paid_at"]
        }
    )

    # 5. Notify customer
    notify_payment_processed(
        claim_id=claim_id,
        amount=amount,
        customer_email=claim.get("customer_email"),
        customer_phone=claim.get("customer_phone")
    )

    logger.info(f"Payment simulated: {payment_ref}")

    return {
        "payment_ref": payment_ref,
        "amount": amount,
        "status": "SENT",
        "s3_key": s3_key
    }


def _generate_payment_ref(claim_id: str) -> str:
    """Generate unique payment reference."""
    import hashlib
    timestamp = str(int(time.time() * 1000))
    unique = f"{claim_id}-{timestamp}"
    hash_part = hashlib.md5(unique.encode()).hexdigest()[:6].upper()
    return f"PAY-{hash_part}"