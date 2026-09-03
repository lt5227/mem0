"use client";

import { useMemo, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Copy,
  FlaskConical,
  Globe2,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  Webhook as WebhookIcon,
} from "lucide-react";
import { CopyToClipboard } from "react-copy-to-clipboard";
import { formatDistanceToNow } from "date-fns";
import { api } from "@/utils/api";
import { WEBHOOK_ENDPOINTS } from "@/utils/api-endpoints";
import {
  WebhookCreated,
  WebhookDelivery,
  WebhookListResponse,
  WebhookSubscription,
} from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { getErrorMessage } from "@/lib/error-message";
import { toast } from "@/components/ui/use-toast";
import { PageHeading } from "@/components/shared/page-heading";
import { MetricCard } from "@/components/shared/metric-card";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import DeleteConfirmationModal from "@/components/ui/delete-confirmation-modal";
import { DataTable } from "@/components/shared/data-table";
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { EmptyState } from "@/components/self-hosted/empty-state";

const EVENT_LABELS: Record<string, string> = {
  "memory.created": "Memory created",
  "memory.updated": "Memory updated",
  "memory.deleted": "Memory deleted",
  "memory.searched": "Memory searched",
};

type WebhookDraft = {
  name: string;
  url: string;
  events: string[];
  active: boolean;
};

const emptyDraft: WebhookDraft = {
  name: "",
  url: "",
  events: ["memory.created"],
  active: true,
};

export default function WebhooksPage() {
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<WebhookSubscription | null>(null);
  const [deleting, setDeleting] = useState<WebhookSubscription | null>(null);
  const [draft, setDraft] = useState<WebhookDraft>(emptyDraft);
  const [newSecret, setNewSecret] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [testingId, setTestingId] = useState("");

  const {
    data: webhookData,
    isLoading,
    refetch: refetchWebhooks,
  } = useApiQuery<WebhookListResponse>(
    async () => {
      const response = await api.get<WebhookListResponse>(
        WEBHOOK_ENDPOINTS.BASE,
      );
      return response.data;
    },
    {
      errorToast: "Failed to load webhooks",
      initialData: { items: [], supported_events: [] },
    },
  );

  const {
    data: deliveries = [],
    isLoading: deliveriesLoading,
    refetch: refetchDeliveries,
  } = useApiQuery<WebhookDelivery[]>(
    async () => {
      const response = await api.get<WebhookDelivery[]>(
        WEBHOOK_ENDPOINTS.DELIVERIES,
      );
      return response.data ?? [];
    },
    { errorToast: "Failed to load delivery history", initialData: [] },
  );

  const webhooks = webhookData?.items ?? [];
  const supportedEvents = webhookData?.supported_events ?? [];
  const deliveredCount = useMemo(
    () => deliveries.filter((item) => item.status === "delivered").length,
    [deliveries],
  );
  const successRate = deliveries.length
    ? Math.round((deliveredCount / deliveries.length) * 100)
    : 0;

  const openCreate = () => {
    setEditing(null);
    setDraft(emptyDraft);
    setNewSecret("");
    setEditorOpen(true);
  };

  const openEdit = (webhook: WebhookSubscription) => {
    setEditing(webhook);
    setDraft({
      name: webhook.name,
      url: webhook.url,
      events: webhook.events,
      active: webhook.active,
    });
    setNewSecret("");
    setEditorOpen(true);
  };

  const saveWebhook = async () => {
    setIsSaving(true);
    try {
      if (editing) {
        await api.put(WEBHOOK_ENDPOINTS.BY_ID(editing.id), draft);
        toast({ title: "Webhook updated", variant: "success" });
        setEditorOpen(false);
      } else {
        const response = await api.post<WebhookCreated>(
          WEBHOOK_ENDPOINTS.BASE,
          draft,
        );
        setNewSecret(response.data.signing_secret);
        toast({ title: "Webhook created", variant: "success" });
      }
      await refetchWebhooks();
    } catch (error) {
      toast({
        title: "Could not save webhook",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    } finally {
      setIsSaving(false);
    }
  };

  const updateActive = async (
    webhook: WebhookSubscription,
    active: boolean,
  ) => {
    try {
      await api.put(WEBHOOK_ENDPOINTS.BY_ID(webhook.id), { active });
      await refetchWebhooks();
    } catch (error) {
      toast({
        title: "Could not update webhook",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    }
  };

  const deleteWebhook = async () => {
    if (!deleting) return;
    try {
      await api.delete(WEBHOOK_ENDPOINTS.BY_ID(deleting.id));
      toast({ title: "Webhook deleted", variant: "success" });
      setDeleting(null);
      await Promise.all([refetchWebhooks(), refetchDeliveries()]);
    } catch (error) {
      toast({
        title: "Could not delete webhook",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    }
  };

  const testDelivery = async (webhook: WebhookSubscription) => {
    setTestingId(webhook.id);
    try {
      const response = await api.post(WEBHOOK_ENDPOINTS.TEST(webhook.id));
      const delivered = response.data.status === "delivered";
      toast({
        title: delivered ? "Test delivered" : "Test delivery failed",
        description: delivered
          ? `Endpoint returned HTTP ${response.data.response_status}.`
          : response.data.error,
        variant: delivered ? "success" : "destructive",
      });
      await refetchDeliveries();
    } catch (error) {
      toast({
        title: "Test delivery failed",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    } finally {
      setTestingId("");
    }
  };

  const deliveryColumns = [
    {
      key: "created_at" as keyof WebhookDelivery,
      label: "Time",
      width: 150,
      render: (value: string) =>
        formatDistanceToNow(new Date(value), { addSuffix: true }),
    },
    {
      key: "webhook_name" as keyof WebhookDelivery,
      label: "Endpoint",
      width: 170,
    },
    {
      key: "event_type" as keyof WebhookDelivery,
      label: "Event",
      width: 170,
      render: (value: string) => EVENT_LABELS[value] ?? value,
    },
    {
      key: "status" as keyof WebhookDelivery,
      label: "Status",
      width: 120,
      render: (value: WebhookDelivery["status"]) => (
        <Badge
          variant="outline"
          className={
            value === "delivered"
              ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900/40 dark:bg-emerald-950/40 dark:text-emerald-300"
              : value === "failed"
                ? "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-900/40 dark:bg-rose-950/40 dark:text-rose-300"
                : ""
          }
        >
          {value}
        </Badge>
      ),
    },
    {
      key: "response_status" as keyof WebhookDelivery,
      label: "HTTP",
      width: 80,
      render: (value: number | null) => value ?? "—",
    },
    {
      key: "attempts" as keyof WebhookDelivery,
      label: "Attempts",
      width: 90,
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeading
        eyebrow="Event automation"
        title="Webhooks"
        description="Send signed notifications when your local memory store changes. Failed deliveries retry automatically and remain visible here."
        actions={
          <Button onClick={openCreate}>
            <Plus className="mr-2 size-4" /> Add endpoint
          </Button>
        }
      />

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <MetricCard
          label="Endpoints"
          value={webhooks.length}
          hint={`${webhooks.filter((item) => item.active).length} active`}
          icon={Globe2}
        />
        <MetricCard
          label="Recent deliveries"
          value={deliveries.length}
          hint="Latest 30 attempts"
          icon={Activity}
          tone="blue"
        />
        <MetricCard
          label="Delivery success"
          value={deliveries.length ? `${successRate}%` : "—"}
          hint="Across recent deliveries"
          icon={CheckCircle2}
          tone="green"
        />
      </div>

      {isLoading ? (
        <TableSkeleton rows={3} columns={4} />
      ) : webhooks.length === 0 ? (
        <EmptyState
          title="No webhook endpoints"
          description="Create an endpoint to react to memory changes in real time."
        >
          <Button size="sm" className="mt-3" onClick={openCreate}>
            <Plus className="mr-2 size-4" /> Add endpoint
          </Button>
        </EmptyState>
      ) : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {webhooks.map((webhook) => (
            <Card
              key={webhook.id}
              className="overflow-hidden transition-shadow hover:shadow-md"
            >
              <CardContent className="p-5">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex min-w-0 items-start gap-3">
                    <div className="rounded-xl bg-violet-50 p-2.5 text-violet-600 dark:bg-violet-950/50 dark:text-violet-300">
                      <WebhookIcon className="size-4" />
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <h2 className="truncate font-semibold">
                          {webhook.name}
                        </h2>
                        <span
                          className={`size-2 rounded-full ${
                            webhook.active ? "bg-emerald-500" : "bg-slate-300"
                          }`}
                        />
                      </div>
                      <p className="mt-1 truncate font-mono text-xs text-onSurface-default-secondary">
                        {webhook.url}
                      </p>
                    </div>
                  </div>
                  <Switch
                    checked={webhook.active}
                    onCheckedChange={(active) =>
                      void updateActive(webhook, active)
                    }
                  />
                </div>

                <div className="mt-4 flex flex-wrap gap-2">
                  {webhook.events.map((event) => (
                    <Badge key={event} variant="outline">
                      {EVENT_LABELS[event] ?? event}
                    </Badge>
                  ))}
                </div>

                <div className="mt-5 flex items-center justify-between border-t border-memBorder-primary pt-4">
                  <code className="text-xs text-onSurface-default-tertiary">
                    {webhook.secret_hint}
                  </code>
                  <div className="flex gap-1">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => void testDelivery(webhook)}
                      disabled={testingId === webhook.id}
                    >
                      <FlaskConical className="mr-2 size-3.5" />
                      {testingId === webhook.id ? "Testing…" : "Test"}
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-8"
                      onClick={() => openEdit(webhook)}
                    >
                      <Pencil className="size-3.5" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-8 text-onSurface-danger-primary"
                      onClick={() => setDeleting(webhook)}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="font-semibold">Recent deliveries</h2>
            <p className="text-sm text-onSurface-default-secondary">
              Response status and retry history for outgoing events.
            </p>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void refetchDeliveries()}
          >
            <RefreshCw className="mr-2 size-3.5" /> Refresh
          </Button>
        </div>
        {deliveriesLoading ? (
          <TableSkeleton rows={5} columns={6} />
        ) : deliveries.length === 0 ? (
          <Card>
            <CardContent className="flex items-center gap-3 p-5 text-sm text-onSurface-default-secondary">
              <Activity className="size-4" />
              Deliveries will appear after an event is sent or a test is run.
            </CardContent>
          </Card>
        ) : (
          <Card className="overflow-hidden">
            <DataTable
              data={deliveries}
              columns={deliveryColumns}
              getRowKey={(row) => row.id}
            />
          </Card>
        )}
      </div>

      <Dialog open={editorOpen} onOpenChange={setEditorOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {editing ? "Edit webhook" : "Add webhook endpoint"}
            </DialogTitle>
            <DialogDescription>
              Requests are signed with HMAC-SHA256. Save the secret when the
              endpoint is created.
            </DialogDescription>
          </DialogHeader>

          {newSecret ? (
            <div className="space-y-4 py-2">
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 dark:border-emerald-900/40 dark:bg-emerald-950/30">
                <div className="flex items-center gap-2 text-sm font-medium text-emerald-700 dark:text-emerald-300">
                  <CheckCircle2 className="size-4" /> Endpoint ready
                </div>
                <p className="mt-1 text-xs text-emerald-700/80 dark:text-emerald-300/80">
                  This signing secret is shown only once.
                </p>
              </div>
              <div className="space-y-2">
                <Label>Signing secret</Label>
                <div className="flex gap-2">
                  <Input
                    value={newSecret}
                    readOnly
                    className="font-mono text-xs"
                  />
                  <CopyToClipboard
                    text={newSecret}
                    onCopy={() =>
                      toast({ title: "Secret copied", variant: "success" })
                    }
                  >
                    <Button variant="outline" size="icon">
                      <Copy className="size-4" />
                    </Button>
                  </CopyToClipboard>
                </div>
              </div>
              <Button className="w-full" onClick={() => setEditorOpen(false)}>
                Done
              </Button>
            </div>
          ) : (
            <>
              <div className="space-y-4 py-2">
                <div className="space-y-2">
                  <Label htmlFor="webhook-name">Name</Label>
                  <Input
                    id="webhook-name"
                    value={draft.name}
                    onChange={(event) =>
                      setDraft((value) => ({
                        ...value,
                        name: event.target.value,
                      }))
                    }
                    placeholder="Audit stream"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="webhook-url">Endpoint URL</Label>
                  <Input
                    id="webhook-url"
                    value={draft.url}
                    onChange={(event) =>
                      setDraft((value) => ({
                        ...value,
                        url: event.target.value,
                      }))
                    }
                    placeholder="https://example.com/webhooks/mem0"
                  />
                </div>
                <div className="space-y-2">
                  <Label>Events</Label>
                  <div className="grid grid-cols-1 gap-2 rounded-xl border border-memBorder-primary p-3 sm:grid-cols-2">
                    {supportedEvents.map((event) => (
                      <label
                        key={event}
                        className="flex cursor-pointer items-center gap-2 rounded-lg p-2 text-sm hover:bg-surface-default-secondary"
                      >
                        <Checkbox
                          checked={draft.events.includes(event)}
                          onCheckedChange={(checked) =>
                            setDraft((value) => ({
                              ...value,
                              events: checked
                                ? [...value.events, event]
                                : value.events.filter(
                                    (selected) => selected !== event,
                                  ),
                            }))
                          }
                        />
                        {EVENT_LABELS[event] ?? event}
                      </label>
                    ))}
                  </div>
                </div>
                <div className="flex items-center justify-between rounded-xl border border-memBorder-primary p-3">
                  <div>
                    <p className="text-sm font-medium">Endpoint active</p>
                    <p className="text-xs text-onSurface-default-tertiary">
                      Pause deliveries without deleting the configuration.
                    </p>
                  </div>
                  <Switch
                    checked={draft.active}
                    onCheckedChange={(active) =>
                      setDraft((value) => ({ ...value, active }))
                    }
                  />
                </div>
              </div>
              <DialogFooter>
                <Button variant="outline" onClick={() => setEditorOpen(false)}>
                  Cancel
                </Button>
                <Button
                  onClick={saveWebhook}
                  disabled={
                    isSaving ||
                    !draft.name.trim() ||
                    !draft.url.trim() ||
                    draft.events.length === 0
                  }
                >
                  {isSaving ? "Saving…" : "Save webhook"}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      <DeleteConfirmationModal
        isOpen={!!deleting}
        onClose={() => setDeleting(null)}
        onConfirm={deleteWebhook}
        title="Delete webhook"
        description="The endpoint and its delivery history will be permanently removed."
        itemName={deleting?.name ?? ""}
        confirmButtonText="Delete"
      />
    </div>
  );
}
