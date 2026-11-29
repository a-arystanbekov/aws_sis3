# SIS 3: Orders system as code

POST /orders (ECS Fargate behind an ALB) -> SNS -> SQS (+DLQ) -> idempotent Lambda -> DynamoDB.
Everything is in `template.yaml` (CloudFormation). No secrets in the repository.

## Deploy (AWS CloudShell, region us-east-1; needs AWS CLI and Docker)

    ./deploy.sh <stack-name>

The script creates the stack, builds and pushes the image, then runs 2 tasks.
It prints the service URL.

## Test

    curl $URL/health
    curl -X POST $URL/orders -d '{"orderId":"o-1","total":10}'

## Delete

    aws cloudformation delete-stack --stack-name <stack-name>

## Design notes
- Queue: maxReceiveCount 5, DLQ retention 14 days, visibility timeout 60 s (6 x 10 s function timeout).
- Idempotency key: `orderId` in table ProcessedTable (conditional write in one transaction with the counter).
- ECR: immutable tags, lifecycle policy (keep last 5 images), scan on push.
- Two roles: ExecutionRole (pull image, write logs) and TaskRole (sns:Publish only).
- Logs: CloudWatch, 7-day retention.
- No hard-coded resource names, so a second copy can be deployed under a new stack name.
- Tasks run in public subnets (no NAT gateway) to avoid cost; production would use private subnets with NAT or VPC endpoints.
Deployed by GitHub Actions

## Observability (Practice 8)

**Custom metric.** The consumer Lambda emits Embedded Metric Format lines (Powertools `Metrics`):
namespace `CourseProject/Orders`, dimension `service` (1 dimension), metrics `OrdersProcessed`,
`OrdersDuplicate`, `OrdersFailed` (Unit = Count). Order IDs stay in the log line, never in a dimension.

**Structured logs.** JSON logs with `level`, `message`, `orderId`, `outcome`, `errorType`, `durationMs`.
The incoming event is never logged. Log retention is 7 days (set in the template).

**Saved Logs Insights query** (`orders/errors-by-type`, created by the template):

    fields @timestamp, errorType
    | filter level = "ERROR"
    | stats count(*) as n by errorType
    | sort n desc
    | limit 20

Second saved query (`orders/p95-latency-by-outcome`):

    fields @timestamp, outcome, durationMs
    | filter ispresent(durationMs)
    | stats pct(durationMs, 95) as p95, count(*) as calls by outcome, bin(5m)
    | sort p95 desc

**Alarm.** `DlqNotEmptyAlarm` (symptom: a message failed every retry) notifies the SNS topic
`AlertsTopic`; the e-mail subscription is confirmed.

**Dashboard.** `dashboards/orders-dev.json` (traffic, business metrics, errors, latency, saturation and the
alarm widget). Recreate it with `python3 practice8/make_dashboard.py orders-dev`.

**Tracing.** Lambda active tracing (X-Ray) with Powertools `Tracer`; one trace shows API/SNS, SQS, Lambda and
DynamoDB on the trace map.

**Cost budget.** Monthly cost budget `orders-monthly` with alerts at 50 % and 100 % of the amount (e-mail).

## Observability (Practice 8)

**Custom metric.** The consumer Lambda emits Embedded Metric Format lines (Powertools `Metrics`):
namespace `CourseProject/Orders`, dimension `service` (1 dimension), metrics `OrdersProcessed`,
`OrdersDuplicate`, `OrdersFailed` (Unit = Count). Order IDs stay in the log line, never in a dimension.

**Structured logs.** JSON logs with `level`, `message`, `orderId`, `outcome`, `errorType`, `durationMs`.
The incoming event is never logged. Log retention is 7 days (set in the template).

**Saved Logs Insights query** (`orders/errors-by-type`, created by the template):

    fields @timestamp, errorType
    | filter level = "ERROR"
    | stats count(*) as n by errorType
    | sort n desc
    | limit 20

Second saved query (`orders/p95-latency-by-outcome`):

    fields @timestamp, outcome, durationMs
    | filter ispresent(durationMs)
    | stats pct(durationMs, 95) as p95, count(*) as calls by outcome, bin(5m)
    | sort p95 desc

**Alarm.** `DlqNotEmptyAlarm` (symptom: a message failed every retry) notifies the SNS topic
`AlertsTopic`; the e-mail subscription is confirmed.

**Dashboard.** `dashboards/orders-dev.json` (traffic, business metrics, errors, latency, saturation and the
alarm widget). Recreate it with `python3 practice8/make_dashboard.py orders-dev`.

**Tracing.** Lambda active tracing (X-Ray) with Powertools `Tracer`; one trace shows API/SNS, SQS, Lambda and
DynamoDB on the trace map.

**Cost budget.** Monthly cost budget `orders-monthly` with alerts at 50 % and 100 % of the amount (e-mail).
