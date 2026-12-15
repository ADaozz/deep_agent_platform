import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ImageAttachment } from "@/components/chat/MediaAttachment";
import type { AuthSession, MessageAttachment } from "@/lib/api";

const session: AuthSession = { token: "test", tenantId: "t1", principalId: "p", workspaceId: "w", email: "member@example.com", displayName: "Member" };
const photo: MessageAttachment = { file_id: "a", filename: "a.jpg", content_type: "image/jpeg", size_bytes: 2 };
const renderPhoto = (id: string) => <ImageAttachment session={session} attachment={{ ...photo, file_id: id }} />;

afterEach(() => vi.restoreAllMocks());

it("withdraws an old preview immediately and cancels a pending download on unmount", async () => {
  let signal: AbortSignal | null | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    signal = init?.signal;
    if (String(input).includes("/a/")) return new Response(new Blob(["ok"]));
    return new Promise(() => {});
  });
  const create = vi.fn(() => "blob:preview");
  const release = vi.fn();
  Object.defineProperties(URL, {
    createObjectURL: { value: create, configurable: true },
    revokeObjectURL: { value: release, configurable: true },
  });
  try {
    const { rerender, unmount } = render(renderPhoto("a"));
    fireEvent.click(await screen.findByTestId("image-attachment-a"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    rerender(renderPhoto("b"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
    expect(release).toHaveBeenCalledExactlyOnceWith("blob:preview");
    unmount();
    expect(signal?.aborted).toBe(true);
  } finally {
    Reflect.deleteProperty(URL, "createObjectURL");
    Reflect.deleteProperty(URL, "revokeObjectURL");
  }
});

it("recovers from a failed attachment when the file changes", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("", { status: 403 }))
    .mockImplementation(() => new Promise(() => {}));
  const { rerender } = render(renderPhoto("blocked"));
  await screen.findByText(photo.filename);
  rerender(renderPhoto("other"));
  expect(screen.getByTestId("image-loading-other")).toBeInTheDocument();
});
