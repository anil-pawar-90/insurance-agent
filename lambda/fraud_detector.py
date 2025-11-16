"""
fraud_detector.py
Fraud detection using:
  • Domain-standard rules (red flags)
  • Amazon Fraud Detector ML model
Returns fraud score (0–100) and risk level.
"""

import json
import os
import logging
from typing import Dict, Any, List
import boto3
from decimal import Decimal

from utils.dynamodb_client import get_claim, update_claim_status

# AWS Clients
frauddetector = boto3.client('frauddetector')
dynamodb = boto3.resource('dynamodb')

# Environment
DETECTOR_ID = os.environ.get('FRAUD_DETECTOR_ID', 'insurance_claim_fraud_detector')
EVENT_TYPE = 'claim_event'
MODEL_VERSION = '1.0'

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: Dict, context) -> Dict[str, Any]:
    """
    Step Functions task: Run fraud detection.
    Input: { "claim_id": "..." }
    Output: { "score": 85, "risk_level": "HIGH", "flags": [...] }
    """
    claim_id = event["claim_id"]
    logger.info(f"Running fraud detection for claim {claim_id}")

    claim = get_claim(claim_id)
    if not claim:
        raise ValueError(f"Claim {claim_id} not found")

    # 1. Rule-based red flags
    rule_flags = _run_rule_based_checks(claim)

    # 2. ML-based score from Fraud Detector
    ml_score = _run_fraud_detector_ml(claim)

    # 3. Combine scores
    combined_score = _combine_scores(rule_flags, ml_score)

    # 4. Determine risk level
    risk_level = _get_risk_level(combined_score)

    # 5. Update claim
    update_claim_status(
        claim_id,
        "FRAUD_CHECKED",
        {
            "fraud_score": combined_score,
            "risk_level": risk_level,
            "fraud_flags": rule_flags
        }
    )

    return {
        "score": combined_score,
        "risk_level": risk_level,
        "flags": rule_flags,
        "ml_score": ml_score
    }


def _run_rule_based_checks(claim: Dict) -> List[str]:
    """Domain-standard fraud red flags."""
    flags = []
    amount = claim.get("estimated_amount", 0)
    policy = claim.get("policy_number", "")
    desc = claim.get("damage_description", "").lower()

    # High-value claim
    if amount > 15000:
        flags.append("HIGH_CLAIM_AMOUNT")

    # New policy + high claim
    if policy.startswith("POL-2025") and amount > 10000:
        flags.append("NEW_POLICY_HIGH_CLAIM")

    # Suspicious keywords
    suspicious_keywords = ["total loss", "brand new", "just bought", "cash payout"]
    if any(k in desc for k in suspicious_keywords):
        flags.append("SUSPICIOUS_DESCRIPTION")

    # Missing critical docs
    docs = claim.get("documents", [])
    if len(docs) == 0:
        flags.append("NO_DOCUMENTS")
    elif len(docs) == 1 and amount > 5000:
        flags.append("SINGLE_DOC_HIGH_CLAIM")

    # Velocity: >2 claims in 30 days (simplified)
    # In prod: query DynamoDB with GSI
    if claim.get("customer_email") and _high_velocity_check(claim["customer_email"]):
        flags.append("CLAIM_VELOCITY")

    return flags


def _high_velocity_check(email: str) -> bool:
    """Mock velocity check — in prod: query DynamoDB."""
    # Simulate: 10% chance if email ends with @example.com
    return email.endswith("@example.com")


def _run_fraud_detector_ml(claim: Dict) -> int:
    """Call Amazon Fraud Detector."""
    try:
        response = frauddetector.get_prediction(
            detectorId=DETECTOR_ID,
            detectorVersionId=MODEL_VERSION,
            eventId=claim["claim_id"],
            eventTypeName=EVENT_TYPE,
            entities=[{"entityType": "customer", "entityId": claim["customer_email"]}],
            eventVariables={
                "claim_amount": str(claim.get("estimated_amount", 0)),
                "policy_number": claim.get("policy_number", ""),
                "incident_date": claim.get("incident_date", ""),
                "num_documents": str(len(claim.get("documents", []))),
                "channel": claim.get("channel", "web")
            }
        )

        outcomes = response.get("outcomes", [])
        score = 50  # default

        if "fraud" in outcomes:
            score = 90
        elif "review" in outcomes:
            score = 65
        elif "approve" in outcomes:
            score = 20

        return score

    except Exception as e:
        logger.warning(f"Fraud Detector failed: {e} — using rule-only")
        return 50  # fallback


def _combine_scores(rule_flags: List[str], ml_score: int) -> int:
    """Weighted combination."""
    base = 0
    # Each flag = +15
    base += len(rule_flags) * 15
    # ML score weighted 60%
    combined = int((base * 0.4) + (ml_score * 0.6))
    return min(combined, 100)  # cap at 100


def _get_risk_level(score: int) -> str:
    if score >= 70:
        return "HIGH"
    elif score >= 40:
        return "MEDIUM"
    else:
        return "LOW"