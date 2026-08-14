"""Expose the local Mem0 REST API as a stdio MCP server.

Claude Code and Codex each start their own copy of this process. Both copies
point at the same REST API and use the same identity, so they read and write the
same memories.
"""

import os
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

MEM0_API_URL = os.environ.get("MEM0_API_URL", "http://127.0.0.1:8888").rstrip("/")
MEM0_API_KEY = os.environ.get("MEM0_API_KEY")
MEM0_USER_ID = os.environ.get("MEM0_USER_ID", "local-user")
MEM0_AGENT_ID = os.environ.get("MEM0_AGENT_ID", "coding-agents")
MEM0_CLIENT_NAME = os.environ.get("MEM0_CLIENT_NAME", "mcp-client")
MEM0_TIMEOUT_SECONDS = float(os.environ.get("MEM0_TIMEOUT_SECONDS", "60"))

mcp = FastMCP(
    "local-mem0",
    instructions=(
        "Use these tools to preserve durable user preferences, project decisions, "
        "constraints, and useful context. Search before answering when prior context may help."
    ),
)


def _headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if MEM0_API_KEY:
        headers["X-API-Key"] = MEM0_API_KEY
    return headers


async def _request(method: str, path: str, **kwargs: Any) -> Any:
    try:
        async with httpx.AsyncClient(timeout=MEM0_TIMEOUT_SECONDS) as client:
            response = await client.request(method, f"{MEM0_API_URL}{path}", headers=_headers(), **kwargs)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text
        raise RuntimeError(f"Mem0 API returned HTTP {exc.response.status_code}: {detail}") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Cannot reach Mem0 API at {MEM0_API_URL}: {exc}") from exc


@mcp.tool()
async def add_memory(content: str, infer: bool = True, metadata: dict[str, Any] | None = None) -> Any:
    """Store durable information in shared memory.

    Use this for stable preferences, project decisions, constraints, conventions,
    and facts that should be available to both Claude Code and Codex.
    """
    combined_metadata = {"source": MEM0_CLIENT_NAME}
    if metadata:
        combined_metadata.update(metadata)
    payload = {
        "messages": [{"role": "user", "content": content}],
        "user_id": MEM0_USER_ID,
        "agent_id": MEM0_AGENT_ID,
        "metadata": combined_metadata,
        "infer": infer,
    }
    return await _request("POST", "/memories", json=payload)


@mcp.tool()
async def search_memories(query: str, limit: int = 10) -> Any:
    """Search shared memory for context related to a question or task."""
    payload = {
        "query": query,
        "filters": {"user_id": MEM0_USER_ID, "agent_id": MEM0_AGENT_ID},
        "top_k": limit,
    }
    return await _request("POST", "/search", json=payload)


@mcp.tool()
async def list_memories(limit: int = 50) -> Any:
    """List recent memories shared by Claude Code and Codex."""
    params = {"user_id": MEM0_USER_ID, "agent_id": MEM0_AGENT_ID, "top_k": limit}
    return await _request("GET", "/memories", params=params)


@mcp.tool()
async def get_memory(memory_id: str) -> Any:
    """Get one memory by its ID."""
    return await _request("GET", f"/memories/{memory_id}")


@mcp.tool()
async def update_memory(memory_id: str, content: str) -> Any:
    """Replace the text of an existing shared memory."""
    return await _request("PUT", f"/memories/{memory_id}", json={"text": content})


@mcp.tool()
async def delete_memory(memory_id: str) -> Any:
    """Delete one shared memory by its ID."""
    return await _request("DELETE", f"/memories/{memory_id}")


if __name__ == "__main__":
    mcp.run(transport="stdio")
