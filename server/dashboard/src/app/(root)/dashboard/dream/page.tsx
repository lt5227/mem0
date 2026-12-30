"use client";

import { useEffect, useState } from "react";
import { Clock, Inbox, Layers3, Replace } from "lucide-react";
import { api } from "@/utils/api";
import { DREAM_ENDPOINTS } from "@/utils/api-endpoints";
import { DreamConfig, DreamMode, DreamStats } from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { getErrorMessage } from "@/lib/error-message";
import { toast } from "@/components/ui/use-toast";
import { PageHeading } from "@/components/shared/page-heading";
import { MetricCard } from "@/components/shared/metric-card";
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DecisionList } from "./decision-list";
import { PatternsPanel } from "./patterns-panel";
import { ConfigChanges, SettingsPanel } from "./settings-panel";

const MODES: Record<DreamMode, string> = {
  off: "Off",
  review: "Ask before changing",
  auto: "Automatic",
};

const RUN_LABELS = {
  sweep: "Judging new memories",
  backfill: "Judging stored memories",
  synthesis: "Looking for patterns",
};

export default function DreamPage() {
  const [backfillOpen, setBackfillOpen] = useState(false);
  const [limit, setLimit] = useState("200");
  const [revision, setRevision] = useState(0);

  const { data: config, refetch: refetchConfig } = useApiQuery<DreamConfig>(
    async () => (await api.get(DREAM_ENDPOINTS.CONFIG)).data,
    { errorToast: "Failed to load the Dream settings" },
  );
  const { data: stats, refetch: refetchStats } = useApiQuery<DreamStats>(
    async () => (await api.get(DREAM_ENDPOINTS.STATS)).data,
    { errorToast: "Failed to load the Dream statistics" },
  );

  const running = stats?.running ?? null;
  const runningId = running?.id;

  useEffect(() => {
    if (!runningId) return;
    const timer = setInterval(() => void refetchStats(), 4000);
    return () => {
      clearInterval(timer);
      // The run ended, so the lists below may have new entries.
      setRevision((value) => value + 1);
    };
  }, [runningId, refetchStats]);

  const attempt = async (failure: string, request: () => Promise<unknown>) => {
    try {
      await request();
      return true;
    } catch (error) {
      toast({
        title: failure,
        description: getErrorMessage(error),
        variant: "destructive",
      });
      return false;
    }
  };

  const saveConfig = async (changes: ConfigChanges) => {
    const saved = await attempt("Could not save the settings", () =>
      api.patch(DREAM_ENDPOINTS.CONFIG, changes),
    );
    if (saved) toast({ title: "Settings saved", variant: "success" });
    await refetchConfig();
  };

  const startBackfill = async () => {
    const started = await attempt("Could not start the run", () =>
      api.post(DREAM_ENDPOINTS.RUNS, {
        kind: "backfill",
        limit: Number(limit) || undefined,
      }),
    );
    if (started) setBackfillOpen(false);
    await refetchStats();
  };

  const cancelRun = async () => {
    if (!running) return;
    await attempt("Could not stop the run", () =>
      api.post(DREAM_ENDPOINTS.CANCEL_RUN(running.id)),
    );
    await refetchStats();
  };

  const done = running?.stats.done ?? 0;
  const total = running?.stats.total ?? 0;
  const replaced = (stats?.superseded ?? 0) + (stats?.merged ?? 0);

  return (
    <div className="space-y-6">
      <PageHeading
        eyebrow="Memory lifecycle"
        title="Dream"
        description="Compares each new memory with older ones and retires what is outdated. Nothing is deleted, and every change can be undone."
        actions={
          <>
            <Select
              value={config?.mode}
              onValueChange={(mode) => saveConfig({ mode: mode as DreamMode })}
            >
              <SelectTrigger className="w-48" aria-label="Mode">
                <SelectValue placeholder="Mode" />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(MODES).map(([value, label]) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              disabled={
                !!running || !stats?.unchecked || config?.mode === "off"
              }
              onClick={() => setBackfillOpen(true)}
            >
              Judge stored memories
            </Button>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label="Current memories"
          value={stats?.active ?? "–"}
          hint={`${stats?.corrected ?? 0} carry a correction`}
          icon={Layers3}
          tone="green"
        />
        <MetricCard
          label="Replaced or merged"
          value={stats ? replaced : "–"}
          hint={`${stats?.expired ?? 0} more have expired`}
          icon={Replace}
          tone="blue"
        />
        <MetricCard
          label="Waiting for review"
          value={stats?.pending ?? "–"}
          hint={
            config?.mode === "auto"
              ? "Too uncertain to apply automatically"
              : "Nothing changes until you apply it"
          }
          icon={Inbox}
          tone="amber"
        />
        <MetricCard
          label="Not judged yet"
          value={stats?.unchecked ?? "–"}
          hint={
            stats?.failed_checks
              ? `${stats.failed_checks} failed and will be retried`
              : "Mostly memories stored before Dream"
          }
          icon={Clock}
        />
      </div>

      {running && (
        <Card>
          <CardContent className="flex items-center gap-5 p-5">
            <div className="min-w-0 flex-1 space-y-2">
              <p className="text-sm font-medium">
                {RUN_LABELS[running.kind]}: {done} of {total}
              </p>
              <Progress
                value={total ? (done / total) * 100 : 0}
                indicatorColor="bg-memPurple-600"
              />
            </div>
            <Button
              variant="outline"
              size="sm"
              disabled={running.status === "cancelling"}
              onClick={cancelRun}
            >
              {running.status === "cancelling" ? "Stopping…" : "Stop"}
            </Button>
          </CardContent>
        </Card>
      )}

      <Tabs defaultValue="review">
        <TabsList className="h-auto flex-wrap justify-start">
          <TabsTrigger value="review">Review</TabsTrigger>
          <TabsTrigger value="activity">Activity</TabsTrigger>
          <TabsTrigger value="patterns">Patterns</TabsTrigger>
          <TabsTrigger value="settings">Settings</TabsTrigger>
        </TabsList>
        <TabsContent value="review" className="mt-4">
          <DecisionList key={revision} queue onChange={refetchStats} />
        </TabsContent>
        <TabsContent value="activity" className="mt-4">
          <DecisionList key={revision} queue={false} onChange={refetchStats} />
        </TabsContent>
        <TabsContent value="patterns" className="mt-4">
          <PatternsPanel enabled={!!config?.synthesis.enabled} />
        </TabsContent>
        <TabsContent value="settings" className="mt-4">
          {config ? (
            <SettingsPanel config={config} onSave={saveConfig} />
          ) : (
            <TableSkeleton rows={5} columns={2} />
          )}
        </TabsContent>
      </Tabs>

      <Dialog open={backfillOpen} onOpenChange={setBackfillOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Judge stored memories</DialogTitle>
            <DialogDescription>
              {stats?.unchecked} memories were never judged. Each one takes one
              to a few calls to your configured model, oldest first.
              {config?.mode === "auto"
                ? " Confident changes are applied at once and can be undone."
                : " Proposals wait for your review."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2 py-2">
            <Label htmlFor="backfill-limit">How many in this run</Label>
            <Input
              id="backfill-limit"
              type="number"
              min={1}
              value={limit}
              onChange={(event) => setLimit(event.target.value)}
            />
            <p className="text-xs text-onSurface-default-tertiary">
              Leave empty to judge all of them. You can stop at any time and
              continue later.
            </p>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setBackfillOpen(false)}>
              Cancel
            </Button>
            <Button onClick={startBackfill}>Start</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
