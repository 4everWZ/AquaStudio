import { useRef } from "react";
import { apiPost } from "@/shared/api/client";
import { errorMessage } from "@/shared/lib/errors";
import type { components } from "@/shared/api/schema";

type OriginalImage = components["schemas"]["DynamicOriginalImage"];

function readOriginal(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("图片读取失败，请重新选择。"));
    reader.onload = () => {
      const raw = typeof reader.result === "string" ? reader.result.split(",", 2)[1] : null;
      if (raw) resolve(raw);
      else reject(new Error("图片读取失败，请重新选择。"));
    };
    reader.readAsDataURL(file);
  });
}

export function OriginalDraftImageButton<T>({
  postId, reviewKey, busy, setBusy, onSaved, onError,
}: {
  postId: number; reviewKey?: string; busy: boolean; setBusy: (busy: boolean) => void;
  onSaved: (post: T) => void | Promise<void>; onError: (message: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  async function attach(file: File) {
    if (!reviewKey || busy) return;
    setBusy(true);
    try {
      const body: OriginalImage = { review_key: reviewKey, content_base64: await readOriginal(file) };
      const saved = await apiPost<"/api/v1/operations/dynamics/posts/{post_id}/original-image", T, OriginalImage>(
        "/api/v1/operations/dynamics/posts/{post_id}/original-image",
        { pathParams: { post_id: postId }, body },
      );
      await onSaved(saved);
    } catch (error) {
      onError(errorMessage(error, "原图添加失败。"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <input ref={input} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden
        data-dynamic-original-file=""
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) void attach(file);
        }}
      />
      <button type="button" data-dynamic-original-image="" disabled={busy || !reviewKey}
        onClick={() => input.current?.click()}>
        上传本次原图
      </button>
    </>
  );
}
