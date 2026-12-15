// Run against an isolated production build with a development login and Playwright installed.
// node scripts/benchmark_group_chat.cjs <local-web-port> [message-count] [samples]
const { chromium } = require("playwright");
const assert = require("node:assert/strict");

async function benchmark(browser, port, size = 200, samples = 41) {
  const origin = "http://127.0.0.1:" + Number(port);
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  const failures = [];
  page.on("pageerror", e => failures.push(e.message));
  const group = { group_id: "grp_bench", name: "群聊性能验收", description: "", knowledge_space_ids: [] };
  const members = ["方明", "李洁", "季敏"].map((display_name, i) => ({ display_name, principal_id: "b" + i }));
  const messages = Array.from({ length: +size }, (_, i) => {
    const sender = members[i % members.length];
    return {
      node_id: "n" + i, role: "user", content: "第 " + i + " 条消息，请核对进度 @方明",
      sender_id: sender.principal_id, sender_name: sender.display_name, sender_kind: "user",
      attachments: [], created_at: new Date(Date.UTC(2026, 0, 1, 0, 0, i * 15)).toISOString(),
      mentions: ["方明"], reply_to_node_id: i && i % 4 === 0 ? "n" + (i - 1) : null,
    };
  });
  await page.route("**/api/v1/groups/grp_bench**", route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/events")) return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
    const json = url.pathname.endsWith("/messages") ? messages :
      url.pathname.endsWith("/tasks") ? [] : { group, members, agents: [] };
    return route.fulfill({ json });
  });
  await page.goto(origin + "/groups/grp_bench");
  await page.getByTestId("group-bubble-n" + (size - 1)).waitFor({ state: "attached", timeout: 15000 });
  const timings = await page.getByTestId("group-pill-composer").locator("textarea").evaluate(async (el, n) => {
    const { set } = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");
    el.focus();
    const results = [];
    for (let i = 0; i < n + 5; i++) {
      await new Promise(requestAnimationFrame);
      const start = performance.now();
      set.call(el, el.value + "字");
      el.dispatchEvent(new InputEvent("input", { bubbles: true, data: "字", inputType: "insertText" }));
      results.push(performance.now() - start);
    }
    if (el.value.length !== n + 5) throw new Error("输入框未保留全部字符");
    return results.slice(5).sort((a,b) => a-b);
  }, +samples);
  assert.equal(await page.locator("[data-testid^=group-bubble-n]").count(), +size);
  assert.deepEqual(failures, []);
  console.log(JSON.stringify({ size, samples, inputDispatchMedianMs: timings[Math.floor(samples/2)],
    p95Ms: timings[Math.floor(samples * 0.95)] }));
}
(async () => {
  const browser = await chromium.launch({ headless: true });
  try { await benchmark(browser, ...process.argv.slice(2)); }
  finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
