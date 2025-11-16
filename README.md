# Insurance Claim Processing Agentic AI Demo

A **fully automated, agentic AI-powered insurance claim processing system** with **human-in-the-loop (HITL)** for high-risk/fraud cases. Built **100% on AWS** using serverless services.

---

## Features

- Multi-channel claim intake: **Chat (Lex + Bedrock)**, **Web Form**, **Email with attachments**
- AI-driven data gathering with **Amazon Textract** (OCR from images/PDFs)
- **Fraud detection** using rules + **Amazon Fraud Detector**
- **End-to-end workflow** via **AWS Step Functions**
- **Human-in-the-loop** approvals via SNS + API
- Notifications via **SES (email)** and **SNS (SMS)**
- Persistent state in **DynamoDB**, documents in **S3**
- Minimal auth via **Cognito**
- Payment **simulation** on approval
- Compliance-ready: PII encryption, audit logs, consent

---

## Architecture
