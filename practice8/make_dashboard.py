#!/usr/bin/env python3
"""Practice 8: build the CloudWatch dashboard JSON from a deployed stack and publish it.

Usage (from ~/sis3):
    python3 practice8/make_dashboard.py orders-dev

Writes dashboards/<stack>.json (commit it to the repo) and runs `aws cloudwatch put-dashboard`.
Needs only the AWS CLI. Region comes from AWS_DEFAULT_REGION (default us-east-1).
"""
import json
import os
import subprocess
import sys

STACK = sys.argv[1] if len(sys.argv) > 1 else "orders-dev"
REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")


def aws(*args):
    out = subprocess.run(["aws", *args], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit("aws " + " ".join(args) + "\n" + out.stderr)
    return out.stdout.strip()


def physical_id(logical):
    return aws("cloudformation", "describe-stack-resource", "--stack-name", STACK,
               "--logical-resource-id", logical,
               "--query", "StackResourceDetail.PhysicalResourceId", "--output", "text")


def main():
    account = aws("sts", "get-caller-identity", "--query", "Account", "--output", "text")
    fn = physical_id("ConsumerFunction")
    queue = physical_id("OrdersQueue").rsplit("/", 1)[-1]       # physical id of a queue is its URL
    dlq = physical_id("OrdersDLQ").rsplit("/", 1)[-1]
    alb_arn = physical_id("Alb")
    lb = alb_arn.split(":loadbalancer/", 1)[1]                  # app/<name>/<hash>
    alarm = aws("cloudformation", "describe-stacks", "--stack-name", STACK, "--query",
                "Stacks[0].Outputs[?OutputKey=='DlqAlarmName'].OutputValue", "--output", "text")
    if not alarm or alarm == "None":
        sys.exit("Output DlqAlarmName not found in the stack")
    alarm_arn = f"arn:aws:cloudwatch:{REGION}:{account}:alarm:{alarm}"

    ns = "CourseProject/Orders"
    svc = ["service", "orders-consumer"]
    W = 12

    def metric_widget(x, y, title, metrics, stat="Sum", period=60, w=W, h=6, extra=None):
        props = {"metrics": metrics, "view": "timeSeries", "stacked": False,
                 "region": REGION, "stat": stat, "period": period, "title": title}
        if extra:
            props.update(extra)
        return {"type": "metric", "x": x, "y": y, "width": w, "height": h, "properties": props}

    widgets = [
        {"type": "alarm", "x": 0, "y": 0, "width": 24, "height": 3,
         "properties": {"title": "Alarm status (symptom: DLQ depth > 0)", "alarms": [alarm_arn]}},

        # Traffic
        metric_widget(0, 3, "Traffic: ALB requests and Lambda invocations", [
            ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", lb, {"label": "ALB RequestCount"}],
            ["AWS/Lambda", "Invocations", "FunctionName", fn, {"label": "Lambda Invocations"}],
        ]),
        metric_widget(12, 3, "Business: orders per minute (custom EMF metrics)", [
            [ns, "OrdersProcessed", *svc],
            [ns, "OrdersDuplicate", *svc],
            [ns, "OrdersFailed", *svc],
        ]),

        # Errors
        metric_widget(0, 9, "Errors: ALB 5xx rate % and DLQ depth", [
            [{"expression": "IF(m1>0, 100*m2/m1, 0)", "label": "ALB 5xx rate %", "id": "e1"}],
            ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", lb, {"id": "m1", "visible": False}],
            ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "LoadBalancer", lb,
             {"id": "m2", "visible": False}],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", dlq,
             {"label": "DLQ messages", "yAxis": "right"}],
        ]),

        # Latency
        metric_widget(12, 9, "Latency: ALB TargetResponseTime p50 / p95 / p99 (s)", [
            ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", lb, {"stat": "p50", "label": "p50"}],
            ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", lb, {"stat": "p95", "label": "p95"}],
            ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", lb, {"stat": "p99", "label": "p99"}],
        ]),
        metric_widget(0, 15, "Latency: Lambda Duration p50 / p95 / p99 (ms)", [
            ["AWS/Lambda", "Duration", "FunctionName", fn, {"stat": "p50", "label": "p50"}],
            ["AWS/Lambda", "Duration", "FunctionName", fn, {"stat": "p95", "label": "p95"}],
            ["AWS/Lambda", "Duration", "FunctionName", fn, {"stat": "p99", "label": "p99"}],
        ]),

        # Saturation
        metric_widget(12, 15, "Saturation: concurrency, throttles, queue age", [
            ["AWS/Lambda", "ConcurrentExecutions", "FunctionName", fn, {"stat": "Maximum"}],
            ["AWS/Lambda", "Throttles", "FunctionName", fn, {"stat": "Sum"}],
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", queue,
             {"stat": "Maximum", "yAxis": "right", "label": "oldest message age (s)"}],
        ]),
    ]
    body = {"widgets": widgets}

    os.makedirs("dashboards", exist_ok=True)
    path = f"dashboards/{STACK}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(body, f, indent=2)
    print("wrote", path)

    aws("cloudwatch", "put-dashboard", "--dashboard-name", STACK, "--dashboard-body", f"file://{path}")
    print(f"dashboard '{STACK}' published:")
    print(f"https://{REGION}.console.aws.amazon.com/cloudwatch/home?region={REGION}#dashboards:name={STACK}")


if __name__ == "__main__":
    main()
