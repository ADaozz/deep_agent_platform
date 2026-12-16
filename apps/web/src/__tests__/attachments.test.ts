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

const session = {
  token: "token", email: "user@example.invalid", displayName: "User",
  tenantId: "t", principalId: "user", workspaceId: "workspace",
};

it.each(["tenantId", "principalId", "workspaceId"] as const)(
  "detaches active and pending work on %s change, not on session refresh",
  (key) => {
    store().setSession(session);
    store().setActiveConversation("previous", "branch");
    store().setSelectedModelId("private");
    store().beginRun("branch", "run");
    const upload = startUpload("pending");
    const epoch = store().workspaceEpoch;

    store().setSession({ ...session, token: "refreshed", displayName: "New name" });
    expect(store().workspaceEpoch).toBe(epoch);
    expect(store().activeBranchId).toBe("branch");
    expect(store().runs.branch.activeRunId).toBe("run");
    expect(upload.aborted).toBe(false);

    store().setSession({ ...session, [key]: "changed" });
    expect(upload.aborted).toBe(true);
    expect(store().workspaceEpoch).toBe(epoch + 1);
    expect(store()).toMatchObject({
      attachments: [], runs: {}, activeConversationId: null, activeBranchId: null, selectedModelId: "default",
    });
    store().setSession(session); // A → B → A must not make the first in-flight request current again.
    expect(store().workspaceEpoch).toBe(epoch + 2);
    store().patchRun("branch", "run", () => ({ streamingText: "stale" }));
    expect(store().runs).toEqual({});
  },
);
