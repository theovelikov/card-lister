const fs = require("node:fs");
const path = require("node:path");

const MARKER = "card-lister.json";
const KNOWN_FILES = [MARKER, "inventory.db", "session_store.db"];
const IGNORED = new Set([".DS_Store", "desktop.ini", "Thumbs.db", ".localized"]);

function dataFolderFor(chosen) {
  let entries;
  try {
    entries = fs.readdirSync(chosen).filter((name) => !IGNORED.has(name));
  } catch {
    return chosen;
  }
  if (entries.length === 0 || KNOWN_FILES.some((name) => entries.includes(name))) return chosen;
  return path.join(chosen, "Card Lister");
}

module.exports = { dataFolderFor };
