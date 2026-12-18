import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

import { validateExtension } from "./check-extension.mjs";

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const extensionRoot = path.join(repositoryRoot, "chrome-extension");

test("manifest and popup only reference files that exist", async () => {
  const references = await validateExtension(extensionRoot);
  assert.ok(references.includes("src/background.js"));
  assert.ok(references.includes("popup.html"));
});

test("all extension JavaScript has valid syntax", async () => {
  const sourceDirectory = path.join(extensionRoot, "src");
  const sourceFiles = (await readdir(sourceDirectory))
    .filter((file) => file.endsWith(".js"))
    .map((file) => path.join(sourceDirectory, file));
  sourceFiles.push(path.join(extensionRoot, "popup.js"));

  const failures = [];
  for (const filePath of sourceFiles) {
    try {
      new vm.Script(await readFile(filePath, "utf8"), { filename: filePath });
    } catch (error) {
      failures.push(error.message);
    }
  }
  assert.deepEqual(failures, []);
});
