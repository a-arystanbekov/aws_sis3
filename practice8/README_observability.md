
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
