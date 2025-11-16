"""
Shared DynamoDB client for claim state management.
Uses single-table design with claim_id as PK.
"""

from typing import Dict, List, Any, Optional
import boto3
import os
from botocore.exceptions import ClientError
import logging

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize DynamoDB client
dynamodb = boto3.resource('dynamodb')
CLAIMS_TABLE_NAME = os.environ['CLAIMS_TABLE']
table = dynamodb.Table(CLAIMS_TABLE_NAME)

# Entity prefixes (single-table design)
PK_CLAIM = "CLAIM#"
PK_CHAT = "CHAT#"
PK_APPROVER = "APPROVER#"
PK_STATUS = "STATUS#"

def generate_claim_id() -> str:
    """Generate a unique claim ID."""
    import uuid
    return f"CLM-{uuid.uuid4().hex[:8].upper()}"

def save_claim(claim_data: Dict[str, Any]) -> str:
    """
    Save or update a claim.
    Returns claim_id.
    """
    claim_id = claim_data.get("claim_id") or generate_claim_id()
    sk = f"{PK_CLAIM}{claim_id}"

    item = {
        "claim_id": claim_id,
        "sk": sk,
        "entity_type": "claim",
        "status": claim_data.get("status", "INITIATED"),
        "customer_email": claim_data.get("customer_email"),
        "customer_phone": claim_data.get("customer_phone"),
        "policy_number": claim_data.get("policy_number"),
        "incident_date": claim_data.get("incident_date"),
        "damage_description": claim_data.get("damage_description"),
        "estimated_amount": claim_data.get("estimated_amount"),
        "fraud_score": claim_data.get("fraud_score", 0),
        "risk_level": claim_data.get("risk_level", "LOW"),
        "approver_status": claim_data.get("approver_status", "NOT_REQUIRED"),
        "documents": claim_data.get("documents", []),
        "created_at": claim_data.get("created_at"),
        "updated_at": claim_data.get("updated_at"),
        "channel": claim_data.get("channel", "web")
    }

    try:
        table.put_item(Item=item)
        logger.info(f"Claim saved: {claim_id}")
        return claim_id
    except ClientError as e:
        logger.error(f"Failed to save claim: {e}")
        raise

def get_claim(claim_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve full claim by ID."""
    try:
        response = table.get_item(Key={"claim_id": claim_id, "sk": f"{PK_CLAIM}{claim_id}"})
        return response.get("Item")
    except ClientError as e:
        logger.error(f"Failed to get claim {claim_id}: {e}")
        return None

def append_chat_message(claim_id: str, sender: str, message: str, metadata: Dict = None):
    """
    Append a message to chat history.
    sender: 'customer' or 'agent'
    """
    import time
    timestamp = int(time.time() * 1000)
    sk = f"{PK_CHAT}{timestamp}"

    item = {
        "claim_id": claim_id,
        "sk": sk,
        "entity_type": "chat",
        "sender": sender,
        "message": message,
        "timestamp": timestamp,
        "metadata": metadata or {}
    }

    try:
        table.put_item(Item=item)
        logger.info(f"Chat message appended for claim {claim_id}")
    except ClientError as e:
        logger.error(f"Failed to append chat: {e}")
        raise

def get_chat_history(claim_id: str, limit: int = 50) -> List[Dict]:
    """Get recent chat messages, sorted by timestamp."""
    try:
        response = table.query(
            KeyConditionExpression="claim_id = :cid AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={
                ":cid": claim_id,
                ":prefix": PK_CHAT
            },
            ScanIndexForward=True,
            Limit=limit
        )
        return response.get("Items", [])
    except ClientError as e:
        logger.error(f"Failed to get chat history: {e}")
        return []

def update_claim_status(claim_id: str, status: str, updates: Dict = None):
    """Update claim status and optional fields."""
    update_expr = "SET #status = :status, updated_at = :now"
    expr_names = {"#status": "status"}
    expr_values = {":status": status, ":now": int(time.time() * 1000)}

    if updates:
        for key, val in updates.items():
            placeholder = f"#{key}"
            update_expr += f", {placeholder} = :{key}"
            expr_names[placeholder] = key
            expr_values[f":{key}"] = val

    try:
        table.update_item(
            Key={"claim_id": claim_id, "sk": f"{PK_CLAIM}{claim_id}"},
            UpdateExpression=update_expr,
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values
        )
        logger.info(f"Claim {claim_id} status updated to {status}")
    except ClientError as e:
        logger.error(f"Failed to update status: {e}")
        raise

def get_pending_approvals() -> List[Dict]:
    """Get claims awaiting approval (GSI query)."""
    try:
        response = table.query(
            IndexName="ApproverIndex",
            KeyConditionExpression="#as = :pending",
            ExpressionAttributeNames={"#as": "approver_status"},
            ExpressionAttributeValues={":pending": "PENDING"}
        )
        return response.get("Items", [])
    except ClientError as e:
        logger.error(f"Failed to query pending approvals: {e}")
        return []

def assign_approver(claim_id: str, approver_id: str, approver_email: str):
    """Assign an approver to a claim."""
    update_claim_status(
        claim_id,
        "UNDER_REVIEW",
        {
            "approver_status": "PENDING",
            "assigned_approver_id": approver_id,
            "assigned_approver_email": approver_email
        }
    )