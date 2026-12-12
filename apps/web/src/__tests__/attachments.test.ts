import { afterEach, expect, it, vi } from "vitest";
import { useWorkspaceStore } from "@/lib/store";

const store = useWorkspaceStore.getState;
afterEach(() => {
  store().clearAttachments();
  vi.restoreAllMocks();
});

function startUpload(localId: string) {
  const upload = new AbortController();
  store().addAttachment({ localId, upload, filename: "test.csv", sizeBytes: 8, contentType: "text/csv", status: "uploading" });
  return upload.signal;
}

it("cancels only the removed upload and ignores its late response", () => {
  const first = startUpload("a");
  const second = startUpload("b");
  store().removeAttachment("a");
  store().updateAttachment("a", { status: "ready" });
  expect(first.aborted).toBe(true);
  expect(second.aborted).toBe(false);
  expect(store().attachments.map(a => a.localId)).toEqual(["b"]);
});

it("drops draft attachments when opening a different conversation", () => {
  const signal = startUpload("a");
  store().setActiveConversation("other", "branch");
  expect(signal.aborted).toBe(true);
  expect(store().attachments).toHaveLength(0);
});
