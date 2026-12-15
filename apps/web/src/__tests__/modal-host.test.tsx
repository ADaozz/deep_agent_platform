import { act, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, it, vi } from "vitest";
import { ModalHostProvider, useModalHost, type ModalComponentProps, type ModalHostApi } from "@/components/modal/ModalHost";

const prompt = { title: "移除项目", description: "确认移除？", action: "移除" };

function fixture() {
  let api!: ModalHostApi;
  function Consumer() {
    api = useModalHost();
    return null;
  }
  function Form({ resolve }: ModalComponentProps<string>) {
    return <button onClick={() => resolve("已保存")}>保存</button>;
  }
  const view = render(<StrictMode><ModalHostProvider><Consumer /></ModalHostProvider></StrictMode>);
  return { ...view, api: () => api, open: (signal?: AbortSignal) => api.open<{}, string>(Form, {}, { signal }) };
}

describe("ModalHost", () => {
  it("settles all waiters and releases cancellation listeners on teardown", async () => {
    const { api, open, unmount } = fixture();
    const controller = new AbortController();
    const removed = vi.spyOn(controller.signal, "removeEventListener");
    const results = vi.fn();
    act(() => { void Promise.all([open(), api().confirm(prompt, controller.signal)]).then(results); });
    unmount();
    await act(async () => {});
    expect(results).toHaveBeenCalledWith([null, false]);
    expect(removed).toHaveBeenCalledWith("abort", expect.any(Function));
    expect(await open()).toBeNull();
    expect(await api().confirm(prompt)).toBe(false);
  });

  it("cancels only the requested entry and never opens pre-aborted forms", async () => {
    const { api, open } = fixture();
    const original = api();
    const controller = new AbortController();
    const first = vi.fn();
    act(() => { void open(controller.signal).then(first); void open(); });
    await act(async () => controller.abort());
    expect(first).toHaveBeenCalledWith(null);
    expect(screen.getAllByText("保存")).toHaveLength(1);
    expect(await open(controller.signal)).toBeNull();
    expect(api()).toBe(original);
    act(() => api().closeAll());
    expect(screen.queryByText("保存")).toBeNull();
  });

  it("honors the first result even when closeAll and a late abort race", async () => {
    const { api, open } = fixture();
    const controller = new AbortController();
    const result = vi.fn();
    act(() => { void open(controller.signal).then(result); });
    await act(async () => {
      screen.getByText("保存").click();
      api().closeAll();
      controller.abort();
    });
    expect(result).toHaveBeenCalledExactlyOnceWith("已保存");
  });
});
