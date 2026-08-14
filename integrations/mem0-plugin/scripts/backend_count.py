#!/usr/bin/env python3
"""Print the number of memories visible in the active plugin scope."""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from _backend import auth_headers, endpoint, extract_self_hosted_scope, is_self_hosted
from _identity import resolve_api_key, resolve_user_id
from _project import resolve_project_id


def count_memories() -> int | str:
    api_key = resolve_api_key()
    user_id = resolve_user_id()
    project_id = resolve_project_id(os.environ.get("MEM0_CWD"))
    global_search = os.environ.get("MEM0_GLOBAL_SEARCH", "false").lower() == "true"
    if global_search:
        filters = {"user_id": user_id} if is_self_hosted() else {"OR": [{"user_id": "*"}]}
    else:
        filters = {"AND": [{"user_id": user_id}, {"app_id": project_id}]}

    if is_self_hosted():
        params = extract_self_hosted_scope(filters)
        params["top_k"] = 1000
        req = urllib.request.Request(
            f"{endpoint('list')}?{urllib.parse.urlencode(params)}",
            headers=auth_headers(api_key, json_content=False),
            method="GET",
        )
    else:
        req = urllib.request.Request(
            f"{endpoint('list')}?page=1&page_size=1",
            headers=auth_headers(api_key),
            data=json.dumps({"filters": filters}).encode(),
            method="POST",
        )

    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read())
        if isinstance(data, dict) and "count" in data:
            return int(data["count"])
        rows = data.get("results", []) if isinstance(data, dict) else data
        return len(rows) if isinstance(rows, list) else 0
    except Exception:
        return "?"


if __name__ == "__main__":
    print(count_memories())
