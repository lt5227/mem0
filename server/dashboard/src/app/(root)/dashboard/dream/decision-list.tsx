"use client";

import { useEffect, useState } from "react";
import { api } from "@/utils/api";
import { DREAM_ENDPOINTS } from "@/utils/api-endpoints";
import { DreamAction, DreamDecision } from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { getErrorMessage } from "@/lib/error-message";
import { toast } from "@/components/ui/use-toast";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { EmptyState } from "@/components/self-hosted/empty-state";
import { ACTION_LABELS, DecisionCard, Operation } from "./decision-card";

const PAGE_SIZE = 20;

interface DecisionListProps {
  /** The review queue holds pending decisions; the activity log holds all others. */
  queue: boolean;
  onChange: () => void;
}

export function DecisionList({ queue, onChange }: DecisionListProps) {
  const [action, setAction] = useState<DreamAction | "all">("all");
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);

  const { data, error, refetch } = useApiQuery<{
    items: DreamDecision[];
    total: number;
  }>(
    async () => {
      const response = await api.get(DREAM_ENDPOINTS.DECISIONS, {
        params: {
          status: queue ? "pending" : undefined,
          settled: !queue,
          action: action === "all" ? undefined : action,
          limit: PAGE_SIZE,
          offset: page * PAGE_SIZE,
        },
      });
      return response.data;
    },
    { enabled: false, errorToast: "Failed to load decisions" },
  );

  useEffect(() => {
    void refetch();
  }, [action, page, refetch]);

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Applying the last decision of the last page leaves that page empty.
  useEffect(() => {
    if (data && page > 0 && page >= pages) setPage(pages - 1);
  }, [data, page, pages]);

  const run = async (request: () => Promise<string>) => {
    setBusy(true);
    try {
      toast({ title: await request(), variant: "success" });
    } catch (error) {
      toast({
        title: "Could not change the decision",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    } finally {
      await refetch();
      onChange();
      setBusy(false);
    }
  };

  const decide = (decision: DreamDecision, operation: Operation) =>
    run(async () => {
      await api.post(DREAM_ENDPOINTS.DECIDE(decision.id, operation));
      return {
        apply: "Change applied",
        reject: "Proposal rejected",
        undo: "Change undone",
      }[operation];
    });

  const decidePage = (operation: "apply" | "reject") =>
    run(async () => {
      const { data: result } = await api.post(DREAM_ENDPOINTS.BULK, {
        operation,
        ids: items.map((item) => item.id),
      });
      const skipped = result.conflicts
        ? `, ${result.conflicts} no longer applied`
        : "";
      return operation === "apply"
        ? `${result.done} changes applied${skipped}`
        : `${result.done} proposals rejected${skipped}`;
    });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Select
          value={action}
          onValueChange={(value) => {
            setPage(0);
            setAction(value as DreamAction | "all");
          }}
        >
          <SelectTrigger className="w-44" aria-label="Filter by action">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All actions</SelectItem>
            {Object.entries(ACTION_LABELS)
              .filter(([value]) => !queue || value !== "synthesize")
              .map(([value, label]) => (
                <SelectItem key={value} value={value}>
                  {label}
                </SelectItem>
              ))}
          </SelectContent>
        </Select>
        {queue && items.length > 0 && (
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => decidePage("reject")}
            >
              Reject these {items.length}
            </Button>
            <Button
              size="sm"
              disabled={busy}
              onClick={() => decidePage("apply")}
            >
              Apply these {items.length}
            </Button>
          </div>
        )}
      </div>

      {!data && !error ? (
        <TableSkeleton rows={4} columns={3} />
      ) : items.length === 0 ? (
        <EmptyState
          title={queue ? "Nothing to review" : "No activity yet"}
          description={
            queue
              ? "Proposals appear here when a new memory affects an older one."
              : "Every change that Dream makes is listed here and can be undone."
          }
        />
      ) : (
        items.map((decision) => (
          <DecisionCard
            key={decision.id}
            decision={decision}
            busy={busy}
            onDecide={decide}
          />
        ))
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm text-onSurface-default-tertiary">
          <span>
            Page {page + 1} of {pages} · {total} in total
          </span>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={page === 0}
              onClick={() => setPage((value) => value - 1)}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={page >= pages - 1}
              onClick={() => setPage((value) => value + 1)}
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
