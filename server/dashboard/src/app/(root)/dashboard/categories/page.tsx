"use client";

import { useMemo, useState } from "react";
import {
  Bot,
  Check,
  Layers3,
  Pencil,
  Plus,
  Sparkles,
  Tags,
  Trash2,
} from "lucide-react";
import { api } from "@/utils/api";
import { CATEGORY_ENDPOINTS } from "@/utils/api-endpoints";
import { Category, CategoryListResponse } from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { getErrorMessage } from "@/lib/error-message";
import { toast } from "@/components/ui/use-toast";
import { PageHeading } from "@/components/shared/page-heading";
import { MetricCard } from "@/components/shared/metric-card";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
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
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { EmptyState } from "@/components/self-hosted/empty-state";

const DEFAULT_COLOR = "#7C3AED";

type CategoryDraft = {
  name: string;
  description: string;
  color: string;
  auto_assign: boolean;
};

const emptyDraft: CategoryDraft = {
  name: "",
  description: "",
  color: DEFAULT_COLOR,
  auto_assign: true,
};

export default function CategoriesPage() {
  const [editorOpen, setEditorOpen] = useState(false);
  const [assignOpen, setAssignOpen] = useState(false);
  const [editing, setEditing] = useState<Category | null>(null);
  const [deleting, setDeleting] = useState<Category | null>(null);
  const [draft, setDraft] = useState<CategoryDraft>(emptyDraft);
  const [memoryIds, setMemoryIds] = useState("");
  const [selectedSlugs, setSelectedSlugs] = useState<string[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [isClassifying, setIsClassifying] = useState(false);

  const { data, isLoading, refetch } = useApiQuery<CategoryListResponse>(
    async () => {
      const response = await api.get<CategoryListResponse>(
        CATEGORY_ENDPOINTS.BASE,
      );
      return response.data;
    },
    {
      errorToast: "Failed to load categories",
      initialData: {
        items: [],
        total: 0,
        assigned_memories: 0,
        uncategorized_memories: 0,
        scanned_memories: 0,
      },
    },
  );

  const categories = data?.items ?? [];
  const coverage = useMemo(() => {
    if (!data?.scanned_memories) return 0;
    return Math.round((data.assigned_memories / data.scanned_memories) * 100);
  }, [data]);

  const openCreate = () => {
    setEditing(null);
    setDraft(emptyDraft);
    setEditorOpen(true);
  };

  const openEdit = (category: Category) => {
    setEditing(category);
    setDraft({
      name: category.name,
      description: category.description,
      color: category.color,
      auto_assign: category.auto_assign,
    });
    setEditorOpen(true);
  };

  const saveCategory = async () => {
    setIsSaving(true);
    try {
      if (editing) {
        await api.put(CATEGORY_ENDPOINTS.BY_ID(editing.id), draft);
      } else {
        await api.post(CATEGORY_ENDPOINTS.BASE, draft);
      }
      toast({
        title: editing ? "Category updated" : "Category created",
        variant: "success",
      });
      setEditorOpen(false);
      await refetch();
    } catch (error) {
      toast({
        title: "Could not save category",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    } finally {
      setIsSaving(false);
    }
  };

  const deleteCategory = async () => {
    if (!deleting) return;
    try {
      await api.delete(CATEGORY_ENDPOINTS.BY_ID(deleting.id));
      toast({ title: "Category deleted", variant: "success" });
      setDeleting(null);
      await refetch();
    } catch (error) {
      toast({
        title: "Could not delete category",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    }
  };

  const classifyMemories = async () => {
    setIsClassifying(true);
    try {
      const response = await api.post(CATEGORY_ENDPOINTS.CLASSIFY, {});
      toast({
        title: "Auto-classification queued",
        description: `${response.data.queued} memories will be reviewed in the background.`,
        variant: "success",
      });
    } catch (error) {
      toast({
        title: "Could not start classification",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    } finally {
      setIsClassifying(false);
    }
  };

  const assignCategories = async () => {
    const ids = memoryIds
      .split(/[\s,]+/)
      .map((value) => value.trim())
      .filter(Boolean);
    if (!ids.length) return;
    try {
      const response = await api.post(CATEGORY_ENDPOINTS.ASSIGN, {
        memory_ids: ids,
        categories: selectedSlugs,
        mode: "replace",
      });
      toast({
        title: "Categories assigned",
        description: `${response.data.updated} memories updated.`,
        variant: "success",
      });
      setAssignOpen(false);
      setMemoryIds("");
      setSelectedSlugs([]);
      await refetch();
    } catch (error) {
      toast({
        title: "Could not assign categories",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    }
  };

  return (
    <div className="space-y-6">
      <PageHeading
        eyebrow="Memory organization"
        title="Custom categories"
        description="Build a vocabulary for your memory store, assign labels manually, or let your configured LLM classify new memories automatically."
        actions={
          <>
            <Button variant="outline" onClick={() => setAssignOpen(true)}>
              <Tags className="mr-2 size-4" /> Assign memories
            </Button>
            <Button onClick={openCreate}>
              <Plus className="mr-2 size-4" /> New category
            </Button>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <MetricCard
          label="Categories"
          value={data?.total ?? 0}
          hint="Your active taxonomy"
          icon={Layers3}
        />
        <MetricCard
          label="Categorized memories"
          value={data?.assigned_memories ?? 0}
          hint={`${coverage}% coverage`}
          icon={Check}
          tone="green"
        />
        <MetricCard
          label="Needs classification"
          value={data?.uncategorized_memories ?? 0}
          hint="Across the local memory store"
          icon={Bot}
          tone="amber"
        />
      </div>

      <Card className="overflow-hidden border-violet-200 bg-gradient-to-br from-violet-50/80 via-white to-sky-50/60 dark:border-violet-900/50 dark:from-violet-950/30 dark:via-transparent dark:to-sky-950/20">
        <CardContent className="flex flex-col gap-4 p-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-3">
            <div className="rounded-xl bg-violet-600 p-2.5 text-white shadow-sm">
              <Sparkles className="size-4" />
            </div>
            <div>
              <p className="font-medium">Classify existing memories</p>
              <p className="mt-1 max-w-xl text-sm text-onSurface-default-secondary">
                Review up to 200 memories with the configured LLM. Only
                categories marked for auto-assignment are considered.
              </p>
            </div>
          </div>
          <Button
            variant="outline"
            onClick={classifyMemories}
            disabled={isClassifying || categories.length === 0}
            className="bg-surface-default-primary"
          >
            <Sparkles className="mr-2 size-4" />
            {isClassifying ? "Queueing…" : "Run classification"}
          </Button>
        </CardContent>
      </Card>

      {isLoading ? (
        <TableSkeleton rows={3} columns={3} />
      ) : categories.length === 0 ? (
        <EmptyState
          title="No categories yet"
          description="Create a category to start organizing and automatically labeling memories."
        >
          <Button size="sm" className="mt-3" onClick={openCreate}>
            <Plus className="mr-2 size-4" /> Create category
          </Button>
        </EmptyState>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-3">
          {categories.map((category) => (
            <Card
              key={category.id}
              className="group overflow-hidden transition-all hover:-translate-y-0.5 hover:shadow-md"
            >
              <div
                className="h-1"
                style={{ backgroundColor: category.color }}
              />
              <CardContent className="p-5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span
                        className="size-2.5 rounded-full"
                        style={{ backgroundColor: category.color }}
                      />
                      <h2 className="truncate font-semibold">
                        {category.name}
                      </h2>
                    </div>
                    <p className="mt-2 min-h-10 text-sm leading-5 text-onSurface-default-secondary">
                      {category.description || "No description provided."}
                    </p>
                  </div>
                  <div className="flex gap-1 opacity-60 transition-opacity group-hover:opacity-100">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-8"
                      onClick={() => openEdit(category)}
                    >
                      <Pencil className="size-3.5" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-8 text-onSurface-danger-primary"
                      onClick={() => setDeleting(category)}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="mt-5 flex items-center justify-between border-t border-memBorder-primary pt-4">
                  <div>
                    <p className="text-xl font-semibold">
                      {category.memory_count}
                    </p>
                    <p className="text-xs text-onSurface-default-tertiary">
                      memories
                    </p>
                  </div>
                  <Badge variant="outline">
                    {category.auto_assign ? "Auto assign" : "Manual only"}
                  </Badge>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={editorOpen} onOpenChange={setEditorOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {editing ? "Edit category" : "Create category"}
            </DialogTitle>
            <DialogDescription>
              Give the classifier a clear description of what belongs here.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-2">
            <div className="space-y-2">
              <Label htmlFor="category-name">Name</Label>
              <Input
                id="category-name"
                value={draft.name}
                onChange={(event) =>
                  setDraft((value) => ({ ...value, name: event.target.value }))
                }
                placeholder="Architecture decisions"
              />
            </div>
            <Textarea
              label="Description"
              value={draft.description}
              onChange={(event) =>
                setDraft((value) => ({
                  ...value,
                  description: event.target.value,
                }))
              }
              placeholder="Technical choices, trade-offs, and reasons behind them."
              className="h-24"
            />
            <div className="grid grid-cols-[1fr_auto] gap-4">
              <div className="space-y-2">
                <Label htmlFor="category-color">Color</Label>
                <div className="flex items-center gap-2">
                  <input
                    id="category-color"
                    type="color"
                    value={draft.color}
                    onChange={(event) =>
                      setDraft((value) => ({
                        ...value,
                        color: event.target.value,
                      }))
                    }
                    className="h-10 w-12 cursor-pointer rounded-lg border border-memBorder-primary bg-transparent p-1"
                  />
                  <Input value={draft.color.toUpperCase()} readOnly />
                </div>
              </div>
              <div className="flex items-end gap-2 pb-2">
                <Switch
                  checked={draft.auto_assign}
                  onCheckedChange={(checked) =>
                    setDraft((value) => ({ ...value, auto_assign: checked }))
                  }
                />
                <Label>Auto assign</Label>
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditorOpen(false)}>
              Cancel
            </Button>
            <Button
              onClick={saveCategory}
              disabled={!draft.name.trim() || isSaving}
            >
              {isSaving ? "Saving…" : "Save category"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={assignOpen} onOpenChange={setAssignOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Assign memories</DialogTitle>
            <DialogDescription>
              Replace the categories on one or more memory IDs.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-2">
            <Textarea
              label="Memory IDs"
              value={memoryIds}
              onChange={(event) => setMemoryIds(event.target.value)}
              placeholder="Paste UUIDs separated by spaces, commas, or new lines"
              className="h-28 font-mono text-xs"
            />
            <div className="space-y-2">
              <Label>Categories</Label>
              <div className="grid grid-cols-2 gap-2 rounded-xl border border-memBorder-primary p-3">
                {categories.map((category) => (
                  <label
                    key={category.id}
                    className="flex cursor-pointer items-center gap-2 rounded-lg p-2 text-sm hover:bg-surface-default-secondary"
                  >
                    <Checkbox
                      checked={selectedSlugs.includes(category.slug)}
                      onCheckedChange={(checked) =>
                        setSelectedSlugs((current) =>
                          checked
                            ? [...current, category.slug]
                            : current.filter((slug) => slug !== category.slug),
                        )
                      }
                    />
                    <span
                      className="size-2 rounded-full"
                      style={{ backgroundColor: category.color }}
                    />
                    {category.name}
                  </label>
                ))}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAssignOpen(false)}>
              Cancel
            </Button>
            <Button onClick={assignCategories} disabled={!memoryIds.trim()}>
              Assign categories
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <DeleteConfirmationModal
        isOpen={!!deleting}
        onClose={() => setDeleting(null)}
        onConfirm={deleteCategory}
        title="Delete category"
        description="This removes the category from every memory. The memories themselves are preserved."
        itemName={deleting?.name ?? ""}
        confirmButtonText="Delete"
      />
    </div>
  );
}
