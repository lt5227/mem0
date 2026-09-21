"use client";

import { useEffect, useMemo, useState } from "react";
import { format, formatDistanceToNow } from "date-fns";
import { RefreshCw, Search, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/shared/data-table";
import { PageHeading } from "@/components/shared/page-heading";
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { EmptyState } from "@/components/self-hosted/empty-state";
import DeleteConfirmationModal from "@/components/ui/delete-confirmation-modal";
import { CategoriesDisplay } from "@/components/ui/categories-display";
import { UpgradeBanner } from "@/components/self-hosted/upgrade-banner";
import { toast } from "@/components/ui/use-toast";
import { markdownToPlainText } from "@/components/misc/markdown-content";
import { getErrorMessage } from "@/lib/error-message";
import { api } from "@/utils/api";
import { MEMORY_ENDPOINTS } from "@/utils/api-endpoints";
import { useApiQuery } from "@/hooks/use-api-query";
import { Memory } from "@/types/api";
import { MemoryDetailDialog } from "./memory-detail-dialog";

const PAGE_SIZE = 20;
// Keep in sync with ALL_MEMORIES_LIMIT in server/main.py.
const MEMORY_FETCH_LIMIT = 1000;

export default function MemoriesPage() {
  const [userId, setUserId] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("created-desc");
  const [createdFrom, setCreatedFrom] = useState("");
  const [createdTo, setCreatedTo] = useState("");
  const invalidRange = Boolean(
    createdFrom &&
    createdTo &&
    new Date(createdFrom).getTime() > new Date(createdTo).getTime(),
  );
  const clearFilters = () => {
    setSearch("");
    setCreatedFrom("");
    setCreatedTo("");
    setPage(0);
  };
  const [selectedMemory, setSelectedMemory] = useState<Memory | null>(null);
  const [memoryToDelete, setMemoryToDelete] = useState<Memory | null>(null);
  const [page, setPage] = useState(0);
  const apiUrl = process.env.NEXT_PUBLIC_API_URL || "";

  const {
    data: memories = [],
    isLoading,
    refetch,
  } = useApiQuery<Memory[]>(
    async () => {
      const params = userId.trim()
        ? { user_id: userId.trim(), top_k: MEMORY_FETCH_LIMIT }
        : { top_k: MEMORY_FETCH_LIMIT };
      const res = await api.get(MEMORY_ENDPOINTS.BASE, { params });
      const raw = res.data?.results ?? res.data ?? [];
      return Array.isArray(raw) ? raw : [];
    },
    { errorToast: "Failed to load memories", initialData: [] },
  );

  const filteredMemories = useMemo(() => {
    const query = search.trim().toLowerCase();
    const from = createdFrom ? new Date(createdFrom).getTime() : null;
    // Include the entire selected ending second, including fractional timestamps.
    const to = createdTo ? new Date(createdTo).getTime() + 999 : null;
    if (invalidRange) return [];
    const filtered = memories.filter((memory) => {
      const matchesQuery =
        !query ||
        [memory.memory, memory.user_id, memory.agent_id, memory.run_id]
          .filter(Boolean)
          .some((field) => String(field).toLowerCase().includes(query));
      const created = memory.created_at
        ? new Date(memory.created_at).getTime()
        : NaN;
      return (
        matchesQuery &&
        ((from === null && to === null) ||
          (Number.isFinite(created) &&
            (from === null || created >= from) &&
            (to === null || created <= to)))
      );
    });
    const direction = sort.endsWith("asc") ? 1 : -1;
    return filtered.sort((a, b) => {
      if (sort.startsWith("agent")) {
        if (!a.agent_id || !b.agent_id)
          return a.agent_id ? -1 : b.agent_id ? 1 : a.id.localeCompare(b.id);
        return (
          direction * a.agent_id.localeCompare(b.agent_id) ||
          a.id.localeCompare(b.id)
        );
      }
      const left = a.created_at ? new Date(a.created_at).getTime() : NaN;
      const right = b.created_at ? new Date(b.created_at).getTime() : NaN;
      if (!Number.isFinite(left) || !Number.isFinite(right)) {
        return Number.isFinite(left)
          ? -1
          : Number.isFinite(right)
            ? 1
            : a.id.localeCompare(b.id);
      }
      return direction * (left - right) || a.id.localeCompare(b.id);
    });
  }, [memories, search, sort, createdFrom, createdTo, invalidRange]);

  const totalPages = Math.ceil(filteredMemories.length / PAGE_SIZE);
  const paginatedMemories = filteredMemories.slice(
    page * PAGE_SIZE,
    (page + 1) * PAGE_SIZE,
  );

  // Keep the current page valid when the result set shrinks.
  useEffect(() => {
    if (page > 0 && page > totalPages - 1) setPage(Math.max(0, totalPages - 1));
  }, [page, totalPages]);

  const selectedIndex = selectedMemory
    ? paginatedMemories.findIndex((item) => item.id === selectedMemory.id)
    : -1;

  const handleNavigate = (direction: -1 | 1) => {
    if (selectedIndex < 0) return;
    const next = paginatedMemories[selectedIndex + direction];
    if (next) setSelectedMemory(next);
  };

  const handleDelete = async () => {
    if (!memoryToDelete) return;
    try {
      await api.delete(MEMORY_ENDPOINTS.BY_ID(memoryToDelete.id));
      toast({ title: "Memory deleted", variant: "success" });
      if (selectedMemory?.id === memoryToDelete.id) setSelectedMemory(null);
      setMemoryToDelete(null);
      void refetch();
    } catch (error) {
      toast({
        title: "Failed to delete memory",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    }
  };

  const columns = [
    {
      key: "memory" as keyof Memory,
      label: "Content",
      width: 420,
      render: (value: string) => (
        <span className="line-clamp-2 text-sm leading-6 text-onSurface-default-primary">
          {markdownToPlainText(value)}
        </span>
      ),
    },
    {
      key: "categories" as keyof Memory,
      label: "Categories",
      width: 140,
      render: (value: string[] | undefined) =>
        value && value.length > 0 ? (
          <CategoriesDisplay categories={value} />
        ) : (
          <span className="text-onSurface-default-tertiary">--</span>
        ),
    },
    {
      key: "user_id" as keyof Memory,
      label: "User",
      width: 100,
      render: (value: string | undefined) => (
        <span className="block truncate" title={value || undefined}>
          {value || "--"}
        </span>
      ),
    },
    {
      key: "agent_id" as keyof Memory,
      label: "Agent",
      width: 120,
      render: (value: string | undefined) => (
        <span
          className="block truncate text-onSurface-default-secondary"
          title={value || undefined}
        >
          {value || "--"}
        </span>
      ),
    },
    {
      key: "created_at" as keyof Memory,
      label: "Created",
      width: 120,
      render: (value: string) => {
        if (!value) return "--";
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) return "--";
        return (
          <span
            className="block truncate text-sm text-onSurface-default-secondary"
            title={date.toLocaleString()}
          >
            {formatDistanceToNow(date, { addSuffix: true })}
          </span>
        );
      },
    },
    {
      key: "created_at" as keyof Memory,
      label: "Created time (local)",
      width: 200,
      render: (value: string | undefined) => {
        const date = value ? new Date(value) : null;
        if (!date || Number.isNaN(date.getTime())) return "--";
        const text = format(date, "yyyy-MM-dd HH:mm:ss");
        return (
          <span
            className="whitespace-nowrap text-sm text-onSurface-default-secondary"
            title={text}
          >
            {text}
          </span>
        );
      },
    },
    {
      key: "id" as keyof Memory,
      label: "",
      width: 60,
      align: "right" as const,
      render: (_value: string, row: Memory) => (
        <div className="flex justify-end">
          <Button
            variant="ghost"
            size="icon"
            className="size-7 text-onSurface-default-tertiary hover:text-onSurface-danger-primary"
            aria-label="Delete memory"
            onClick={(event) => {
              event.stopPropagation();
              setMemoryToDelete(row);
            }}
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-5">
      <PageHeading
        title="Memories"
        description="Everything Mem0 has remembered. Open a row to read the full content, rendered as markdown."
        actions={
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => void refetch()}
            disabled={isLoading}
          >
            <RefreshCw
              className={isLoading ? "size-3.5 animate-spin" : "size-3.5"}
            />
            Refresh
          </Button>
        }
      />

      {memories.length >= MEMORY_FETCH_LIMIT && (
        <UpgradeBanner
          id="memories-1k"
          message="1,000+ memories stored. Categories can help organize them."
          ctaLabel="Explore Cloud"
          ctaUrl="https://app.mem0.ai?utm_source=oss&utm_medium=dashboard-memories"
          variant="cloud"
        />
      )}

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-onSurface-default-tertiary" />
          <Input
            placeholder="Search memory content"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(0);
            }}
            className="w-72 pl-9"
          />
        </div>
        <Input
          placeholder="Filter by User ID (optional)"
          value={userId}
          onChange={(e) => setUserId(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              setPage(0);
              refetch();
            }
          }}
          className="w-64"
        />
        {!isLoading && memories.length > 0 && (
          <span className="text-sm text-onSurface-default-tertiary">
            {filteredMemories.length}
            {filteredMemories.length === 1 ? " memory" : " memories"}
            {search.trim() ? ` matching “${search.trim()}”` : ""}
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <label
            htmlFor="memory-sort"
            className="text-sm text-onSurface-default-secondary"
          >
            Sort by
          </label>
          <Select
            value={sort}
            onValueChange={(value) => {
              setSort(value);
              setPage(0);
            }}
          >
            <SelectTrigger id="memory-sort" className="w-60">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="created-desc">
                Created: newest first
              </SelectItem>
              <SelectItem value="created-asc">Created: oldest first</SelectItem>
              <SelectItem value="agent-asc">Agent: A–Z</SelectItem>
              <SelectItem value="agent-desc">Agent: Z–A</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <label
            htmlFor="created-from"
            className="text-sm text-onSurface-default-secondary"
          >
            Created from (local)
          </label>
          <Input
            id="created-from"
            type="datetime-local"
            step="1"
            value={createdFrom}
            max={createdTo || undefined}
            aria-invalid={invalidRange}
            aria-describedby={invalidRange ? "created-range-error" : undefined}
            onChange={(e) => {
              setCreatedFrom(e.target.value);
              setPage(0);
            }}
            className="w-64"
          />
        </div>
        <div className="space-y-1">
          <label
            htmlFor="created-to"
            className="text-sm text-onSurface-default-secondary"
          >
            Created to (local)
          </label>
          <Input
            id="created-to"
            type="datetime-local"
            step="1"
            value={createdTo}
            min={createdFrom || undefined}
            aria-invalid={invalidRange}
            aria-describedby={invalidRange ? "created-range-error" : undefined}
            onChange={(e) => {
              setCreatedTo(e.target.value);
              setPage(0);
            }}
            className="w-64"
          />
        </div>
        {(search || createdFrom || createdTo) && (
          <Button variant="outline" onClick={clearFilters}>
            Clear search &amp; dates
          </Button>
        )}
      </div>
      {invalidRange && (
        <p
          id="created-range-error"
          role="alert"
          className="text-sm text-onSurface-danger-primary"
        >
          Start time must be before or equal to end time.
        </p>
      )}
      <p className="text-xs text-onSurface-default-tertiary">
        Search, sorting and date filters apply to the loaded memories (up to
        1,000). Times use your browser’s local timezone.
      </p>

      {isLoading ? (
        <TableSkeleton rows={5} columns={7} />
      ) : memories.length === 0 ? (
        <EmptyState
          title="No memories yet"
          description="Create your first memory by sending a POST /memories request."
        >
          <pre className="text-xs text-left bg-surface-default-secondary p-3 rounded font-mono overflow-x-auto mt-3 max-w-lg">
            {`curl -X POST ${apiUrl}/memories \\
  -H "X-API-Key: <your-key>" \\
  -H "Content-Type: application/json" \\
  -d '{"messages": [{"role": "user", "content": "I like hiking"}], "user_id": "alice"}'`}
          </pre>
          <a
            href="https://docs.mem0.ai/open-source/features/rest-api#memory-operations"
            target="_blank"
            rel="noopener noreferrer"
            className="text-xs text-onSurface-default-tertiary underline underline-offset-4 hover:text-onSurface-default-primary mt-2"
          >
            REST API reference
          </a>
        </EmptyState>
      ) : filteredMemories.length === 0 ? (
        <EmptyState
          title="No matching memories"
          description="No loaded memories match your search and date range. Try different filters."
        >
          <Button variant="outline" size="sm" onClick={clearFilters}>
            Clear search &amp; dates
          </Button>
        </EmptyState>
      ) : (
        <>
          <Card className="border-memBorder-primary overflow-x-auto">
            <div className="min-w-[1100px]">
              <DataTable
                data={paginatedMemories}
                columns={columns}
                getRowKey={(row) => row.id}
                onRowClick={(row) => setSelectedMemory(row)}
                getRowClassName={(row) =>
                  selectedMemory?.id === row.id
                    ? "bg-surface-default-tertiary"
                    : undefined
                }
              />
            </div>
          </Card>
          {totalPages > 1 && (
            <div className="flex items-center justify-between text-sm text-onSurface-default-tertiary">
              <span>
                {page * PAGE_SIZE + 1}–
                {Math.min((page + 1) * PAGE_SIZE, filteredMemories.length)} of{" "}
                {filteredMemories.length}
              </span>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={page === 0}
                  onClick={() => setPage((p) => p - 1)}
                >
                  Previous
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={page >= totalPages - 1}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}

      <MemoryDetailDialog
        memory={selectedMemory}
        onOpenChange={(open) => {
          if (!open) setSelectedMemory(null);
        }}
        onDelete={(memory) => {
          // Close the detail modal first so the two dialogs never stack.
          setSelectedMemory(null);
          setMemoryToDelete(memory);
        }}
        onNavigate={handleNavigate}
        position={
          selectedIndex >= 0
            ? { index: selectedIndex, total: paginatedMemories.length }
            : undefined
        }
      />

      <DeleteConfirmationModal
        isOpen={!!memoryToDelete}
        onClose={() => setMemoryToDelete(null)}
        onConfirm={handleDelete}
        title="Delete memory"
        description="This memory will be permanently removed. This cannot be undone."
        itemName={memoryToDelete?.id ?? ""}
        confirmButtonText="Delete"
      />
    </div>
  );
}
