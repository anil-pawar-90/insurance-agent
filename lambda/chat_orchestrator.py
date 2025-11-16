"""
chat_orchestrator.py
GenAI-powered chat using Bedrock (Claude 3)
- WebSocket lifecycle: connect, disconnect
- Message handling: customer → AI → customer
- Document upload via presigned URL
- Sync with claim state
"""

import json
import os
import boto3
import logging
from typing import Dict, Any
from utils.dynamodb_client import (
    get_claim, append_chat_message, update_claim_status, generate_claim_id
)
from utils.notification_client import notify_more_info_needed

# Clients
apigateway = boto3.client('apigatewaymanagementapi')
bedrock = boto3.client('bedrock-runtime')
s3 = boto3.client('s3')

# Env
WEBSOCKET_ENDPOINT = os.environ['WEBSOCKET_ENDPOINT']  # Set via CDK
DOC_BUCKET = os.environ['DOC_BUCKET']
MODEL_ID = "anthropic.claude-3-sonnet-20240229-v1:0"

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# In-memory connection store (for demo; prod: DynamoDB)
CONNECTIONS = {}  # connection_id → claim_id

# ========================================
# $connect
# ========================================
def connect_handler(event: Dict, context) -> Dict:
    connection_id = event["requestContext"]["connectionId"]
    claim_id = event["queryStringParameters"].get("claim_id")

    if not claim_id:
        # Start new claim
        claim_id = generate_claim_id()
        _create_minimal_claim(claim_id, connection_id)

    CONNECTIONS[connection_id] = claim_id
    logger.info(f"Connected: {connection_id} → {claim_id}")

    _send_to_client(connection_id, {
        "type": "system",
        "message": f"Welcome! Your claim ID is <strong>{claim_id}</strong>. How can I help?"
    })

    return {"statusCode": 200}


# ========================================
# $disconnect
# ========================================
def disconnect_handler(event: Dict, context) -> Dict:
    connection_id = event["requestContext"]["connectionId"]
    if connection_id in CONNECTIONS:
        del CONNECTIONS[connection_id]
    return {"statusCode": 200}


# ========================================
# sendmessage
# ========================================
def send_message_handler(event: Dict, context) -> Dict:
    connection_id = event["requestContext"]["connectionId"]
    if connection_id not in CONNECTIONS:
        return {"statusCode": 400}

    claim_id = CONNECTIONS[connection_id]
    body = json.loads(event["body"])
    user_message = body.get("message", "").strip()

    if not user_message:
        return {"statusCode": 400}

    # 1. Save user message
    append_chat_message(claim_id, "customer", user_message)

    # 2. Handle file upload request
    if "upload" in user_message.lower():
        url = _generate_presigned_url(claim_id)
        _send_to_client(connection_id, {
            "type": "upload",
            "url": url,
            "message": "Please upload your document (image/PDF):"
        })
        return {"statusCode": 200}

    # 3. AI Response
    ai_response = _get_bedrock_response(claim_id, user_message)
    append_chat_message(claim_id, "agent", ai_response)

    # 4. Send to client
    _send_to_client(connection_id, {
        "type": "agent",
        "message": ai_response
    })

    # 5. Trigger data gathering if needed
    if "missing" in ai_response.lower():
        from boto3 import client
        sfn = client('stepfunctions')
        sfn.start_execution(
            stateMachineArn=os.environ['STATE_MACHINE_ARN'],
            input=json.dumps({"claim_id": claim_id, "trigger": "chat"})
        )

    return {"statusCode": 200}


# ========================================
# Helpers
# ========================================
def _create_minimal_claim(claim_id: str, connection_id: str):
    from utils.dynamodb_client import save_claim
    save_claim({
        "claim_id": claim_id,
        "status": "CHAT_INITIATED",
        "channel": "chat",
        "connection_id": connection_id,
        "created_at": int(time.time() * 1000)
    })


def _get_bedrock_response(claim_id: str, user_message: str) -> str:
    claim = get_claim(claim_id)
    history = "\n".join([
        f"{m['sender']}: {m['message']}" for m in
        get_chat_history(claim_id, limit=10)
    ])

    prompt = f"""
You are an insurance claim assistant. Help the customer file a claim.
Ask one question at a time. Use the chat history.

Chat History:
{history}

Customer: {user_message}
Assistant:
"""

    try:
        response = bedrock.invoke_model(
            modelId=MODEL_ID,
            body=json.dumps({
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": 500,
                "messages": [{"role": "user", "content": prompt}]
            })
        )
        result = json.loads(response["body"].read())
        return result["content"][0]["text"].strip()
    except Exception as e:
        logger.error(f"Bedrock error: {e}")
        return "I'm having trouble connecting. Please try again."


def _generate_presigned_url(claim_id: str) -> str:
    key = f"incoming/chat_{claim_id}_{int(time.time())}.pdf"
    return s3.generate_presigned_url(
        'put_object',
        Params={'Bucket': DOC_BUCKET, 'Key': key},
        ExpiresIn=300
    )


def _send_to_client(connection_id: str, message: Dict):
    try:
        apigateway.post_to_connection(
            ConnectionId=connection_id,
            Data=json.dumps(message).encode()
        )
    except Exception as e:
        logger.warning(f"Failed to send: {e}")


def get_chat_history(claim_id: str, limit: int = 10):
    from utils.dynamodb_client import get_chat_history
    return get_chat_history(claim_id, limit)