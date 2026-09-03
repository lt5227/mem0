import csv
import io
import json
from datetime import datetime, timezone
from typing import Literal

from auth import require_admin
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from memory_store import SCAN_LIMIT, filter_memories, list_memory_rows

router = APIRouter(prefix="/exports", tags=["exports"])

ExportFormat = Literal["json", "csv", "schema"]


def _utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _load_filtered(
    user_id: str | None,
    agent_id: str | None,
    run_id: str | None,
    category: str | None,
    created_after: datetime | None,
    created_before: datetime | None,
) -> list[dict]:
    return filter_memories(
        list_memory_rows(SCAN_LIMIT),
        user_id=user_id,
        agent_id=agent_id,
        run_id=run_id,
        category=category,
        created_after=_utc(created_after),
        created_before=_utc(created_before),
    )


@router.get("/preview")
def preview_export(
    user_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    category: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    _auth=Depends(require_admin),
):
    memories = _load_filtered(user_id, agent_id, run_id, category, created_after, created_before)
    return {"total": len(memories), "sample": memories[:5], "limit": SCAN_LIMIT, "truncated": len(memories) >= SCAN_LIMIT}


@router.get("/download")
def download_export(
    format: ExportFormat = Query("json"),
    user_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    category: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    _auth=Depends(require_admin),
):
    memories = _load_filtered(user_id, agent_id, run_id, category, created_after, created_before)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    if format == "schema":
        body = {
            "title": "Mem0MemoryExport",
            "type": "object",
            "properties": {
                "generated_at": {"type": "string", "format": "date-time"},
                "total": {"type": "integer"},
                "memories": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["id", "memory"],
                        "properties": {
                            "id": {"type": "string"},
                            "memory": {"type": "string"},
                            "user_id": {"type": ["string", "null"]},
                            "agent_id": {"type": ["string", "null"]},
                            "run_id": {"type": ["string", "null"]},
                            "categories": {"type": "array", "items": {"type": "string"}},
                            "metadata": {"type": "object"},
                            "created_at": {"type": ["string", "null"]},
                            "updated_at": {"type": ["string", "null"]},
                        },
                    },
                },
            },
        }
        content = json.dumps(body, ensure_ascii=False, indent=2)
        return Response(
            content=content,
            media_type="application/schema+json",
            headers={"Content-Disposition": f'attachment; filename="mem0-schema-{timestamp}.json"'},
        )

    if format == "csv":
        buffer = io.StringIO()
        fieldnames = [
            "id",
            "memory",
            "user_id",
            "agent_id",
            "run_id",
            "categories",
            "metadata",
            "created_at",
            "updated_at",
            "expiration_date",
        ]
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        for memory in memories:
            row = {key: memory.get(key) for key in fieldnames}
            row["categories"] = json.dumps(row["categories"], ensure_ascii=False)
            row["metadata"] = json.dumps(row["metadata"], ensure_ascii=False)
            writer.writerow(row)
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="mem0-export-{timestamp}.csv"'},
        )

    body = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total": len(memories),
        "memories": memories,
    }
    return Response(
        content=json.dumps(body, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="mem0-export-{timestamp}.json"'},
    )
