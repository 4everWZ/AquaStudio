import { act, render, screen } from "@testing-library/react";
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

it("defers previous draft images until near the viewport and links to the original", () => {
  let reveal!: () => void;
  const disconnect = vi.fn();
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
      reveal = () => callback([{ isIntersecting: true }]);
    }
    observe() {}
    disconnect = disconnect;
  });
  try {
    render(<OperatorChatCards turn={{
      request_id: "draft", card: { type: "dynamic_draft",
        data: { id: "7", status: "sent", meme_id: "meme_1" } },
    }} sharedAutomation={null} controlsPending={false} onControlsPendingChange={vi.fn()}
    onReflectAutomation={vi.fn()} onOpenTask={vi.fn()} onOpenArtifact={vi.fn()} onChatChanged={vi.fn()} />);
    const link = screen.getByRole("link", { name: "查看动态配图原图" });
    expect(link).toHaveAttribute("href", "/api/v1/persona/memes/meme_1/preview");
    expect(link.querySelector("img")).toBeNull();
    act(reveal);
    expect(link.querySelector("img")).toHaveAttribute("src", "/api/v1/persona/memes/meme_1/preview?thumbnail=true");
    expect(disconnect).toHaveBeenCalledOnce();
  } finally {
    vi.unstubAllGlobals();
  }
});
