#!/usr/bin/env python3
import aws_cdk as cdk
from insurance_stack import InsuranceClaimStack

app = cdk.App()

# Deploy the main stack
InsuranceClaimStack(
    app,
    "InsuranceClaimDemoStack",
    env=cdk.Environment(
        account=cdk.Aws.ACCOUNT_ID,
        region=cdk.Aws.REGION
    )
)

app.synth()