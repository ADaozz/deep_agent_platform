import { afterEach, expect, it, vi } from "vitest";

import {
  type AuthSession, createProject, deleteProject, fetchAuthorizedBlob, fetchProjectMembers, groupsApi, knowledgeApi,
  TENANT_ACCESS_REVOKED_EVENT, workflowsApi,
} from "@/lib/api";

const auth: AuthSession = {
  token: "token", principalId: "me", email: "test@example.com", displayName: "我", tenantId: "tenant", workspaceId: "ws",
};

afterEach(() => vi.unstubAllGlobals());

it("encodes each resource ID independently and preserves query parameters and page metadata", async () => {
  const fetcher = vi.fn(() => Promise.resolve(Response.json([], { headers: { "X-Has-More": "true" } })));
  vi.stubGlobal("fetch", fetcher);
  await fetchProjectMembers(auth, "p/a #?");
  await workflowsApi(auth).list(true, { project_id: "p/a", visibility: "project" });
  const page = await groupsApi(auth).tasksPage("two words", 12, 36);
  expect(page).toEqual({ items: [], hasMore: true });
  expect(fetcher).toHaveBeenNthCalledWith(1, "/api/v1/projects/p%2Fa%20%23%3F/members", expect.anything());
  expect(fetcher).toHaveBeenNthCalledWith(2, "/api/v1/workflows?include_archived=true&project_id=p%2Fa&visibility=project", expect.anything());
  expect(fetcher).toHaveBeenNthCalledWith(3, "/api/v1/groups/two%20words/tasks?limit=12&offset=36", expect.anything());
});

it("keeps the browser multipart boundary and the active tenant for a knowledge upload", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ file_id: "file" }));
  vi.stubGlobal("fetch", fetcher);
  const file = new File(["hello"], "资料.txt");
  await knowledgeApi(auth).upload("sp", file);
  const [url, init] = fetcher.mock.calls[0];
  expect(url).toEqual("/api/v1/knowledge/spaces/sp/uploads");
  expect(init.method).toBe("POST");
  expect(init.body.get("file")).toBe(file);
  expect(init.body.get("workspace_id")).toBe(auth.workspaceId);
  const headers = new Headers(init.headers);
  expect(headers.get("content-type")).toBeNull();
  expect(headers.get("x-tenant-id")).toBe(auth.tenantId);
  expect(headers.get("authorization")).toBe("Bearer token");
});

it("emits the revoked tenant even for empty-response commands and avoids echoing validation input", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(Response.json({ detail: "user is not a member of tenant" }, { status: 403 }))
    .mockResolvedValueOnce(Response.json({ detail: [{ msg: "name is required", input: "private" }] }, { status: 422 }));
  vi.stubGlobal("fetch", fetcher);
  const revoked = vi.fn();
  window.addEventListener(TENANT_ACCESS_REVOKED_EVENT, revoked);
  try {
    await expect(deleteProject(auth, "a")).resolves.toBeUndefined();
    await expect(deleteProject(auth, "b")).rejects.toThrow(/权限已失效/);
    expect(revoked).toHaveBeenCalledOnce();
    expect(revoked.mock.calls[0][0].detail).toEqual({ tenantId: "tenant" });
    await expect(createProject(auth, "")).rejects.toThrow(/^name is required$/);
  } finally {
    window.removeEventListener(TENANT_ACCESS_REVOKED_EVENT, revoked);
  }
});

it("never sends workspace credentials to an external preview URL", async () => {
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(new Response("content")));
  vi.stubGlobal("fetch", fetcher);
  for (const url of ["https://unrelated.invalid/content", "//unrelated.invalid/content", "data:text/plain,hello"]) {
    await expect(fetchAuthorizedBlob(auth, url)).rejects.toThrow();
  }
  expect(fetcher).not.toHaveBeenCalled();
  await fetchAuthorizedBlob(auth, "/api/v1/files/file/content");
  expect(fetcher).toHaveBeenCalledOnce();
});
