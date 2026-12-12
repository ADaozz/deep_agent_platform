import { expect, it } from "vitest";
import { useWorkspaceStore } from "@/lib/store";

it("retains concurrent streams and pending actions without accepting stale callbacks", () => {
  const { beginRun, patchRun, setActiveConversation } = useWorkspaceStore.getState();
  setActiveConversation("conv", "a");
  beginRun("a", "one");
  setActiveConversation("conv", "b");
  beginRun("b", "two");
  patchRun("a", "one", () => ({ activeRunStatus: "WAITING_INPUT", streamingText: "first" }));
  expect(useWorkspaceStore.getState().runs.b.streamingText).toBe("");
  setActiveConversation("conv", "a");
  expect(useWorkspaceStore.getState().runs.a.activeRunStatus).toBe("WAITING_INPUT");
  beginRun("a", "three");
  patchRun("a", "one", () => ({ streamingText: "stale" }));
  expect(useWorkspaceStore.getState().runs.a.streamingText).toBe("");
});
