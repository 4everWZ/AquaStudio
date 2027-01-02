import { lazy, Suspense } from "react";
import type { MarkdownTextProps } from "@/shared/ui/MarkdownText";

function PlainText({ text, className }: MarkdownTextProps) {
  return <p className={className} style={{ whiteSpace: "pre-wrap" }}>{text}</p>;
}

// A slow or unavailable formatter must not block the timeline or interpret raw HTML.
const Formatter = lazy(() => import("@/shared/ui/MarkdownText")
  .then(m => ({ default: m.MarkdownText }))
  .catch(() => ({ default: PlainText })));

export function ChatMarkdown(props: MarkdownTextProps) {
  return (
    <Suspense fallback={<PlainText {...props} />}>
      <Formatter {...props} />
    </Suspense>
  );
}
