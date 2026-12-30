"use client";

import { Check, Undo2, X } from "lucide-react";
import { formatDistanceToNow } from "date-fns";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { DreamAction, DreamDecision, DreamMemory } from "@/types/api";

export const ACTION_LABELS: Record<DreamAction, string> = {
  supersede: "Replace",
  merge: "Merge",
  correct: "Correct",
  expire: "Expire",
  synthesize: "Pattern",
};

const COLUMN_LABELS: Record<DreamAction, [string, string]> = {
  supersede: ["Outdated, will be hidden", "Current version"],
  merge: ["Duplicate, will be hidden", "Fuller memory that stays"],
  correct: ["Stays visible with a correction", "Newer memory"],
  expire: ["Passing state, will expire", ""],
  synthesize: ["New pattern", ""],
};

const STATUS_LABELS: Record<string, string> = {
  pending: "Waiting",
  applied: "Applied",
  rejected: "Rejected",
  undone: "Undone",
  stale: "No longer applies",
};

export type Operation = "apply" | "reject" | "undo";

interface DecisionCardProps {
  decision: DreamDecision;
  busy: boolean;
  onDecide: (decision: DreamDecision, operation: Operation) => void;
}

function MemoryText({
  label,
  memory,
}: {
  label: string;
  memory?: DreamMemory | null;
}) {
  return (
    <div className="min-w-0 space-y-1.5">
      <p className="text-xs font-medium text-onSurface-default-tertiary">
        {label}
        {memory?.created_at && ` · ${memory.created_at.slice(0, 10)}`}
      </p>
      <p className="whitespace-pre-wrap break-words text-sm leading-6">
        {memory?.memory ?? "This memory was deleted."}
      </p>
    </div>
  );
}

export function DecisionCard({ decision, busy, onDecide }: DecisionCardProps) {
  const [memoryLabel, targetLabel] = COLUMN_LABELS[decision.action];
  const when = decision.decided_at ?? decision.created_at;

  return (
    <Card>
      <CardContent className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-onSurface-default-tertiary">
            <Badge variant="outline">{ACTION_LABELS[decision.action]}</Badge>
            {decision.status !== "pending" && (
              <Badge variant="secondary">
                {STATUS_LABELS[decision.status]}
              </Badge>
            )}
            <span className="break-all">{decision.bucket || "No agent"}</span>
            <span>{Math.round(decision.confidence * 100)}% sure</span>
            <span>
              {formatDistanceToNow(new Date(when), { addSuffix: true })}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            {decision.status === "pending" && (
              <>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => onDecide(decision, "reject")}
                >
                  <X className="mr-1.5 size-3.5" /> Reject
                </Button>
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() => onDecide(decision, "apply")}
                >
                  <Check className="mr-1.5 size-3.5" /> Apply
                </Button>
              </>
            )}
            {decision.status === "applied" && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => onDecide(decision, "undo")}
              >
                <Undo2 className="mr-1.5 size-3.5" /> Undo
              </Button>
            )}
          </div>
        </div>

        <div className={targetLabel ? "grid gap-5 lg:grid-cols-2" : undefined}>
          <MemoryText label={memoryLabel} memory={decision.memory} />
          {targetLabel && (
            <MemoryText label={targetLabel} memory={decision.target} />
          )}
        </div>

        {(decision.reason || decision.details.expiration_date) && (
          <p className="border-t border-memBorder-primary pt-3 text-sm text-onSurface-default-secondary">
            {decision.reason}
            {decision.details.expiration_date &&
              ` (expires ${decision.details.expiration_date})`}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
