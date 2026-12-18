import { access, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function values(record) {
  return record && typeof record === "object" ? Object.values(record) : [];
}

function manifestReferences(manifest) {
  const references = new Set([
    ...values(manifest.icons),
    manifest.background?.service_worker,
    manifest.action?.default_popup,
    ...values(manifest.action?.default_icon),
  ]);

  for (const contentScript of manifest.content_scripts ?? []) {
    for (const file of [...(contentScript.js ?? []), ...(contentScript.css ?? [])]) {
      references.add(file);
    }
  }

  for (const resourceGroup of manifest.web_accessible_resources ?? []) {
    for (const file of resourceGroup.resources ?? []) references.add(file);
  }

  references.delete(undefined);
  return [...references];
}

function localHtmlReferences(html) {
  const references = [];
  const pattern = /<(?:script|link)\b[^>]*?\b(?:src|href)=["']([^"']+)["']/gi;
  for (const match of html.matchAll(pattern)) {
    if (!/^(?:[a-z]+:|\/\/|#)/i.test(match[1])) references.push(match[1]);
  }
  return references;
}

function resolveInside(extensionRoot, reference) {
  const resolved = path.resolve(extensionRoot, reference);
  const relative = path.relative(extensionRoot, resolved);
  if (relative.startsWith("..") || path.isAbsolute(relative)) {
    throw new Error(`Extension reference escapes its directory: ${reference}`);
  }
  return resolved;
}

export async function validateExtension(extensionRoot) {
  const manifestPath = path.join(extensionRoot, "manifest.json");
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  const references = manifestReferences(manifest);

  for (const reference of references) {
    const filePath = resolveInside(extensionRoot, reference);
    try {
      await access(filePath);
    } catch {
      throw new Error(`Manifest references missing file: ${reference}`);
    }
  }

  if (manifest.action?.default_popup) {
    const popupPath = resolveInside(extensionRoot, manifest.action.default_popup);
    const popupDirectory = path.dirname(popupPath);
    const popupHtml = await readFile(popupPath, "utf8");
    for (const reference of localHtmlReferences(popupHtml)) {
      const filePath = resolveInside(extensionRoot, path.relative(extensionRoot, path.resolve(popupDirectory, reference)));
      try {
        await access(filePath);
      } catch {
        throw new Error(`Popup references missing file: ${reference}`);
      }
    }
  }

  return references;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const extensionRoot = path.join(repositoryRoot, "chrome-extension");
  const references = await validateExtension(extensionRoot);
  console.log(`Chrome extension manifest is valid (${references.length} referenced files).`);
}
