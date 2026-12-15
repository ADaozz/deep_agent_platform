// Build the actual editor modules using the web project's installed toolchain.
// Pass a second checkout's workflows directory to measure that revision.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { performance } from "node:perf_hooks";

const require = createRequire(new URL("../apps/web/package.json", import.meta.url));
const { buildSync } = require("esbuild");
const dir = resolve(process.argv[2] ?? "apps/web/src/features/workflows");
const bundled = buildSync({
  stdin: { contents: 'export * from "./workflowGraph";export * from "./workflowValidation";', resolveDir: dir },
  platform: "node", format: "esm", bundle: true, write: false,
});
const graph = await import("data:text/javascript;base64," + Buffer.from(bundled.outputFiles[0].contents).toString("base64"));

function workflow(size, shape) {
  const nodes = [{ id: "start", type: "input" }];
  const edges = [];
  for (let i = 1; i < size - 1; i++) {
    const previous = nodes.at(-1).id;
    const id = "n" + i;
    const instruction = "{{ inputs.query }}" + (shape === "chain" && i > 1 ? " {{nodes." + previous + ".output}}" : "");
    nodes.push({ id, type: "llm", title: "分析 " + i, instruction });
    edges.push({ source: shape === "chain" ? previous : "start", target: id });
    if (shape === "parallel") edges.push({ source: id, target: "out" });
  }
  if (shape === "chain") edges.push({ source: nodes.at(-1).id, target: "out" });
  nodes.push({ id: "out", type: "output", instruction: "{{inputs.query}}" });
  return { name: "研究", budget: { max_steps: size }, inputs: { query: { type: "string" } }, nodes, edges };
}

function measure(fn, count) {
  const samples = [];
  for (let i = 0; i < 10; i++) {
    const start = performance.now();
    for (let j = 0; j < count; j++) fn();
    if (i) samples.push((performance.now() - start) * 1000 / count);
  }
  return Number(samples.sort((a,b) => a-b)[4].toFixed(3));
}

for (const size of [10, 50]) {
  for (const shape of ["chain", "parallel"]) {
    const dsl = workflow(size, shape);
    const index = () => graph.buildWorkflowGraph?.(dsl);
    const readCards = (data) => dsl.nodes.map((n) => [
      data ? data.bindings.get(n.id) : graph.nodeInputBindings(dsl, n),
      data ? data.outputs.get(n.id) : graph.nodeOutputFields(dsl, n),
      data ? data.consumers.get(n.id) : graph.nodeOutputConsumers(dsl, n.id),
    ]);
    const saved = index();
    const hover = () => graph.computeHoverHighlight(dsl, { kind: "output", sourceNodeId: "start", fieldName: "query" }, saved);
    const validate = () => graph.buildWorkflowValidationSummary(dsl, undefined, true, saved);
    const cards = readCards(saved);
    assert.equal(cards[0][2].length, size - 1);
    assert.equal(cards.at(-1)[0][0].path, "inputs.query");
    assert.equal(hover().edgeIndices.size, dsl.edges.length);
    assert.equal(hover().nodeIds.size, size);
    assert.equal(validate().errorCount, 0);
    const times = {
      prepare_cards: measure(() => readCards(index()), 25),
      read_cards: measure(() => readCards(saved), 25),
      hover: measure(hover, 100),
      validate: measure(validate, 50),
    };
    console.log(JSON.stringify({size, shape, median_us: times}));
  }
}
