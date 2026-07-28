const drop = document.getElementById("drop");
const picker = document.getElementById("picker");
const queue = document.getElementById("queue");
const items = document.getElementById("items");
const summary = document.getElementById("summary");
const uploadButton = document.getElementById("upload");
const clearButton = document.getElementById("clear");
const albumRow = document.getElementById("albumRow");
const albumInput = document.getElementById("album");
const albumList = document.getElementById("albums");
const logoutForm = document.getElementById("logout");
const hint = document.getElementById("hint");

// How many pictures to send at once. Keeps a phone on wifi from stalling.
const CONCURRENCY = 3;

let config = { maxBytes: 200 * 1024 * 1024, extensions: [], albumsEnabled: true, albums: [] };
let entries = [];
let nextId = 1;
let uploading = false;

init();

async function init() {
  try {
    const response = await fetch("/api/config");
    if (response.status === 401) {
      window.location.href = "/login";
      return;
    }
    config = await response.json();
  } catch {
    // Fall back to the defaults above; the server validates anyway.
  }
  picker.accept = config.extensions.map((ext) => `.${ext}`).join(",") || "image/*";
  albumRow.hidden = !config.albumsEnabled;
  logoutForm.hidden = !config.authRequired;
  renderAlbums(config.albums);
  hint.textContent = `Pictures up to ${formatSize(config.maxBytes)} are saved to the shared folder and picked up by Immich on the next scan.`;
}

function renderAlbums(albums) {
  albumList.innerHTML = "";
  for (const album of albums || []) {
    const option = document.createElement("option");
    option.value = album;
    albumList.appendChild(option);
  }
}

picker.addEventListener("change", () => {
  add(picker.files);
  picker.value = "";
});

for (const event of ["dragenter", "dragover"]) {
  drop.addEventListener(event, (e) => {
    e.preventDefault();
    drop.classList.add("over");
  });
}
for (const event of ["dragleave", "drop"]) {
  drop.addEventListener(event, (e) => {
    e.preventDefault();
    drop.classList.remove("over");
  });
}
drop.addEventListener("drop", (e) => add(e.dataTransfer.files));

// Dropping a picture anywhere else should not navigate away from the page.
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => e.preventDefault());

uploadButton.addEventListener("click", uploadAll);
clearButton.addEventListener("click", () => {
  entries = entries.filter((entry) => entry.state === "queued" || entry.state === "sending");
  render();
});

window.addEventListener("beforeunload", (e) => {
  if (uploading) e.preventDefault();
});

function add(fileList) {
  for (const file of fileList) {
    if (!looksLikePicture(file)) {
      entries.push({ id: nextId++, file, state: "error", message: "Not a picture", progress: 0 });
      continue;
    }
    if (file.size > config.maxBytes) {
      entries.push({ id: nextId++, file, state: "error", message: `Larger than ${formatSize(config.maxBytes)}`, progress: 0 });
      continue;
    }
    const duplicate = entries.some(
      (entry) => entry.file.name === file.name && entry.file.size === file.size && entry.state !== "error",
    );
    if (duplicate) continue;
    entries.push({ id: nextId++, file, state: "queued", message: formatSize(file.size), progress: 0 });
  }
  render();
}

function looksLikePicture(file) {
  if (file.type.startsWith("image/")) return true;
  // Raw and HEIC files often arrive with an empty type, so fall back to the extension.
  const ext = file.name.split(".").pop().toLowerCase();
  return config.extensions.includes(ext);
}

async function uploadAll() {
  const pending = entries.filter((entry) => entry.state === "queued");
  if (!pending.length || uploading) return;

  uploading = true;
  setBusy(true);
  const album = config.albumsEnabled ? albumInput.value.trim() : "";

  let cursor = 0;
  const workers = Array.from({ length: Math.min(CONCURRENCY, pending.length) }, async () => {
    while (cursor < pending.length) {
      const entry = pending[cursor++];
      await send(entry, album);
    }
  });
  await Promise.all(workers);

  uploading = false;
  setBusy(false);
  if (album && !config.albums.includes(album) && entries.some((e) => e.state === "done")) {
    config.albums.push(album);
    config.albums.sort();
    renderAlbums(config.albums);
  }
  render();
}

function send(entry, album) {
  return new Promise((resolve) => {
    const body = new FormData();
    body.append("file", entry.file, entry.file.name);
    if (album) body.append("album", album);

    const request = new XMLHttpRequest();
    request.open("POST", "/api/upload");
    request.upload.addEventListener("progress", (event) => {
      if (!event.lengthComputable) return;
      entry.progress = event.loaded / event.total;
      updateRow(entry);
    });
    request.addEventListener("load", () => {
      let payload = {};
      try {
        payload = JSON.parse(request.responseText);
      } catch {
        payload = {};
      }
      if (request.status === 401) {
        entry.state = "error";
        entry.message = "Session expired — reloading";
        setTimeout(() => (window.location.href = "/login"), 800);
      } else if (request.status >= 200 && request.status < 300) {
        entry.state = "done";
        entry.duplicate = Boolean(payload.duplicate);
        entry.message = payload.duplicate ? "Already in the folder" : `Saved as ${payload.filename}`;
      } else {
        entry.state = "error";
        entry.message = payload.error || `Upload failed (${request.status})`;
      }
      finish(entry, resolve);
    });
    request.addEventListener("error", () => {
      entry.state = "error";
      entry.message = "Network error";
      finish(entry, resolve);
    });
    request.addEventListener("abort", () => {
      entry.state = "error";
      entry.message = "Cancelled";
      finish(entry, resolve);
    });

    entry.state = "sending";
    entry.progress = 0;
    updateRow(entry);
    request.send(body);
  });
}

function finish(entry, resolve) {
  entry.progress = 1;
  updateRow(entry);
  updateSummary();
  resolve();
}

function setBusy(busy) {
  uploadButton.disabled = busy;
  clearButton.disabled = busy;
  uploadButton.textContent = busy ? "Uploading…" : "Upload";
}

function render() {
  queue.hidden = entries.length === 0;
  items.innerHTML = "";
  for (const entry of entries) items.appendChild(row(entry));
  updateSummary();
}

function row(entry) {
  const li = document.createElement("li");
  li.className = "item";
  li.dataset.id = entry.id;

  const thumb = document.createElement("img");
  thumb.className = "thumb";
  thumb.alt = "";
  if (entry.file.type.startsWith("image/")) {
    thumb.src = URL.createObjectURL(entry.file);
    thumb.addEventListener("load", () => URL.revokeObjectURL(thumb.src), { once: true });
  }

  const middle = document.createElement("div");
  const name = document.createElement("div");
  name.className = "name";
  name.textContent = entry.file.name;
  name.title = entry.file.name;
  const meta = document.createElement("div");
  meta.className = "meta";
  const bar = document.createElement("div");
  bar.className = "bar";
  bar.appendChild(document.createElement("span"));
  middle.append(name, meta, bar);

  const remove = document.createElement("button");
  remove.className = "remove";
  remove.type = "button";
  remove.title = "Remove from the list";
  remove.setAttribute("aria-label", `Remove ${entry.file.name}`);
  remove.textContent = "✕";
  remove.addEventListener("click", () => {
    if (entry.state === "sending") return;
    entries = entries.filter((candidate) => candidate.id !== entry.id);
    render();
  });

  li.append(thumb, middle, remove);
  paint(li, entry);
  return li;
}

function updateRow(entry) {
  const li = items.querySelector(`[data-id="${entry.id}"]`);
  if (li) paint(li, entry);
}

function paint(li, entry) {
  const meta = li.querySelector(".meta");
  const fill = li.querySelector(".bar > span");
  meta.className = "meta";
  if (entry.state === "error") meta.classList.add("bad");
  else if (entry.state === "done") meta.classList.add(entry.duplicate ? "skip" : "ok");

  meta.textContent =
    entry.state === "sending" ? `${Math.round(entry.progress * 100)}% of ${formatSize(entry.file.size)}` : entry.message;
  fill.style.width = `${Math.round(entry.progress * 100)}%`;
  li.classList.toggle("done", entry.state === "done" || entry.state === "error");
}

function updateSummary() {
  const counts = { queued: 0, done: 0, error: 0, skipped: 0 };
  for (const entry of entries) {
    if (entry.state === "queued" || entry.state === "sending") counts.queued++;
    else if (entry.state === "error") counts.error++;
    else if (entry.duplicate) counts.skipped++;
    else counts.done++;
  }
  const parts = [];
  if (counts.queued) parts.push(`${counts.queued} ready`);
  if (counts.done) parts.push(`${counts.done} uploaded`);
  if (counts.skipped) parts.push(`${counts.skipped} already there`);
  if (counts.error) parts.push(`${counts.error} failed`);
  summary.textContent = parts.join(" · ") || "Ready";
  uploadButton.disabled = uploading || counts.queued === 0;
}

function formatSize(bytes) {
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}
