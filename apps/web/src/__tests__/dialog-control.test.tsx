import { act, renderHook } from "@testing-library/react";
import { expect, it } from "vitest";
import { useDialog } from "@/components/modal/ModalHost";

it("keeps only the current request and ignores callbacks from replaced dialogs", async () => {
  const { result, unmount } = renderHook(() => useDialog<string, number>());
  let old!: Promise<number | null>;
  let current!: Promise<number | null>;
  act(() => { old = result.current.open("first"); });
  const previous = result.current;
  act(() => { current = result.current.open("second"); });
  expect(await old).toBeNull();
  act(() => previous.resolve(123));
  expect(result.current.isOpen).toBe(true);
  expect(result.current.params).toBe("second");
  act(() => result.current.resolve(42));
  expect(await current).toBe(42);
  expect(result.current.isOpen).toBe(false);
  act(() => { current = result.current.open("third"); });
  unmount();
  expect(await current).toBeNull();
});
