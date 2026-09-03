from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Literal

from auth import require_admin
from db import get_db
from fastapi import APIRouter, Depends, Query
from models import RequestLog
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

router = APIRouter(prefix="/analytics", tags=["analytics"])

RangeKey = Literal["24h", "7d", "30d"]
RANGE_TO_DELTA = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
ANALYTICS_ROW_LIMIT = 100_000


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, ceil(percentile * len(ordered)) - 1))]


def _bucket_start(value: datetime, range_key: RangeKey) -> datetime:
    value = value.astimezone(timezone.utc)
    if range_key == "24h":
        return value.replace(minute=0, second=0, microsecond=0)
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


@router.get("")
def get_analytics(
    range_key: RangeKey = Query("7d", alias="range"),
    _auth=Depends(require_admin),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    start = now - RANGE_TO_DELTA[range_key]
    logs = list(
        db.scalars(
            select(RequestLog)
            .where(RequestLog.created_at >= start)
            .order_by(desc(RequestLog.created_at))
            .limit(ANALYTICS_ROW_LIMIT)
        ).all()
    )
    total = len(logs)
    success = sum(log.status_code < 400 for log in logs)
    errors = total - success
    latencies = [log.latency_ms for log in logs]

    trend_buckets: dict[datetime, dict[str, float]] = defaultdict(
        lambda: {"requests": 0, "errors": 0, "latency_total": 0.0}
    )
    operations: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"count": 0, "errors": 0, "latency_total": 0.0}
    )
    status_groups = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0}

    for log in logs:
        bucket = trend_buckets[_bucket_start(log.created_at, range_key)]
        bucket["requests"] += 1
        bucket["errors"] += int(log.status_code >= 400)
        bucket["latency_total"] += log.latency_ms

        operation = operations[(log.method, log.path)]
        operation["count"] += 1
        operation["errors"] += int(log.status_code >= 400)
        operation["latency_total"] += log.latency_ms

        group = f"{min(5, max(2, log.status_code // 100))}xx"
        status_groups[group] += 1

    trend = [
        {
            "timestamp": timestamp.isoformat(),
            "requests": int(values["requests"]),
            "errors": int(values["errors"]),
            "avg_latency_ms": round(values["latency_total"] / values["requests"], 2),
        }
        for timestamp, values in sorted(trend_buckets.items())
    ]
    operation_rows = sorted(operations.items(), key=lambda item: item[1]["count"], reverse=True)[:12]

    return {
        "range": range_key,
        "from": start.isoformat(),
        "to": now.isoformat(),
        "total_requests": total,
        "success_rate": round((success / total) * 100, 1) if total else 0.0,
        "error_count": errors,
        "avg_latency_ms": round(sum(latencies) / total, 2) if total else 0.0,
        "p95_latency_ms": round(_percentile(latencies, 0.95), 2),
        "truncated": total >= ANALYTICS_ROW_LIMIT,
        "trend": trend,
        "operations": [
            {
                "method": method,
                "path": path,
                "count": int(values["count"]),
                "avg_latency_ms": round(values["latency_total"] / values["count"], 2),
                "error_rate": round((values["errors"] / values["count"]) * 100, 1),
            }
            for (method, path), values in operation_rows
        ],
        "status_codes": [{"name": name, "value": value} for name, value in status_groups.items()],
    }
