"use strict";

const $ = (sel) => document.querySelector(sel);
const contentEl = $("#content");
const passEl = $("#passphrase");
const vaultIdEl = $("#vault_id");
const newlineEl = $("#newline");
const resultCard = $("#result-card");
const resultEl = $("#result");
const statusEl = $("#status");
const metaEl = $("#meta");
const counterEl = $("#counter");
const fileInfoEl = $("#fileinfo");
const dropEl = $("#drop");
const fileEl = $("#file");
const buttons = [$("#encrypt"), $("#decrypt")];

let lastAction = null;
let loadedName = "vault-output.txt";

function setStatus(text, kind) {
  statusEl.textContent = text || "";
  statusEl.className = "status" + (kind ? " " + kind : "");
}

function updateCounter() {
  const chars = contentEl.value.length;
  counterEl.textContent = chars ? chars.toLocaleString("nl-NL") + " tekens" : "";
}

function setBusy(busy) {
  buttons.forEach((b) => (b.disabled = busy));
  if (busy) setStatus("Bezig…", "");
}

/* ---------- tabs (Tekst / Bestand) ---------- */
function showPanel(which) {
  const isText = which === "text";
  $("#tab-text").classList.toggle("is-active", isText);
  $("#tab-file").classList.toggle("is-active", !isText);
  $("#tab-text").setAttribute("aria-selected", String(isText));
  $("#tab-file").setAttribute("aria-selected", String(!isText));
  $("#panel-text").hidden = !isText;
  $("#panel-file").hidden = isText;
}

$("#tab-text").addEventListener("click", () => showPanel("text"));
$("#tab-file").addEventListener("click", () => showPanel("file"));

/* ---------- file input + drag & drop ---------- */
function loadFile(file) {
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) {
    setStatus("Bestand is groter dan 5 MB.", "err");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    contentEl.value = reader.result;
    loadedName = file.name;
    updateCounter();
    fileInfoEl.textContent = file.name + " · " + (file.size / 1024).toFixed(1).replace(".", ",") + " kB geladen";
    fileInfoEl.classList.add("has-file");
    showPanel("text");
    setStatus("Bestand geladen: " + file.name, "");
  };
  reader.readAsText(file);
}

fileEl.addEventListener("change", (ev) => loadFile(ev.target.files && ev.target.files[0]));

["dragenter", "dragover"].forEach((type) =>
  dropEl.addEventListener(type, (ev) => {
    ev.preventDefault();
    dropEl.classList.add("is-over");
  })
);
["dragleave", "drop"].forEach((type) =>
  dropEl.addEventListener(type, (ev) => {
    ev.preventDefault();
    dropEl.classList.remove("is-over");
  })
);
dropEl.addEventListener("drop", (ev) => loadFile(ev.dataTransfer && ev.dataTransfer.files[0]));

/* ---------- api ---------- */
async function run(action) {
  const content = contentEl.value;
  const passphrase = passEl.value;
  if (!content.trim()) {
    setStatus("Vul eerst inhoud in.", "err");
    contentEl.focus();
    return;
  }
  if (!passphrase) {
    setStatus("Vul de passphrase in.", "err");
    passEl.focus();
    return;
  }

  const body = {
    action,
    content: newlineEl.checked ? content.replace(/\n*$/, "\n") : content,
    passphrase,
  };
  const vaultId = vaultIdEl.value.trim();
  if (vaultId) body.vault_id = vaultId;

  setBusy(true);
  try {
    const res = await fetch("/api", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({ status: "fail", msg: "Onleesbaar antwoord van de server." }));
    if (data.status !== "success") {
      setStatus(data.msg || "Mislukt.", "err");
      return;
    }
    lastAction = action;
    resultEl.value = data.result;
    resultCard.hidden = false;
    metaEl.textContent = data.result.length.toLocaleString("nl-NL") + " tekens · " + data.msg;
    setStatus(action === "encrypt" ? "Versleuteld." : "Ontsleuteld.", "ok");
    resultEl.scrollTop = 0;
  } catch (err) {
    setStatus("Netwerkfout: " + err.message, "err");
  } finally {
    setBusy(false);
  }
}

$("#encrypt").addEventListener("click", () => run("encrypt"));
$("#decrypt").addEventListener("click", () => run("decrypt"));

$("#clear").addEventListener("click", () => {
  contentEl.value = "";
  resultEl.value = "";
  resultCard.hidden = true;
  lastAction = null;
  fileInfoEl.textContent = "";
  fileInfoEl.classList.remove("has-file");
  updateCounter();
  setStatus("", "");
  contentEl.focus();
});

$("#reveal").addEventListener("click", (ev) => {
  const btn = ev.currentTarget;
  const show = passEl.type === "password";
  passEl.type = show ? "text" : "password";
  btn.textContent = show ? "verberg" : "toon";
  btn.setAttribute("aria-pressed", String(show));
});

$("#copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(resultEl.value);
    setStatus("Gekopieerd naar klembord.", "ok");
  } catch {
    resultEl.select();
    document.execCommand("copy");
    setStatus("Gekopieerd.", "ok");
  }
});

$("#download").addEventListener("click", () => {
  const name = lastAction === "encrypt"
    ? loadedName + ".vault"
    : loadedName.replace(/\.vault$/, "") + ".plain";
  const blob = new Blob([resultEl.value], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
});

contentEl.addEventListener("input", updateCounter);
contentEl.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) {
    ev.preventDefault();
    run(ev.shiftKey ? "decrypt" : "encrypt");
  }
});

updateCounter();
