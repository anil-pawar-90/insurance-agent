"""
Shared notification client using SNS (SMS) and SES (Email).
Supports templated messages for claim lifecycle.
"""

import boto3
import json
import logging
from typing import Dict, Any
import os

logger = logging.getLogger()
logger.setLevel(logging.INFO)

sns_client = boto3.client('sns')
ses_client = boto3.client('ses')
FROM_EMAIL = os.environ.get("FROM_EMAIL", "no-reply@insurance-demo.com")

# ========================================
# Message Templates
# ========================================
TEMPLATES = {
    "claim_received": {
        "subject": "Your Claim Has Been Received",
        "sms": "Claim {claim_id} received. We'll review shortly.",
        "email": """
        <h2>Claim Received</h2>
        <p>Thank you! Your claim <strong>{claim_id}</strong> has been successfully submitted.</p>
        <p><strong>Next Steps:</strong> Our AI agent will review your documents and contact you if more info is needed.</p>
        <p>You'll receive updates via email/SMS.</p>
        """
    },
    "more_info_needed": {
        "subject": "Additional Information Required",
        "sms": "Claim {claim_id}: We need more details. Reply here or check email.",
        "email": """
        <h2>Action Required</h2>
        <p>For claim <strong>{claim_id}</strong>, we need:</p>
        <ul>{requirements}</ul>
        <p>Please reply to this email or use the chat.</p>
        """
    },
    "claim_approved": {
        "subject": "Claim Approved!",
        "sms": "Claim {claim_id} approved for ${amount}. Payment in progress.",
        "email": """
        <h2>Congratulations!</h2>
        <p>Your claim <strong>{claim_id}</strong> has been <strong>approved</strong> for <strong>${amount}</strong>.</p>
        <p>Payment will be processed within 2 business days.</p>
        <p>Thank you for your patience.</p>
        """
    },
    "claim_rejected": {
        "subject": "Claim Update",
        "sms": "Claim {claim_id} could not be approved. See email for details.",
        "email": """
        <h2>Claim Decision</h2>
        <p>After review, claim <strong>{claim_id}</strong> could not be approved.</p>
        <p><strong>Reason:</strong> {reason}</p>
        <p>You may appeal within 30 days. Contact support.</p>
        """
    },
    "fraud_alert_approver": {
        "subject": "High-Risk Claim Needs Review",
        "sms": "URGENT: Review claim {claim_id} (Fraud Score: {score}%)",
        "email": """
        <h2>High-Risk Claim Alert</h2>
        <p>Claim <strong>{claim_id}</strong> flagged for potential fraud.</p>
        <ul>
            <li><strong>Fraud Score:</strong> {score}%</li>
            <li><strong>Customer:</strong> {customer_email}</li>
            <li><strong>Amount:</strong> ${amount}</li>
        </ul>
        <p><a href="{approval_url}">Approve or Reject Claim</a></p>
        """
    },
    "payment_processed": {
        "subject": "Payment Sent!",
        "sms": "Payment for claim {claim_id} sent: ${amount}",
        "email": """
        <h2>Payment Confirmed</h2>
        <p>Payment of <strong>${amount}</strong> for claim <strong>{claim_id}</strong> has been sent.</p>
        <p>Check your bank account in 1–3 days.</p>
        """
    }
}

def send_notification(
    template_key: str,
    claim_id: str,
    customer_email: str = None,
    customer_phone: str = None,
    context: Dict[str, Any] = None,
    approver_email: str = None,
    approval_url: str = None
):
    """
    Send email and/or SMS using template.
    """
    if template_key not in TEMPLATES:
        logger.warning(f"Template {template_key} not found")
        return

    template = TEMPLATES[template_key]
    ctx = {
        "claim_id": claim_id,
        **(context or {})
    }
    if approval_url:
        ctx["approval_url"] = approval_url

    # Format messages
    sms_body = template["sms"].format(**ctx)
    email_subject = template["subject"].format(**ctx)
    email_html = template["email"].format(**ctx)

    # Send SMS
    if customer_phone and "+1" in customer_phone:  # SNS requires E.164
        try:
            sns_client.publish(
                PhoneNumber=customer_phone,
                Message=sms_body,
                MessageAttributes={
                    'AWS.SNS.SMS.SenderID': {'DataType': 'String', 'StringValue': 'ClaimBot'},
                    'AWS.SNS.SMS.SMSType': {'DataType': 'String', 'StringValue': 'Transactional'}
                }
            )
            logger.info(f"SMS sent to {customer_phone}")
        except Exception as e:
            logger.error(f"SMS failed: {e}")

    # Send Email
    recipients = []
    if customer_email:
        recipients.append(customer_email)
    if approver_email:
        recipients.append(approver_email)

    if recipients:
        try:
            ses_client.send_email(
                Source=FROM_EMAIL,
                Destination={"ToAddresses": recipients},
                Message={
                    "Subject": {"Data": email_subject},
                    "Body": {
                        "Html": {"Data": email_html},
                        "Text": {"Data": sms_body}  # Fallback
                    }
                }
            )
            logger.info(f"Email sent to {recipients}")
        except Exception as e:
            logger.error(f"SES failed: {e}")

def notify_claim_received(claim_id: str, customer_email: str, customer_phone: str):
    send_notification(
        "claim_received",
        claim_id,
        customer_email=customer_email,
        customer_phone=customer_phone
    )

def notify_more_info_needed(claim_id: str, customer_email: str, customer_phone: str, requirements: list):
    send_notification(
        "more_info_needed",
        claim_id,
        customer_email=customer_email,
        customer_phone=customer_phone,
        context={"requirements": "".join(f"<li>{r}</li>" for r in requirements)}
    )

def notify_claim_approved(claim_id: str, amount: float, customer_email: str, customer_phone: str):
    send_notification(
        "claim_approved",
        claim_id,
        customer_email=customer_email,
        customer_phone=customer_phone,
        context={"amount": f"{amount:,.2f}"}
    )

def notify_claim_rejected(claim_id: str, reason: str, customer_email: str, customer_phone: str):
    send_notification(
        "claim_rejected",
        claim_id,
        customer_email=customer_email,
        customer_phone=customer_phone,
        context={"reason": reason}
    )

def notify_approver_fraud(claim_id: str, fraud_score: int, customer_email: str, amount: float, approver_email: str, approval_url: str):
    send_notification(
        "fraud_alert_approver",
        claim_id,
        approver_email=approver_email,
        context={
            "score": fraud_score,
            "customer_email": customer_email,
            "amount": f"{amount:,.2f}"
        },
        approval_url=approval_url
    )

def notify_payment_processed(claim_id: str, amount: float, customer_email: str, customer_phone: str):
    send_notification(
        "payment_processed",
        claim_id,
        customer_email=customer_email,
        customer_phone=customer_phone,
        context={"amount": f"{amount:,.2f}"}
    )