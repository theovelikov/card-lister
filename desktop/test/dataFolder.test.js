const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { after, test } = require("node:test");
const { dataFolderFor } = require("../src/dataFolder");

const created = [];

function tempDir() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "card-lister-folder-"));
  created.push(dir);
  return dir;
}

after(() => {
  for (const dir of created) fs.rmSync(dir, { recursive: true, force: true });
});

test("an empty or missing folder is used as is", () => {
  const dir = tempDir();
  fs.writeFileSync(path.join(dir, ".DS_Store"), "");
  assert.equal(dataFolderFor(dir), dir);
  assert.equal(dataFolderFor(path.join(dir, "new")), path.join(dir, "new"));
});

test("a folder full of unrelated files gets a Card Lister subfolder", () => {
  const dir = tempDir();
  fs.writeFileSync(path.join(dir, "taxes.pdf"), "");
  assert.equal(dataFolderFor(dir), path.join(dir, "Card Lister"));
});

test("an existing Card Lister data folder is reused", () => {
  for (const known of ["card-lister.json", "inventory.db", "session_store.db"]) {
    const dir = tempDir();
    fs.writeFileSync(path.join(dir, "notes.txt"), "");
    fs.writeFileSync(path.join(dir, known), "");
    assert.equal(dataFolderFor(dir), dir);
  }
});
