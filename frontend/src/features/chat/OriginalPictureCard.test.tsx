import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { OperatorChatCards } from "./OperatorChatCards";

it("shows the private turn PNG and saves exactly that original, never an arbitrary model URL", () => {
  const id = "5a76543d-a086-4cf4-b536-55e50a5ddada";
  const path = `/api/v1/agent/chat/turns/${id}/picture`;
  render(<OperatorChatCards turn={{
    request_id: id, character_name: "Aqua", card: { type: "original_picture",
      data: { width: 640, height: 512, source_kind: "drawing", url: "https://example.org/untrusted.png" } },
  }} sharedAutomation={null} controlsPending={false} onControlsPendingChange={vi.fn()}
  onReflectAutomation={vi.fn()} onOpenTask={vi.fn()} onOpenArtifact={vi.fn()} onChatChanged={vi.fn()} />);
  expect(screen.getByRole("img", { name: /Aqua/ }).getAttribute("src")).toContain(path);
  const save = screen.getByRole("link", { name: "保存原图" });
  expect(save.getAttribute("href")).toBe(screen.getByRole("img").getAttribute("src"));
  expect(save).toHaveAttribute("download", "原创画.png");
});
