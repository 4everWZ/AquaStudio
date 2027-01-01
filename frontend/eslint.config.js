import path from "node:path";
import { fileURLToPath } from "node:url";
import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

const frontendDir = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(frontendDir, "src");

const pluginRoot = path.resolve(frontendDir, "../src/tuber_studio/plugins");
const sourcePatterns = ["src/**/*.{ts,tsx}", "src/tuber_studio/plugins/*/frontend/**/*.{ts,tsx,js,jsx,mjs}"];

function inside(root, filename) {
  const relative = path.relative(root, filename);
  if (relative === ".." || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) return null;
  return relative.split(path.sep).join("/");
}

function resolveLocal(fromFile, specifier) {
  if (typeof specifier !== "string") return null;
  const name = specifier.split(/[?#]/)[0];
  if (name.startsWith("@/")) return path.resolve(srcRoot, name.slice(2));
  if (name.startsWith(".")) return path.resolve(path.dirname(fromFile), name);
  if (name.startsWith("/")) return path.resolve(frontendDir, name.slice(1));
  return null;
}

function literal(node) {
  if (node.type === "Literal") return node.value;
  if (node.type === "TemplateLiteral") return node.quasis[0].value.cooked;
  return null;
}

const architecturalBoundariesPlugin = {
  rules: {
    "layer-boundaries": {
      meta: {
        type: "problem",
        docs: {
          description: "Enforce §7.3 frontend architectural layer and sibling feature boundaries.",
        },
        schema: [],
      },
      create(context) {
        const filename = context.filename;
        if (!filename || filename === "<input>") return {};
        const plugin = inside(pluginRoot, filename);
        const relFromSrc = inside(srcRoot, filename);
        if (!plugin && !relFromSrc) return {};
        const owner = plugin?.split("/")[0];
        if (relFromSrc?.startsWith("plugins/")) {
          return { Program(node) {
            context.report({ node, message: "Place plugin code in src/tuber_studio/plugins/<id>/frontend/." });
          } };
        }

        const sourceLayer = relFromSrc?.split("/")[0];
        const sourceFeature = sourceLayer === "features" ? relFromSrc.split("/")[1] : null;

        function checkImport(node, specifier, glob = false) {
          const target = resolveLocal(filename, specifier);
          if (!target) return;
          const targetRel = inside(srcRoot, target);
          const pluginRel = inside(pluginRoot, target);
          if (owner) {
            if (targetRel !== "shared" && !targetRel?.startsWith("shared/") && !pluginRel?.startsWith(`${owner}/frontend/`)) {
              context.report({ node, message: `Plugin ${owner} may only import its own frontend and shared APIs (${specifier}).` });
            }
            return;
          }
          if (pluginRel !== null || targetRel?.startsWith("plugins/")) {
            if (glob && pluginRel === "*/frontend/index.tsx") return;
            context.report({ node, message: `Host modules must discover plugins through the generic slot (${specifier}).` });
            return;
          }
          if (!targetRel) return;
          const targetLayer = targetRel.split("/")[0];
          const targetFeature = targetLayer === "features" ? targetRel.split("/")[1] : null;

          if (sourceLayer === "shared" && ["shell", "features", "entries", "app"].includes(targetLayer)) {
            context.report({
              node,
              message: `src/shared/** must never import src/${targetLayer}/** (${specifier}).`,
            });
            return;
          }

          if (sourceLayer === "shell" && ["features", "entries", "app"].includes(targetLayer)) {
            context.report({
              node,
              message: `src/shell/** must never import src/${targetLayer}/** (${specifier}).`,
            });
            return;
          }

          if (sourceLayer === "features") {
            if (targetLayer === "entries" || targetLayer === "app") {
              context.report({
                node,
                message: `src/features/${sourceFeature}/** must not import src/${targetLayer}/** (${specifier}).`,
              });
              return;
            }
            if (targetLayer === "features" && targetFeature && targetFeature !== sourceFeature) {
              context.report({
                node,
                message: `Cross-feature import forbidden: src/features/${sourceFeature}/** cannot import src/features/${targetFeature}/** (${specifier}). Promote shared code to src/shared/.`,
              });
            }
          }
        }

        return {
          ImportDeclaration(node) {
            checkImport(node.source, node.source.value);
          },
          ExportNamedDeclaration(node) {
            if (node.source) checkImport(node.source, node.source.value);
          },
          ExportAllDeclaration(node) {
            if (node.source) checkImport(node.source, node.source.value);
          },
          ImportExpression(node) {
            checkImport(node.source, literal(node.source));
          },
          TSImportType(node) {
            const source = node.source ?? node.argument;
            if (source) checkImport(source, literal(source));
          },
          CallExpression(node) {
            const { callee, arguments: args } = node;
            if (callee.type === "Identifier" && callee.name === "require" && args[0]) {
              checkImport(args[0], literal(args[0]));
            }
            if (callee.type === "MemberExpression" && callee.object.type === "MetaProperty"
                && callee.property.name === "glob" && args[0]) {
              const patterns = args[0].type === "ArrayExpression" ? args[0].elements : [args[0]];
              for (const pattern of patterns) {
                if (pattern) checkImport(pattern, literal(pattern), true);
              }
            }
          },
        };
      },
    },
  },
};

export default tseslint.config(
  {
    ignores: ["dist/**", ".vite/**", "node_modules/**", "../src/tuber_studio/web_dist/**"],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: sourcePatterns,
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: {
        ...globals.browser,
      },
    },
    plugins: {
      "react-hooks": reactHooks,
      "tuber-arch": architecturalBoundariesPlugin,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "tuber-arch/layer-boundaries": "error",
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
    },
  },
  {
    files: sourcePatterns,
    ignores: ["src/shared/api/**"],
    rules: {
      "no-restricted-globals": [
        "error",
        {
          name: "fetch",
          message: "Raw fetch() is forbidden outside src/shared/api/. Use shared/api/client.ts or shared/api/sse.ts.",
        },
      ],
      "no-restricted-properties": [
        "error",
        {
          object: "window",
          property: "fetch",
          message: "Raw window.fetch() is forbidden outside src/shared/api/. Use shared/api/client.ts or shared/api/sse.ts.",
        },
        {
          object: "globalThis",
          property: "fetch",
          message: "Raw globalThis.fetch() is forbidden outside src/shared/api/. Use shared/api/client.ts or shared/api/sse.ts.",
        },
        {
          object: "self",
          property: "fetch",
          message: "Raw self.fetch() is forbidden outside src/shared/api/. Use shared/api/client.ts or shared/api/sse.ts.",
        },
      ],
    },
  },
  {
    files: ["scripts/**/*.mjs", "public/**/*.js", "*.config.{js,ts}"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: {
        ...globals.node,
      },
    },
  },
  {
    files: ["public/studio-path.js"],
    languageOptions: {
      globals: {
        ...globals.browser,
      },
    },
  },
  {
    files: ["public/worklets/**/*.js"],
    languageOptions: {
      globals: {
        AudioWorkletProcessor: "readonly",
        registerProcessor: "readonly",
        sampleRate: "readonly",
        currentFrame: "readonly",
        currentTime: "readonly",
      },
    },
  }
);
