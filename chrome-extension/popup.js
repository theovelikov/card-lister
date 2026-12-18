// Popup: shows quick instructions and a live status for the optional localhost
// bridge (whether the local Pokemon Card Lister backend has a CSV ready).

const bridgeEl = document.getElementById("bridge");

function setBridge(text, cls) {
  bridgeEl.textContent = text;
  bridgeEl.className = "bridge " + cls;
}

chrome.runtime.sendMessage({ type: "FETCH_BACKEND_CSV" }, (resp) => {
  if (chrome.runtime.lastError || !resp) {
    setBridge("Local app bridge unavailable — use the file picker.", "bridge--off");
    return;
  }
  if (resp.ok) {
    setBridge("Local app connected — CSV ready to load.", "bridge--ok");
  } else if (resp.reason === "no-export") {
    setBridge("Local app connected, but no CSV exported yet.", "bridge--off");
  } else {
    setBridge("Local app not reachable — use the file picker.", "bridge--off");
  }
});

// Removal CSV (from a section dump / bulk remove in the app).
const removalEl = document.getElementById("removal");
chrome.runtime.sendMessage({ type: "FETCH_REMOVAL_CSV" }, (resp) => {
  if (chrome.runtime.lastError || !resp || !resp.ok) return;
  const rows = Math.max(0, resp.text.split(/\r\n|\r|\n/).filter((l) => l.trim()).length - 1);
  removalEl.textContent = `Removal CSV queued (${rows} SKUs${resp.label ? " — " + resp.label : ""}). Open the Seller Portal to load it.`;
  removalEl.className = "bridge bridge--ok";
  removalEl.style.display = "";
});
