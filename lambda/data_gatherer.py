"""
data_gatherer.py
AI Agent using Textract + Bedrock to extract and validate claim data.
Minimizes customer questions by auto-filling from documents.
"""

import json
import os
import logging
import time
from typing import Dict, Any, List
import boto3

from utils.dynamodb_client import (
    get_claim, update_claim_status, append_chat_message
)
from utils.notification_client import notify_more_info_needed

# AWS Clients
textract = boto3.client('textract')
bedrock = boto3.client('bedrock-runtime')
s3 = boto3.client('s3')

# Environment
MODEL_ID = "anthropic.claude-3-sonnet-20240229-v1:0"
DOC_BUCKET = os.environ['DOC_BUCKET']

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: Dict, context) -> Dict[str, Any]:
    """
    Step Functions task: Gather data from documents + AI reasoning.
    Input: { "claim_id": "...", "channel": "web|chat|email" }
    Output: { "complete": bool, "missing": [...], "estimated_amount": float }
    """
    claim_id = event["claim_id"]
    channel = event.get("channel", "web")

    logger.info(f"Gathering data for claim {claim_id}")

    # 1. Load current claim
    claim = get_claim(claim_id)
    if not claim:
        raise ValueError(f"Claim {claim_id} not found")

    # 2. Get documents
    doc_keys = claim.get("documents", [])
    extracted_data = {}

    for doc in doc_keys:
        s3_key = doc["s3_key"]
        if not s3_key.startswith("claims/"):
            continue

        # Download & run Textract
        try:
            response = textract.analyze_document(
                Document={'S3Object': {'Bucket': DOC_BUCKET, 'Name': s3_key}},
                FeatureTypes=["FORMS", "TABLES"]
            )
            extracted_text = _textract_to_text(response)
            extracted_data[s3_key] = extracted_text
        except Exception as e:
            logger.warning(f"Textract failed on {s3_key}: {e}")
            extracted_data[s3_key] = ""

    # 3. Use Bedrock to extract structured data
    enriched = _enrich_with_bedrock(claim, extracted_data)

    # 4. Merge into claim
    updated_fields = {}
    for key, value in enriched.items():
        if value and claim.get(key) != value:
            updated_fields[key] = value

    # Estimate amount if missing
    if not claim.get("estimated_amount") and enriched.get("estimated_amount"):
        updated_fields["estimated_amount"] = enriched["estimated_amount"]

    # 5. Determine if complete
    required = ["policy_number", "incident_date", "damage_description", "estimated_amount"]
    missing = [f for f in required if not claim.get(f) and not updated_fields.get(f)]

    complete = len(missing) == 0

    # 6. Update claim
    if updated_fields:
        update_claim_status(
            claim_id,
            "DATA_ENRICHED" if complete else "DATA_PARTIAL",
            updated_fields
        )

    # 7. If not complete → notify customer
    if not complete and channel in ["web", "chat"]:
        customer_email = claim.get("customer_email")
        customer_phone = claim.get("customer_phone")
        notify_more_info_needed(
            claim_id=claim_id,
            customer_email=customer_email,
            customer_phone=customer_phone,
            requirements=missing
        )
        # Log in chat history
        append_chat_message(
            claim_id,
            "agent",
            f"Please provide: {', '.join(missing)}"
        )

    return {
        "complete": complete,
        "missing": missing,
        "estimated_amount": updated_fields.get("estimated_amount", claim.get("estimated_amount", 0)),
        "enriched_fields": list(updated_fields.keys())
    }


def _textract_to_text(response: Dict) -> str:
    """Convert Textract blocks to plain text."""
    text = ""
    for block in response.get("Blocks", []):
        if block["BlockType"] == "LINE":
            text += block["Text"] + "\n"
    return text.strip()


def _enrich_with_bedrock(claim: Dict, extracted_docs: Dict[str, str]) -> Dict[str, Any]:
    """
    Use Claude to extract structured fields from raw text.
    """
    prompt = f"""
You are an insurance claim processor. Extract the following fields from the provided text.
Only return valid values. If not found, return null.

Required fields:
- policy_number (format: POL-XXXXXXXX)
- incident_date (ISO: YYYY-MM-DD)
- damage_description (brief summary)
- estimated_amount (numeric, USD)

Customer provided:
Email: {claim.get('customer_email')}
Phone: {claim.get('customer_phone')}

Document text:
"""
    for key, text in extracted_docs.items():
        prompt += f"\n--- Document {key} ---\n{text[:3000]}\n..."

    prompt += "\n\nRespond in JSON only."

    try:
        response = bedrock.invoke_model(
            modelId=MODEL_ID,
            body=json.dumps({
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": 1024,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt
                    }
                ]
            })
        )
        result = json.loads(response["body"].read())
        content = result["content"][0]["text"]
        parsed = json.loads(content)

        # Validate
        enriched = {}
        if _valid_policy(parsed.get("policy_number")):
            enriched["policy_number"] = parsed["policy_number"]
        if _valid_date(parsed.get("incident_date")):
            enriched["incident_date"] = parsed["incident_date"]
        if parsed.get("damage_description"):
            enriched["damage_description"] = parsed["damage_description"][:500]
        if isinstance(parsed.get("estimated_amount"), (int, float)):
            enriched["estimated_amount"] = float(parsed["estimated_amount"])

        return enriched

    except Exception as e:
        logger.error(f"Bedrock failed: {e}")
        return {}


def _valid_policy(policy: Any) -> bool:
    import re
    return isinstance(policy, str) and re.match(r'^POL-\d{8}$', policy)


def _valid_date(date: Any) -> bool:
    import re
    return isinstance(date, str) and re.match(r'^\d{4}-\d{2}-\d{2}$', date)