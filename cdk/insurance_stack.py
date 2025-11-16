from aws_cdk import (
    Stack,
    Duration,
    RemovalPolicy,
    Tags,
    aws_s3 as s3,
    aws_dynamodb as dynamodb,
    aws_lambda as _lambda,
    aws_apigateway as apigateway,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
    aws_cognito as cognito,
    aws_sns as sns,
    aws_ses as ses,
    aws_iam as iam,
    aws_s3_notifications as s3n,
    aws_lambda_event_sources as lambda_events,
    aws_frauddetector as frauddetector,
    aws_kms as kms,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as origins,
    aws_apigatewayv2 as apigw2,
    aws_apigatewayv2_integrations as integrations,
)
from constructs import Construct
import json
import os


class InsuranceClaimStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs):
        super().__init__(scope, construct_id, **kwargs)

        # ========================================
        # 1. KMS Key for Encryption
        # ========================================
        kms_key = kms.Key(
            self, "ClaimKMSKey",
            enable_key_rotation=True,
            description="Encrypts PII in DynamoDB and S3"
        )

        # ========================================
        # 2. S3 Buckets
        # ========================================
        doc_bucket = s3.Bucket(
            self, "ClaimDocumentsBucket",
            bucket_name=f"insurance-claim-docs-{self.account}-{self.region}",
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            versioned=True,
            removal_policy=RemovalPolicy.DESTROY,
            lifecycle_rules=[
                s3.LifecycleRule(
                    expiration=Duration.days(90),
                    transitions=[
                        s3.Transition(
                            storage_class=s3.StorageClass.GLACIER,
                            transition_after=Duration.days(30)
                        )
                    ]
                )
            ]
        )

        web_bucket = s3.Bucket(
            self, "WebAppBucket",
            bucket_name=f"insurance-claim-web-{self.account}-{self.region}",
            website_index_document="index.html",
            website_error_document="index.html",
            public_read_access=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True
        )

        # ========================================
        # 3. DynamoDB Tables
        # ========================================
        claims_table = dynamodb.Table(
            self, "ClaimsTable",
            table_name="InsuranceClaims",
            partition_key=dynamodb.Attribute(name="claim_id", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            encryption=dynamodb.TableEncryption.CUSTOMER_MANAGED,
            kms_key=kms_key,
            removal_policy=RemovalPolicy.DESTROY
        )

        claims_table.add_global_secondary_index(
            index_name="ApproverIndex",
            partition_key=dynamodb.Attribute(name="approver_status", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="updated_at", type=dynamodb.AttributeType.STRING),
            projection_type=dynamodb.ProjectionType.ALL
        )

        approvers_table = dynamodb.Table(
            self, "ApproversTable",
            table_name="ClaimApprovers",
            partition_key=dynamodb.Attribute(name="approver_id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY
        )

        # ========================================
        # 4. Cognito User Pool
        # ========================================
        user_pool = cognito.UserPool(
            self, "ClaimUserPool",
            user_pool_name="insurance-claim-users",
            self_sign_up_enabled=True,
            sign_in_aliases=cognito.SignInAliases(email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            removal_policy=RemovalPolicy.DESTROY
        )

        user_pool_client = user_pool.add_client(
            "WebClient",
            auth_flows=cognito.AuthFlow(user_password=True),
            prevent_user_existence_errors=True
        )

        # ========================================
        # 5. SNS Topics
        # ========================================
        customer_topic = sns.Topic(self, "CustomerNotifications", topic_name="CustomerClaimUpdates")
        approver_topic = sns.Topic(self, "ApproverNotifications", topic_name="ApproverAlerts")

        # ========================================
        # 6. Lambda Layer (Shared Utils)
        # ========================================
        shared_layer = _lambda.LayerVersion(
            self, "SharedUtilsLayer",
            code=_lambda.Code.from_asset("lambda/utils_layer"),
            compatible_runtimes=[_lambda.Runtime.PYTHON_3_9],
            description="Shared: DynamoDB, notifications, compliance"
        )

        # ========================================
        # 7. Lambda Role
        # ========================================
        lambda_role = iam.Role(
            self, "LambdaExecutionRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole")
            ]
        )
        kms_key.grant_encrypt_decrypt(lambda_role)
        doc_bucket.grant_read_write(lambda_role)
        web_bucket.grant_read_write(lambda_role)
        claims_table.grant_full_access(lambda_role)
        approvers_table.grant_full_access(lambda_role)
        customer_topic.grant_publish(lambda_role)
        approver_topic.grant_publish(lambda_role)

        lambda_role.add_to_policy(iam.PolicyStatement(
            actions=[
                "textract:AnalyzeDocument",
                "bedrock:InvokeModel",
                "frauddetector:GetPrediction",
                "states:StartExecution",
                "states:SendTaskSuccess",
                "execute-api:ManageConnections"
            ],
            resources=["*"]
        ))

        # ========================================
        # 8. Lambda Functions
        # ========================================
        def create_lambda(name, handler, env=None):
            return _lambda.Function(
                self, name,
                runtime=_lambda.Runtime.PYTHON_3_9,
                handler=handler,
                code=_lambda.Code.from_asset("lambda"),
                role=lambda_role,
                layers=[shared_layer],
                timeout=Duration.minutes(5),
                environment=env or {}
            )

        intake_lambda = create_lambda(
            "ClaimIntakeLambda",
            "claim_intake.handler",
            {
                "CLAIMS_TABLE": claims_table.table_name,
                "DOC_BUCKET": doc_bucket.bucket_name,
                "STATE_MACHINE_ARN": "",
                "FROM_EMAIL": "no-reply@insurance-demo.com"
            }
        )

        data_gatherer_lambda = create_lambda(
            "DataGathererLambda",
            "data_gatherer.handler",
            {"DOC_BUCKET": doc_bucket.bucket_name}
        )

        fraud_detector_lambda = create_lambda(
            "FraudDetectorLambda",
            "fraud_detector.handler"
        )

        hitl_handler_lambda = create_lambda(
            "HITLHandlerLambda",
            "hitl_handler.handler",
            {
                "APPROVERS_TABLE": approvers_table.table_name,
                "APPROVAL_API_ENDPOINT": "",
                "STATE_MACHINE_ARN": ""
            }
        )

        payment_simulator_lambda = create_lambda(
            "PaymentSimulatorLambda",
            "payment_simulator.handler",
            {"PAYMENT_BUCKET": doc_bucket.bucket_name}
        )

        approval_endpoint_lambda = create_lambda(
            "ApprovalEndpointLambda",
            "approval_endpoint.handler",
            {
                "STATE_MACHINE_ARN": "",
                "APPROVAL_SECRET": "change-in-prod-123456"
            }
        )

        # Chat WebSocket Lambdas
        chat_connect_lambda = create_lambda(
            "ChatConnectLambda",
            "chat_orchestrator.connect_handler",
            {"DOC_BUCKET": doc_bucket.bucket_name}
        )

        chat_disconnect_lambda = create_lambda(
            "ChatDisconnectLambda",
            "chat_orchestrator.disconnect_handler"
        )

        chat_send_lambda = create_lambda(
            "ChatSendMessageLambda",
            "chat_orchestrator.send_message_handler",
            {
                "CLAIMS_TABLE": claims_table.table_name,
                "DOC_BUCKET": doc_bucket.bucket_name,
                "STATE_MACHINE_ARN": ""
            }
        )

        # ========================================
        # 9. REST API (Web + Approval)
        # ========================================
        rest_api = apigateway.RestApi(
            self, "ClaimAPI",
            rest_api_name="Insurance Claim API",
            deploy_options=apigateway.StageOptions(stage_name="prod"),
            cloud_watch_role=True
        )

        claims_resource = rest_api.root.add_resource("claims")
        claims_resource.add_method("POST", apigateway.LambdaIntegration(intake_lambda))

        approve_resource = rest_api.root.add_resource("approve")
        approve_resource.add_method("GET", apigateway.LambdaIntegration(approval_endpoint_lambda))

        # ========================================
        # 10. WebSocket API (GenAI Chat)
        # ========================================
        websocket_api = apigw2.WebSocketApi(
            self, "ChatWebSocketAPI",
            api_name="InsuranceChatWebSocket",
            connect_route_options=apigw2.WebSocketRouteOptions(
                integration=integrations.WebSocketLambdaIntegration("ConnectIntegration", chat_connect_lambda)
            ),
            disconnect_route_options=apigw2.WebSocketRouteOptions(
                integration=integrations.WebSocketLambdaIntegration("DisconnectIntegration", chat_disconnect_lambda)
            ),
            default_route_options=apigw2.WebSocketRouteOptions(
                integration=integrations.WebSocketLambdaIntegration("DefaultIntegration", chat_send_lambda)
            )
        )

        websocket_stage = apigw2.WebSocketStage(
            self, "ChatWebSocketStage",
            web_socket_api=websocket_api,
            stage_name="prod",
            auto_deploy=True
        )

        # ========================================
        # 11. Step Functions Workflow
        # ========================================
        with open("step_functions/claim_processing_workflow.asl.json", "r") as f:
            workflow_def = json.load(f)

        workflow_json = json.dumps(workflow_def)
        workflow_json = workflow_json.replace("REGION", self.region)
        workflow_json = workflow_json.replace("ACCOUNT", self.account)
        workflow_json = workflow_json.replace(
            "arn:aws:lambda:REGION:ACCOUNT:function:DataGathererLambda",
            data_gatherer_lambda.function_arn
        )
        workflow_json = workflow_json.replace(
            "arn:aws:lambda:REGION:ACCOUNT:function:FraudDetectorLambda",
            fraud_detector_lambda.function_arn
        )
        workflow_json = workflow_json.replace(
            "arn:aws:lambda:REGION:ACCOUNT:function:HITLHandlerLambda",
            hitl_handler_lambda.function_arn
        )
        workflow_json = workflow_json.replace(
            "arn:aws:lambda:REGION:ACCOUNT:function:PaymentSimulatorLambda",
            payment_simulator_lambda.function_arn
        )

        workflow = sfn.StateMachine(
            self, "ClaimProcessingWorkflow",
            state_machine_name="ClaimProcessingFlow",
            definition_body=sfn.DefinitionBody.from_string(workflow_json),
            timeout=Duration.hours(24)
        )

        # Grant invoke
        for fn in [data_gatherer_lambda, fraud_detector_lambda, hitl_handler_lambda, payment_simulator_lambda]:
            fn.grant_invoke(iam.ServicePrincipal("states.amazonaws.com"))

        # Update env
        intake_lambda.add_environment("STATE_MACHINE_ARN", workflow.state_machine_arn)
        hitl_handler_lambda.add_environment("STATE_MACHINE_ARN", workflow.state_machine_arn)
        hitl_handler_lambda.add_environment("APPROVAL_API_ENDPOINT", rest_api.url)
        approval_endpoint_lambda.add_environment("STATE_MACHINE_ARN", workflow.state_machine_arn)
        chat_send_lambda.add_environment("STATE_MACHINE_ARN", workflow.state_machine_arn)
        chat_send_lambda.add_environment("WEBSOCKET_ENDPOINT", websocket_stage.callback_url)

        # ========================================
        # 12. CloudFront
        # ========================================
        distribution = cloudfront.Distribution(
            self, "WebDistribution",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3Origin(web_bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS
            )
        )

        # ========================================
        # 13. Fraud Detector
        # ========================================
        frauddetector.CfnDetector(
            self, "ClaimFraudDetector",
            detector_id="insurance_claim_fraud_detector",
            event_type_name="claim_event",
            description="Detects fraudulent insurance claims"
        )

        # ========================================
        # 14. S3 Trigger
        # ========================================
        intake_lambda.add_event_source(lambda_events.S3EventSource(
            doc_bucket,
            events=[s3.EventType.OBJECT_CREATED],
            filters=[s3.NotificationKeyFilter(prefix="incoming/")]
        ))

        # ========================================
        # 15. Outputs
        # ========================================
        cdk.CfnOutput(self, "WebURL", value=distribution.distribution_domain_name)
        cdk.CfnOutput(self, "APIGatewayURL", value=rest_api.url)
        cdk.CfnOutput(self, "WebSocketURL", value=websocket_stage.callback_url)
        cdk.CfnOutput(self, "ChatHTML", value=f"https://{distribution.distribution_domain_name}/chat.html")
        cdk.CfnOutput(self, "DocumentBucket", value=doc_bucket.bucket_name)
        cdk.CfnOutput(self, "ClaimsTable", value=claims_table.table_name)
        cdk.CfnOutput(self, "UserPoolId", value=user_pool.user_pool_id)
        cdk.CfnOutput(self, "UserPoolClientId", value=user_pool_client.user_pool_client_id)

        Tags.of(self).add("Project", "InsuranceClaimDemo")
        Tags.of(self).add("Environment", "Demo")