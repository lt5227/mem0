"use client";

import type { ComponentPropsWithoutRef } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { cn } from "@/lib/utils";

/**
 * Strips markdown syntax so a memory can be previewed as a single plain-text
 * line (table cells, tooltips). Intentionally lightweight: it removes the
 * markers that add visual noise, it is not a parser.
 */
export function markdownToPlainText(markdown: string): string {
  if (!markdown) return "";
  return markdown
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s{0,3}>\s?/gm, "")
    .replace(/^\s{0,3}[-*+]\s+/gm, "")
    .replace(/^\s{0,3}\d+\.\s+/gm, "")
    .replace(/^\s{0,3}([-*_]\s?){3,}$/gm, " ")
    .replace(/^\s{0,3}\|?[\s:|-]*-[\s:|-]*\|?\s*$/gm, " ")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/(\*|_)(.*?)\1/g, "$2")
    .replace(/~~(.*?)~~/g, "$1")
    .replace(/\|/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** True when the string carries markdown worth rendering as rich text. */
export function looksLikeMarkdown(value: string): boolean {
  if (!value) return false;
  return /(^|\n)\s{0,3}(#{1,6}\s|[-*+]\s|\d+\.\s|>\s|```)|\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|\|.+\|/.test(
    value,
  );
}

const components: Components = {
  h1: ({ className, ...props }: ComponentPropsWithoutRef<"h1">) => (
    <h1
      className={cn(
        "mt-6 mb-2 font-fustat text-xl font-semibold tracking-tight text-onSurface-default-primary first:mt-0",
        className,
      )}
      {...props}
    />
  ),
  h2: ({ className, ...props }: ComponentPropsWithoutRef<"h2">) => (
    <h2
      className={cn(
        "mt-5 mb-2 font-fustat text-lg font-semibold tracking-tight text-onSurface-default-primary first:mt-0",
        className,
      )}
      {...props}
    />
  ),
  h3: ({ className, ...props }: ComponentPropsWithoutRef<"h3">) => (
    <h3
      className={cn(
        "mt-4 mb-1.5 font-fustat text-base font-semibold text-onSurface-default-primary first:mt-0",
        className,
      )}
      {...props}
    />
  ),
  h4: ({ className, ...props }: ComponentPropsWithoutRef<"h4">) => (
    <h4
      className={cn(
        "mt-4 mb-1.5 font-fustat text-sm font-semibold uppercase tracking-[0.08em] text-onSurface-default-secondary first:mt-0",
        className,
      )}
      {...props}
    />
  ),
  p: ({ className, ...props }: ComponentPropsWithoutRef<"p">) => (
    <p
      className={cn(
        "text-sm leading-7 text-onSurface-default-primary [&:not(:first-child)]:mt-3",
        className,
      )}
      {...props}
    />
  ),
  ul: ({ className, ...props }: ComponentPropsWithoutRef<"ul">) => (
    <ul
      className={cn(
        "my-3 list-disc space-y-1.5 pl-5 marker:text-onSurface-default-tertiary",
        className,
      )}
      {...props}
    />
  ),
  ol: ({ className, ...props }: ComponentPropsWithoutRef<"ol">) => (
    <ol
      className={cn(
        "my-3 list-decimal space-y-1.5 pl-5 marker:text-onSurface-default-tertiary",
        className,
      )}
      {...props}
    />
  ),
  li: ({ className, ...props }: ComponentPropsWithoutRef<"li">) => (
    <li
      className={cn(
        "text-sm leading-7 text-onSurface-default-primary [&>ol]:my-1.5 [&>ul]:my-1.5",
        className,
      )}
      {...props}
    />
  ),
  a: ({ className, ...props }: ComponentPropsWithoutRef<"a">) => (
    <a
      className={cn(
        "font-medium text-memPurple-600 underline underline-offset-4 transition-colors hover:text-memPurple-700 dark:text-memPurple-300 dark:hover:text-memPurple-200",
        className,
      )}
      target="_blank"
      rel="noopener noreferrer"
      {...props}
    />
  ),
  strong: ({ className, ...props }: ComponentPropsWithoutRef<"strong">) => (
    <strong
      className={cn("font-semibold text-onSurface-default-primary", className)}
      {...props}
    />
  ),
  em: ({ className, ...props }: ComponentPropsWithoutRef<"em">) => (
    <em className={cn("italic", className)} {...props} />
  ),
  del: ({ className, ...props }: ComponentPropsWithoutRef<"del">) => (
    <del
      className={cn("text-onSurface-default-tertiary line-through", className)}
      {...props}
    />
  ),
  blockquote: ({
    className,
    ...props
  }: ComponentPropsWithoutRef<"blockquote">) => (
    <blockquote
      className={cn(
        "my-3 rounded-r-md border-l-2 border-memPurple-400 bg-surface-default-fg-secondary py-2 pl-4 pr-3 text-sm leading-7 text-onSurface-default-secondary",
        className,
      )}
      {...props}
    />
  ),
  hr: ({ className, ...props }: ComponentPropsWithoutRef<"hr">) => (
    <hr className={cn("my-5 border-memBorder-primary", className)} {...props} />
  ),
  // Fenced blocks are styled on <pre>; the nested <code> resets itself there.
  pre: ({ className, ...props }: ComponentPropsWithoutRef<"pre">) => (
    <pre
      className={cn(
        "my-3 overflow-x-auto rounded-lg border border-memBorder-primary bg-surface-default-secondary p-3 font-mono text-[13px] leading-6 text-onSurface-default-primary",
        "[&>code]:border-0 [&>code]:bg-transparent [&>code]:p-0 [&>code]:text-[13px]",
        className,
      )}
      {...props}
    />
  ),
  code: ({ className, ...props }: ComponentPropsWithoutRef<"code">) => (
    <code
      className={cn(
        "rounded border border-memBorder-primary bg-surface-default-fg-secondary px-1.5 py-0.5 font-mono text-[0.85em] text-onSurface-default-primary",
        className,
      )}
      {...props}
    />
  ),
  table: ({ className, ...props }: ComponentPropsWithoutRef<"table">) => (
    <div className="my-3 overflow-x-auto rounded-lg border border-memBorder-primary">
      <table
        className={cn("w-full border-collapse text-sm", className)}
        {...props}
      />
    </div>
  ),
  th: ({ className, ...props }: ComponentPropsWithoutRef<"th">) => (
    <th
      className={cn(
        "border-b border-memBorder-primary bg-surface-default-fg-secondary px-3 py-2 text-left font-semibold text-onSurface-default-secondary",
        className,
      )}
      {...props}
    />
  ),
  td: ({ className, ...props }: ComponentPropsWithoutRef<"td">) => (
    <td
      className={cn(
        "border-b border-memBorder-primary px-3 py-2 align-top text-onSurface-default-primary",
        className,
      )}
      {...props}
    />
  ),
  img: ({ className, alt, ...props }: ComponentPropsWithoutRef<"img">) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className={cn(
        "my-3 max-w-full rounded-lg border border-memBorder-primary",
        className,
      )}
      alt={alt ?? ""}
      {...props}
    />
  ),
  input: ({ className, ...props }: ComponentPropsWithoutRef<"input">) => (
    <input
      className={cn(
        "mr-2 size-3.5 align-middle accent-memPurple-500",
        className,
      )}
      disabled
      {...props}
    />
  ),
};

interface MarkdownContentProps {
  content: string;
  className?: string;
}

/**
 * Renders memory content as markdown. Raw HTML is escaped by react-markdown
 * (no rehype-raw), so stored content can never inject markup.
 */
export function MarkdownContent({ content, className }: MarkdownContentProps) {
  return (
    <div className={cn("break-words", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {content}
      </ReactMarkdown>
    </div>
  );
}
