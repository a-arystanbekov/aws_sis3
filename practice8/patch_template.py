#!/usr/bin/env python3
"""Practice 8: add observability to template.yaml (structured logs, EMF metric, X-Ray, saved queries).

Usage (from the folder that contains template.yaml):
    python3 practice8/patch_template.py            # patches ./template.yaml
    python3 practice8/patch_template.py path/to/template.yaml

It checks every anchor first and changes nothing if one is missing.
A backup is written to template.yaml.bak. Running it twice is safe.
"""
import re
import shutil
import sys

LAYER = '{{resolve:ssm:/aws/service/powertools/python/x86_64/python3.13/latest}}'

NEW_CODE = '''\
import json
import os
import time

import boto3
from aws_lambda_powertools import Logger, Metrics, Tracer
from aws_lambda_powertools.metrics import MetricUnit

logger = Logger(service="orders-consumer")
tracer = Tracer(service="orders-consumer")
metrics = Metrics(namespace="CourseProject/Orders", service="orders-consumer")

ddb = boto3.client("dynamodb")
PROCESSED = os.environ["PROCESSED_TABLE"]
STATS = os.environ["STATS_TABLE"]


def is_duplicate(err):
    reasons = err.response.get("CancellationReasons", [])
    return any(r.get("Code") == "ConditionalCheckFailed" for r in reasons)


def elapsed_ms(started):
    return int((time.time() - started) * 1000)


@logger.inject_lambda_context
@tracer.capture_lambda_handler
@metrics.log_metrics
def lambda_handler(event, context):
    failed = []
    processed = duplicates = errors = 0
    for r in event["Records"]:
        started = time.time()
        order_id = "unknown"
        try:
            order_id = json.loads(r["body"])["orderId"]
            ddb.transact_write_items(TransactItems=[
                {"Put": {"TableName": PROCESSED,
                         "Item": {"pk": {"S": order_id}},
                         "ConditionExpression": "attribute_not_exists(pk)"}},
                {"Update": {"TableName": STATS,
                            "Key": {"pk": {"S": "orders_count"}},
                            "UpdateExpression": "ADD #c :one",
                            "ExpressionAttributeNames": {"#c": "count"},
                            "ExpressionAttributeValues": {":one": {"N": "1"}}}},
            ])
            processed += 1
            logger.info("order_processed", extra={
                "orderId": order_id, "outcome": "processed",
                "durationMs": elapsed_ms(started)})
        except ddb.exceptions.TransactionCanceledException as e:
            if is_duplicate(e):
                duplicates += 1
                logger.info("order_duplicate", extra={
                    "orderId": order_id, "outcome": "duplicate",
                    "durationMs": elapsed_ms(started)})
            else:
                errors += 1
                failed.append({"itemIdentifier": r["messageId"]})
                logger.error("order_failed", extra={
                    "orderId": order_id, "messageId": r["messageId"],
                    "outcome": "failed", "errorType": type(e).__name__,
                    "durationMs": elapsed_ms(started)})
        except Exception as e:
            errors += 1
            failed.append({"itemIdentifier": r["messageId"]})
            logger.error("order_failed", extra={
                "orderId": order_id, "messageId": r["messageId"],
                "outcome": "failed", "errorType": type(e).__name__,
                "bodySize": len(r.get("body", "")),
                "durationMs": elapsed_ms(started)})
    metrics.add_metric(name="OrdersProcessed", unit=MetricUnit.Count, value=processed)
    metrics.add_metric(name="OrdersDuplicate", unit=MetricUnit.Count, value=duplicates)
    metrics.add_metric(name="OrdersFailed", unit=MetricUnit.Count, value=errors)
    return {"batchItemFailures": failed}
'''

QUERIES = '''\
  # ---------- Observability: saved Logs Insights queries (Practice 8) ----------
  ErrorsByTypeQuery:
    Type: AWS::Logs::QueryDefinition
    Properties:
      Name: orders/errors-by-type
      LogGroupNames:
        - !Ref ConsumerLogGroup
      QueryString: |
        fields @timestamp, errorType
        | filter level = "ERROR"
        | stats count(*) as n by errorType
        | sort n desc
        | limit 20

  LatencyByOutcomeQuery:
    Type: AWS::Logs::QueryDefinition
    Properties:
      Name: orders/p95-latency-by-outcome
      LogGroupNames:
        - !Ref ConsumerLogGroup
      QueryString: |
        fields @timestamp, outcome, durationMs
        | filter ispresent(durationMs)
        | stats pct(durationMs, 95) as p95, count(*) as calls by outcome, bin(5m)
        | sort p95 desc
'''

HEADER = re.compile(r'^  [A-Za-z][A-Za-z0-9]*:\s*$')


def indent(line):
    return len(line) - len(line.lstrip(' '))


def find_block(lines, name):
    """Return (start, end) of resource `name` (end is exclusive)."""
    start = next((i for i, l in enumerate(lines) if re.match(rf'^  {name}:\s*$', l)), None)
    if start is None:
        return None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if HEADER.match(lines[i]) or re.match(r'^\S', lines[i]):
            end = i
            break
    return start, end


def fail(msg):
    print("ERROR:", msg)
    print("Nothing was changed. Send this message to your helper.")
    sys.exit(1)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "template.yaml"
    try:
        text = open(path, encoding="utf-8").read()
    except FileNotFoundError:
        fail(f"{path} not found. Run this from the folder that contains template.yaml (cd ~/sis3).")
    lines = text.split("\n")
    report = []

    # ---- locate everything first ----
    fn = find_block(lines, "ConsumerFunction")
    role = find_block(lines, "ConsumerRole")
    if fn is None:
        fail("resource ConsumerFunction not found")
    if role is None:
        fail("resource ConsumerRole not found")
    if find_block(lines, "ConsumerLogGroup") is None:
        fail("resource ConsumerLogGroup not found (the saved queries refer to it)")
    outputs = next((i for i, l in enumerate(lines) if re.match(r'^Outputs:\s*$', l)), None)
    if outputs is None:
        fail("the 'Outputs:' section was not found")

    # ---- edit 3 (role) first: it is above or below the function, so work from the bottom up ----
    # We apply edits from the bottom of the file to the top so earlier indexes stay valid.

    # edit 4: queries before Outputs
    if "ErrorsByTypeQuery:" in text:
        report.append("queries: already present, skipped")
    else:
        lines[outputs:outputs] = QUERIES.split("\n") + [""]
        report.append("queries: added 2 saved Logs Insights queries before Outputs")

    # recompute blocks after the insertion (insertion is below both blocks, but be safe)
    fn = find_block(lines, "ConsumerFunction")
    role = find_block(lines, "ConsumerRole")

    # edit 2 + 1: function (code first, then properties above it)
    f_start, f_end = fn
    zip_idx = next((i for i in range(f_start, f_end) if re.match(r'^        ZipFile: \|\s*$', lines[i])), None)
    if zip_idx is None:
        fail("'ZipFile: |' not found inside ConsumerFunction (is the code inline?)")
    code_end = zip_idx + 1
    last_code = zip_idx
    j = zip_idx + 1
    while j < f_end:
        if lines[j].strip() == "":
            j += 1
            continue
        if indent(lines[j]) >= 10:
            last_code = j
            j += 1
            continue
        break
    code_end = last_code + 1
    if "aws_lambda_powertools" in "\n".join(lines[zip_idx:code_end]):
        report.append("function code: already uses Powertools, skipped")
    else:
        new = [("          " + l) if l.strip() else "" for l in NEW_CODE.rstrip("\n").split("\n")]
        lines[zip_idx + 1:code_end] = new
        report.append("function code: replaced with structured logging + EMF metrics + tracing")

    fn = find_block(lines, "ConsumerFunction")
    f_start, f_end = fn
    block_text = "\n".join(lines[f_start:f_end])
    run_idx = next((i for i in range(f_start, f_end) if re.match(r'^      Runtime:', lines[i])), None)
    if run_idx is None:
        fail("'Runtime:' not found inside ConsumerFunction")
    if "TracingConfig:" in block_text and "Layers:" in block_text:
        report.append("function properties: TracingConfig and Layers already present, skipped")
    else:
        add = []
        if "TracingConfig:" not in block_text:
            add += ["      TracingConfig:", "        Mode: Active"]
        if "Layers:" not in block_text:
            add += ["      Layers:", f'        - "{LAYER}"']
        lines[run_idx + 1:run_idx + 1] = add
        report.append("function properties: added TracingConfig Active and the Powertools layer")

    # edit 3: role managed policy
    role = find_block(lines, "ConsumerRole")
    r_start, r_end = role
    role_text = "\n".join(lines[r_start:r_end])
    mp = next((i for i in range(r_start, r_end) if re.match(r'^      ManagedPolicyArns:\s*$', lines[i])), None)
    if mp is None:
        fail("'ManagedPolicyArns:' not found inside ConsumerRole")
    if "AWSXRayDaemonWriteAccess" in role_text:
        report.append("role: X-Ray write policy already present, skipped")
    else:
        lines[mp + 1:mp + 1] = ["        - arn:aws:iam::aws:policy/AWSXRayDaemonWriteAccess"]
        report.append("role: attached AWSXRayDaemonWriteAccess")

    shutil.copyfile(path, path + ".bak")
    open(path, "w", encoding="utf-8").write("\n".join(lines))
    print("Backup saved to", path + ".bak")
    for r in report:
        print(" -", r)
    print("Next: cfn-lint", path)


if __name__ == "__main__":
    main()
