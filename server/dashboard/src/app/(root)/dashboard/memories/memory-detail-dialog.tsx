"use client";

import { useEffect, useRef, useState } from "react";
import { format, formatDistanceToNow } from "date-fns";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Code2,
  Copy,
  Eye,
  Trash2,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { CategoriesDisplay } from "@/components/ui/categories-display";
import { MarkdownContent } from "@/components/misc/markdown-content";
import { cn } from "@/lib/utils";
import { Memory } from "@/types/api";
import { MemoryLifecyclePanel } from "./memory-lifecycle-panel";

interface MemoryDetailDialogProps {
  memory: Memory | null;
  onOpenChange: (open: boolean) => void;
  onDelete: (memory: Memory) => void;
  onNavigate: (direction: -1 | 1) => void;
  position?: { index: number; total: number };
}

function formatTimestamp(value?: string) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return {
    absolute: format(date, "MMM d, yyyy 'at' HH:mm"),
    relative: formatDistanceToNow(date, { addSuffix: true }),
  };
}

function CopyButton({
  value,
  label = "Copy",
  className,
}: {
  value: string;
  label?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  return (
    <Button
      variant="outline"
      size="sm"
      className={cn("gap-1.5", className)}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setCopied(true);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? (
        <Check className="size-3.5 text-onSurface-positive-primary" />
      ) : (
        <Copy className="size-3.5" />
      )}
      {copied ? "Copied" : label}
    </Button>
  );
}

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1">
      <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-onSurface-default-tertiary">
        {label}
      </p>
      <div className="text-sm text-onSurface-default-primary">{children}</div>
    </div>
  );
}

export function MemoryDetailDialog({
  memory,
  onOpenChange,
  onDelete,
  onNavigate,
  position,
}: MemoryDetailDialogProps) {
  const [showRaw, setShowRaw] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);

  // Always land on the rendered view when a different memory is opened.
  useEffect(() => {
    if (memory) setShowRaw(false);
  }, [memory?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const created = formatTimestamp(memory?.created_at);
  const updated = formatTimestamp(memory?.updated_at);
  const metadata = memory?.metadata;
  const hasMetadata = !!metadata && Object.keys(metadata).length > 0;
  const canGoPrev = !!position && position.index > 0;
  const canGoNext = !!position && position.index < position.total - 1;

  return (
    <Dialog open={!!memory} onOpenChange={onOpenChange}>
      <DialogContent
        className="flex max-h-[85vh] w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-3xl"
        onOpenAutoFocus={(event) => {
          // Keep focus off the view toggle; the scroll body owns arrow keys.
          event.preventDefault();
          bodyRef.current?.focus();
        }}
        onKeyDown={(event) => {
          const target = event.target as HTMLElement;
          if (target.closest("input, textarea, [contenteditable='true']")) {
            return;
          }
          if (event.key === "ArrowLeft" && canGoPrev) {
            event.preventDefault();
            onNavigate(-1);
          }
          if (event.key === "ArrowRight" && canGoNext) {
            event.preventDefault();
            onNavigate(1);
          }
        }}
      >
        <DialogHeader className="shrink-0 space-y-2 border-b border-memBorder-primary px-6 py-4 pr-14">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle className="font-fustat text-lg">
              Memory detail
            </DialogTitle>
            {memory?.categories && memory.categories.length > 0 && (
              <CategoriesDisplay categories={memory.categories} />
            )}
          </div>
          <DialogDescription className="text-xs text-onSurface-default-tertiary">
            {created
              ? `Captured ${created.relative} · ${created.absolute}`
              : "Full memory content and metadata"}
          </DialogDescription>
        </DialogHeader>

        {memory && (
          <>
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-memBorder-primary bg-surface-default-fg-secondary px-6 py-2">
              <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-onSurface-default-tertiary">
                Content
              </p>
              <div className="flex items-center gap-1 rounded-md border border-memBorder-primary bg-surface-default-primary p-0.5">
                <button
                  type="button"
                  onClick={() => setShowRaw(false)}
                  className={cn(
                    "flex items-center gap-1.5 rounded px-2 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                    showRaw
                      ? "text-onSurface-default-tertiary hover:text-onSurface-default-primary"
                      : "bg-surface-default-tertiary text-onSurface-default-primary",
                  )}
                >
                  <Eye className="size-3.5" />
                  Rendered
                </button>
                <button
                  type="button"
                  onClick={() => setShowRaw(true)}
                  className={cn(
                    "flex items-center gap-1.5 rounded px-2 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                    showRaw
                      ? "bg-surface-default-tertiary text-onSurface-default-primary"
                      : "text-onSurface-default-tertiary hover:text-onSurface-default-primary",
                  )}
                >
                  <Code2 className="size-3.5" />
                  Markdown
                </button>
              </div>
            </div>

            <div
              ref={bodyRef}
              tabIndex={-1}
              className="min-h-0 flex-1 overflow-y-auto px-6 py-5 outline-none"
            >
              {showRaw ? (
                <pre className="whitespace-pre-wrap break-words rounded-lg border border-memBorder-primary bg-surface-default-secondary p-4 font-mono text-[13px] leading-6 text-onSurface-default-primary">
                  {memory.memory}
                </pre>
              ) : (
                <MarkdownContent content={memory.memory} />
              )}

              <MemoryLifecyclePanel memoryId={memory.id} />

              <div className="mt-6 grid grid-cols-2 gap-4 border-t border-memBorder-primary pt-5 sm:grid-cols-3">
                <Field label="Memory ID">
                  <span className="break-all font-mono text-xs">
                    {memory.id}
                  </span>
                </Field>
                <Field label="User">{memory.user_id || "--"}</Field>
                <Field label="Agent">{memory.agent_id || "--"}</Field>
                {memory.run_id && <Field label="Run">{memory.run_id}</Field>}
                <Field label="Created">
                  {created ? (
                    <span title={created.absolute}>{created.absolute}</span>
                  ) : (
                    "--"
                  )}
                </Field>
                <Field label="Updated">
                  {updated ? (
                    <span title={updated.absolute}>{updated.relative}</span>
                  ) : (
                    "--"
                  )}
                </Field>
              </div>

              {hasMetadata && (
                <div className="mt-5 space-y-2">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-onSurface-default-tertiary">
                    Metadata
                  </p>
                  <pre className="max-h-56 overflow-auto rounded-lg border border-memBorder-primary bg-surface-default-secondary p-3 font-mono text-xs leading-5 text-onSurface-default-secondary">
                    {JSON.stringify(metadata, null, 2)}
                  </pre>
                </div>
              )}
            </div>

            <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-memBorder-primary bg-surface-default-fg-secondary px-6 py-3">
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="icon"
                  className="size-8"
                  disabled={!canGoPrev}
                  onClick={() => onNavigate(-1)}
                  aria-label="Previous memory"
                >
                  <ChevronLeft className="size-4" />
                </Button>
                <Button
                  variant="outline"
                  size="icon"
                  className="size-8"
                  disabled={!canGoNext}
                  onClick={() => onNavigate(1)}
                  aria-label="Next memory"
                >
                  <ChevronRight className="size-4" />
                </Button>
                {position && (
                  <span className="text-xs text-onSurface-default-tertiary">
                    {position.index + 1} of {position.total} on this page
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <CopyButton value={memory.memory} label="Copy markdown" />
                <Button
                  variant="outline"
                  size="sm"
                  className="gap-1.5 text-onSurface-danger-primary"
                  onClick={() => onDelete(memory)}
                >
                  <Trash2 className="size-3.5" />
                  Delete
                </Button>
              </div>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
