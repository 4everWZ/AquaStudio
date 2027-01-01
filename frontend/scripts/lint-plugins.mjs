import { glob } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";

// Flat config scopes globs to the working directory when supplied explicitly.
// Run this pass from the repository root so physical plugin packages are included.
const root = fileURLToPath(new URL("../../", import.meta.url));
const eslint = new ESLint({
  cwd: root,
  overrideConfigFile: path.join(root, "frontend/eslint.config.js"),
});
const files = [];
for await (const file of glob("src/tuber_studio/plugins/*/frontend/**/*.{ts,tsx,js,jsx,mjs}", { cwd: root })) {
  if (await eslint.isPathIgnored(file)) throw new Error(`ESLint ignored ${file}.`);
  files.push(file);
}
// A checkout can have backend-only plugins. Never treat an ignored source file as validated.
const results = files.length ? await eslint.lintFiles(files) : [];
const formatter = await eslint.loadFormatter("stylish");
console.log(`Checked ${results.length} plugin frontend files.`);
const report = formatter.format(results);
if (report) console.log(report);
if (results.some((file) => file.errorCount)) process.exitCode = 1;
