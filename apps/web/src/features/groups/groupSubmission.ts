import { createStore } from "zustand/vanilla";
import type { LibraryFile } from "@/lib/api";

export function newGroupSubmissionKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join("");
}

interface Draft {
  input: string;
  attachedFiles: LibraryFile[];
  replyId: string | null;
  retryKey?: string;
}

function emptyDraft(): Draft {
  return { input: "", attachedFiles: [], replyId: null };
}

// The scoped view owns this store. A pending send can finish while its pane is being replaced.
export function createGroupComposer() {
  const store = createStore(() => ({ draft: emptyDraft(), sending: false }));
  function edit(change: Partial<Omit<Draft, "retryKey">>) {
    store.setState(({ draft }) => ({ draft: { ...draft, ...change, retryKey: undefined } }));
  }

  async function send<T>(post: (draft: Draft, key: string) => Promise<T>) {
    const { draft, sending } = store.getState();
    if (sending || (!draft.input.trim() && !draft.attachedFiles.length)) return;
    const key = draft.retryKey ?? newGroupSubmissionKey();
    const cleared = emptyDraft();
    store.setState({ draft: cleared, sending: true });
    try {
      const result = await post(draft, key);
      store.setState({ sending: false });
      return result;
    } catch (error) {
      // A later edit owns the composer even if the user has cleared it again.
      store.setState(current => ({
        sending: false,
        draft: current.draft === cleared ? { ...draft, retryKey: key } : current.draft,
      }));
      throw error;
    }
  }

  return { store, edit, send };
}
