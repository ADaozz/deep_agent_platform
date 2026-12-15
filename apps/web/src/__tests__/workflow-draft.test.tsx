import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useWorkflowAutosave } from "@/features/workflows/useWorkflowAutosave";

const draft = { name: "A", nodes: [], edges: [] };

it("serializes saves and keeps edits made during a request", async () => {
  let finish!: () => void;
  const save = vi
    .fn(async () => {})
    .mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
  const { rerender } = renderHook((value) => useWorkflowAutosave(value, save), { initialProps: draft });
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  rerender({ ...draft, name: "B" });
  expect(save).toHaveBeenCalledTimes(1);
  await act(async () => finish());
  await waitFor(() => expect(save).toHaveBeenLastCalledWith({ ...draft, name: "B" }));
});

it("retains the failed draft for explicit retry", async () => {
  const save = vi.fn(async () => {}).mockRejectedValueOnce(new Error("offline"));
  const { result } = renderHook(() => useWorkflowAutosave(draft, save));
  await act(async () => {
    await result.current.flush();
  });
  expect(result.current.error).toBe("offline");
  await act(async () => {
    await result.current.flush();
  });
  expect(result.current.error).toBeNull();
  expect(save).toHaveBeenCalledTimes(2);
});

it("saves a newer edit even if the superseded request fails", async () => {
  let reject!: (error: Error) => void;
  const save = vi.fn(async () => {}).mockImplementationOnce(
    () => new Promise<void>((_, fail) => { reject = fail; }),
  );
  const { result, rerender } = renderHook(value => useWorkflowAutosave(value, save), { initialProps: draft });
  let pending!: Promise<boolean>;
  await act(async () => { pending = result.current.flush(); });
  rerender({ ...draft, name: "B" });
  await act(async () => {
    reject(new Error("obsolete draft"));
    await pending;
  });
  expect(save.mock.calls).toHaveLength(2);
  expect(save).toHaveBeenLastCalledWith({ ...draft, name: "B" });
  expect(result.current.error).toBeNull();
});
