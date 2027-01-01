import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";

const frontend = fileURLToPath(new URL("../", import.meta.url));
const repo = path.dirname(path.resolve(frontend));
const config = path.join(frontend, "eslint.config.js");
const host = new ESLint({ cwd: frontend });
const external = new ESLint({ cwd: repo, overrideConfigFile: config });
const plugin = "src/tuber_studio/plugins/example/frontend/index.tsx";
const slot = "src/shared/slots.ts";
const glob = "../../../src/tuber_studio/plugins/*/frontend/index.tsx";

async function lint(file, source) {
  const isPlugin = file.startsWith("src/tuber_studio/");
  const engine = isPlugin ? external : host;
  const filePath = path.resolve(isPlugin ? repo : frontend, file);
  assert.equal(await engine.isPathIgnored(filePath), false, file);
  const [result] = await engine.lintText(source, { filePath });
  assert.equal(result.fatalErrorCount, 0, JSON.stringify(result.messages));
  return result.messages.map((issue) => issue.ruleId);
}

test("one generic host discovery pattern and shared plugin API", async () => {
  assert.deepEqual(await lint(slot, `export const slots = import.meta.glob("${glob}");`), []);
  assert.deepEqual(await lint(plugin, 'import "@/shared/api/client"; export * from "./components/card";'), []);
  assert.deepEqual(await lint(plugin, "export const View = () => <span />;"), []);
  assert.ok((await lint(plugin, 'fetch("/api/v1/anything");')).includes("no-restricted-globals"));
});

for (const [file, source] of [
  [plugin, 'import "@/features/chat";'],
  [plugin, 'export * from "@/shell/studio";'],
  [plugin, 'import type { X } from "../../other/frontend/data";'],
  [plugin, 'import("../../other/frontend");'],
  [plugin, 'type Data = import("../../other/frontend/types").Data;'],
  [plugin, 'require("../backend/sidecar");'],
  [plugin, 'import.meta.glob("../../*/frontend/index.tsx");'],
  [slot, `import "${glob.replace("*", "example")}";`],
  [slot, `import.meta.glob(["${glob.replace("*", "example")}"]); `],
  [slot, "import(`../../../src/tuber_studio/plugins/example/frontend/index.tsx`);"],
  [slot, 'import(`../../../src/tuber_studio/plugins/${id}/frontend/index.tsx`);'],
  [slot, 'export * from "@/plugins/example";'],
  ["src/plugins/example/old.ts", "export const legacy = true;"],
  ["src/features/chat/card.ts", 'import "@/features/live/live";'],
]) {
  test(`reject ${file} → ${source}`, async () => {
    assert.ok((await lint(file, source)).includes("tuber-arch/layer-boundaries"));
  });
}
