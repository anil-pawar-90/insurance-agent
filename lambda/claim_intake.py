"""
claim_intake.py
Entry point for claim initiation from:
  • Web form (API Gateway)
  • Chat (Amazon Lex)
  • Email attachments (S3 event)

Creates claim, runs compliance, notifies customer, starts workflow.
"""

import json
import os
import time
import logging
from typing import Dict, Any
from botocore.exceptions import ClientError

import boto3
from utils.dynamodb_client import (
    save_claim, generate_claim_id, append_chat_message, update_claim_status
)
from utils.notification_client import notify_claim_received
from utils.compliance_checks import run_compliance_check, audit_log

# AWS Clients
sfn = boto3.client('stepfunctions')
textract = boto3.client('textract')
s3 = boto3.client('s3')

# Environment
STATE_MACHINE_ARN = os.environ['STATE_MACHINE_ARN']
DOC_BUCKET = os.environ['DOC_BUCKET']
CLAIMS_TABLE = os.environ['CLAIMS_TABLE']

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: Dict, context) -> Dict[str, Any]:
    """
    Unified handler for all intake channels.
    """
    logger.info(f"Received event: {json.dumps(event)}")

    try:
        # 1. Determine channel & extract payload
        channel, payload = _detect_channel_and_parse(event)

        # 2. Normalize claim data
        claim_data = _normalize_claim_data(payload, channel)

        # 3. Run compliance & validation
        compliance_result = run_compliance_check(claim_data, claim_id=None)
        if not compliance_result["passed"]:
            audit_log("INTAKE_FAILED", details=f"Compliance issues: {compliance_result['issues']}")
            return _error_response(400, "Compliance check failed", compliance_result["issues"])

        claim_data = compliance_result["sanitized_data"]

        # 4. Generate claim ID & save
        claim_id = generate_claim_id()
        claim_data["claim_id"] = claim_id
        claim_data["created_at"] = int(time.time() * 1000)
        claim_data["updated_at"] = claim_data["created Nase_at"]
        claim_data["status"] = "INITIATED"
        claim_data["channel"] = channel

        save_claim(claim_data)
        audit_log("CLAIM_CREATED", claim_id=claim_id, customer_email=claim_data.get("customer_email"))

        # 5. Handle document uploads (if any)
        doc_keys = []
        if "documents" in payload and payload["documents"]:
            doc_keys = _process_uploaded_documents(claim_id, payload["documents"], channel)

        # Update claim with document references
        if doc_keys:
            from utils.dynamodb_client import update_claim_status
            update_claim_status(claim_id, "DOCUMENTS_UPLOADED", {"documents": doc_keys})

        # 6. Notify customer
        notify_claim_received(
            claim_id=claim_id,
            customer_email=claim_data["customer_email"],
            customer_phone=claim_data.get("customer_phone")
        )

        # 7. Start Step Functions workflow
        sfn.start_execution(
            stateMachineArn=STATE_MACHINE_ARN,
            name=f"claim-{claim_id}",
            input=json.dumps({
                "claim_id": claim_id,
                "channel": channel,
                "trigger": "intake"
            })
        )

        audit_log("WORKFLOW_STARTED", claim_id=claim_id, details="Step Functions execution started")

        # 8. Return success
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "message": "Claim submitted successfully",
                "claim_id": claim_id,
                "status": "INITIATED"
            })
        }

    except Exception as e:
        logger.error(f"Intake failed: {str(e)}", exc_info=True)
        audit_log("INTAKE_ERROR", details=str(e))
        return _error_response(500, "Internal server error")


# ========================================
# Helper Functions
# ========================================
def _detect_channel_and_parse(event: Dict) -> tuple[str, Dict]:
    """Detect source and extract payload."""
    # API Gateway (Web)
    if "httpMethod" in event:
        return "web", json.loads(event.get("body", "{}"))

    # S3 Event (Email attachment)
    if "Records" in event and event["Records"][0].get("eventSource") == "aws:s3":
        s3_event = event["Records"][0]["s3"]
        bucket = s3_event["bucket"]["name"]
        key = s3_event["object"]["key"]
        return "email", {
            "s3_bucket": bucket,
            "s3_key": key
        }

    # Lex (Chat)
    if "currentIntent" in event:
        intent = event["currentIntent"]["name"]
        slots = event["currentIntent"].get("slots", {})
        return "chat", {
            "intent": intent,
            "slots": slots,
            "session_id": event.get("sessionId")
        }

    raise ValueError("Unknown event source")


def _normalize_claim_data(payload: Dict, channel: str) -> Dict:
    """Map channel-specific input to standard claim schema."""
    data = {}

    if channel == "web":
        data.update({
            "customer_email": payload.get("email"),
            "customer_phone": payload.get("phone"),
            "policy_number": payload.get("policyNumber"),
            "incident_date": payload.get("incidentDate"),
            "damage_description": payload.get("description"),
            "estimated_amount": float(payload.get("amount", 0)),
            "consent_given": payload.get("consent", False),
            "documents": payload.get("documents", [])  # base64 or S3 refs
        })

    elif channel == "chat":
        slots = payload.get("slots", {})
        data.update({
            "customer_email": slots.get("Email"),
            "customer_phone": slots.get("Phone"),
            "policy_number": slots.get("PolicyNumber"),
            "incident_date": slots.get("IncidentDate"),
            "damage_description": slots.get("Description"),
            "estimated_amount": float(slots.get("Amount", 0) or 0),
            "consent_given": True  # Assumed in chat flow
        })

    elif channel == "email":
        # Minimal data from email metadata (Textract will fill later)
        data.update({
            "customer_email": payload.get("from"),  # In real: parse from SES
            "consent_given": False,  # Will ask later
            "documents": [{"s3_key": payload["s3_key"]}]
        })

    return data


def _process_uploaded_documents(claim_id: str, documents: list, channel: str) -> list:
    """Move documents to claim-specific folder and return keys."""
    uploaded = []
    timestamp = int(time.time())

    for i, doc in enumerate(documents):
        if channel == "web" and "content" in doc:  # base64
            # Decode and upload
            import base64
            content = base64.b64decode(doc["content"])
            key = f"claims/{claim_id}/upload_{timestamp}_{i}.{doc.get('type', 'pdf')}"
            s3.put_object(
                Bucket=DOC_BUCKET,
                Key=key,
                Body=content,
                ContentType=doc.get("mime", "application/pdf")
            )
        elif channel == "email":
            key = f"claims/{claim_id}/email_attachment_{timestamp}_{i}.pdf"
            # Copy from incoming/
            s3.copy_object(
                Bucket=DOC_BUCKET,
                CopySource={'Bucket': DOC_BUCKET, 'Key': doc["s3_key"]},
                Key=key
            )
            # Optional: delete original
            s3.delete_object(Bucket=DOC_BUCKET, Key=doc["s3_key"])
        elif "chat" in channel and "s3_key" in doc:
            # Move from incoming/ to claims/
            new_key = f"claims/{claim_id}/chat_upload_{int(time.time())}.pdf"
            s3.copy_object(
                Bucket=DOC_BUCKET,
                CopySource={'Bucket': DOC_BUCKET, 'Key': doc["s3_key"]},
                Key=new_key
            )
            uploaded.append({"s3_key": new_key, "status": "UPLOADED"})    
        else:
            key = doc.get("s3_key")

        uploaded.append({"s3_key": key, "status": "UPLOADED"})
        audit_log("DOCUMENT_UPLOADED", claim_id=claim_id, details=key)

    return uploaded


def _error_response(status_code: int, message: str, details: Any = None) -> Dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({
            "error": message,
            "details": details
        })
    }