let table;
let messages = [];
const selected = new Set();
let statusPollTimer;

function formatSize(mb) {
  if (mb >= 1024) {
    return `${(mb / 1024).toFixed(2)} GB`;
  }
  return `${Number(mb || 0).toFixed(2)} MB`;
}

function selectedMessages() {
  return messages.filter((message) => selected.has(message.id));
}

function escapeHtml(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function updateSummary(summary) {
  const selectedItems = selectedMessages();
  const selectedMb = selectedItems.reduce((total, message) => total + message.size_mb, 0);
  document.querySelector("#selectedCount").textContent = selectedItems.length;
  document.querySelector("#selectedStorage").textContent = formatSize(selectedMb);
  document.querySelector("#bulkToolbar").classList.toggle("hidden", selectedItems.length === 0);
  if (summary) {
    document.querySelector("#totalMessages").textContent = summary.total_messages;
    document.querySelector("#totalStorage").textContent =
      summary.total_size_gb >= 1 ? `${summary.total_size_gb} GB` : `${summary.total_size_mb} MB`;
  }
}

function attachmentHtml(message) {
  if (!message.attachments.length) {
    return "<div class=\"attachments\">No attachment metadata found.</div>";
  }
  const items = message.attachments
    .map((attachment) => {
      const label = attachment.inline ? "inline image" : "attachment";
      return `<li>${escapeHtml(attachment.filename)} (${attachment.size_mb} MB, ${label})</li>`;
    })
    .join("");
  return `<div class="attachments"><ul>${items}</ul></div>`;
}

function renderTable(data) {
  messages = data.messages;
  selected.clear();
  if (table) {
    table.destroy();
  }
  const tbody = document.querySelector("#messagesTable tbody");
  tbody.innerHTML = "";
  messages.forEach((message) => {
    const row = document.createElement("tr");
    row.dataset.messageId = message.id;
    row.innerHTML = `
      <td><input type="checkbox" class="row-select" data-id="${message.id}"></td>
      <td>${message.date ? message.date.slice(0, 10) : ""}</td>
      <td>${escapeHtml(message.from)}</td>
      <td>${escapeHtml(message.subject || "(no subject)")}</td>
      <td data-order="${message.size_mb}">${message.size_mb.toFixed(2)}</td>
      <td>${message.has_attachment ? "Yes" : "No"}</td>
      <td class="row-actions">
        <button class="preview" data-id="${message.id}">Preview</button>
        <button class="download" data-id="${message.id}">Download</button>
        <button class="delete danger" data-id="${message.id}">Delete</button>
      </td>
    `;
    tbody.appendChild(row);
  });
  table = new DataTable("#messagesTable", {
    order: [[4, "desc"]],
    pageLength: 50,
    columnDefs: [{ orderable: false, targets: [0, 6] }],
  });
  updateSummary(data.summary);
}

async function loadMessages() {
  const params = new URLSearchParams({
    per_page: "10000",
    date_from: document.querySelector("#filterDateFrom").value,
    date_to: document.querySelector("#filterDateTo").value,
    min_size: document.querySelector("#filterMinSize").value,
    sender: document.querySelector("#filterSender").value,
  });
  const response = await fetch(`/api/messages?${params}`);
  renderTable(await response.json());
}

async function pollStatus() {
  const panel = document.querySelector("#progressPanel");
  const text = document.querySelector("#progressText");
  const scanButton = document.querySelector("#scanButton");
  const stopButton = document.querySelector("#stopScanButton");
  panel.classList.remove("hidden");
  const response = await fetch("/api/status");
  const status = await response.json();
  if (status.status === "error") {
    text.textContent = status.error || "Scan failed.";
    scanButton.disabled = false;
    stopButton.disabled = true;
    return;
  }
  if (status.status === "complete") {
    panel.classList.add("hidden");
    scanButton.disabled = false;
    stopButton.disabled = true;
    await loadMessages();
    return;
  }
  if (status.status === "cancelled") {
    text.textContent = `Scan stopped at ${status.processed} of ${status.total} messages processed`;
    scanButton.disabled = false;
    stopButton.disabled = true;
    await loadMessages();
    return;
  }
  if (status.status === "stopping") {
    text.textContent = `Stopping... ${status.processed} of ${status.total} messages processed`;
  } else {
    text.textContent = `Scanning... ${status.processed} of ${status.total} messages processed`;
  }
  statusPollTimer = window.setTimeout(pollStatus, 2000);
}

async function startScan() {
  const scanButton = document.querySelector("#scanButton");
  const stopButton = document.querySelector("#stopScanButton");
  scanButton.disabled = true;
  stopButton.disabled = false;
  window.clearTimeout(statusPollTimer);
  const params = new URLSearchParams({
    date_from: document.querySelector("#scanDateFrom").value,
    date_to: document.querySelector("#scanDateTo").value,
    min_size: document.querySelector("#scanMinSize").value,
    sender: document.querySelector("#scanSender").value,
  });
  const response = await fetch(`/api/scan?${params}`);
  if (response.status === 401) {
    const result = await response.json();
    window.location = result.auth_url || "/authorize";
    return;
  }
  await pollStatus();
}

async function stopScan() {
  const stopButton = document.querySelector("#stopScanButton");
  stopButton.disabled = true;
  document.querySelector("#progressText").textContent = "Stopping after the current Gmail request finishes...";
  await fetch("/api/scan/stop", { method: "POST" });
}

async function deleteMessages(ids) {
  const chosen = messages.filter((message) => ids.includes(message.id));
  const totalMb = chosen.reduce((total, message) => total + message.size_mb, 0);
  const confirmed = window.confirm(
    `Move ${ids.length} message(s), ${formatSize(totalMb)}, to Gmail Trash?\n\nMessages moved to Trash. Empty Gmail Trash to free storage.`
  );
  if (!confirmed) {
    return;
  }
  const response = await fetch("/api/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message_ids: ids }),
  });
  const result = await response.json();
  window.alert(result.warning || "Messages moved to Trash.");
  await loadMessages();
}

document.addEventListener("click", async (event) => {
  const target = event.target;
  if (target.id === "scanButton") {
    await startScan();
  }
  if (target.id === "stopScanButton") {
    await stopScan();
  }
  if (target.id === "applyFilters") {
    await loadMessages();
  }
  if (target.id === "selectAll") {
    messages.forEach((message) => selected.add(message.id));
    document.querySelectorAll(".row-select").forEach((checkbox) => {
      checkbox.checked = true;
    });
    updateSummary();
  }
  if (target.id === "deselectAll") {
    selected.clear();
    document.querySelectorAll(".row-select").forEach((checkbox) => {
      checkbox.checked = false;
    });
    updateSummary();
  }
  if (target.id === "downloadSelected") {
    window.location = `/api/bulk-download?message_ids=${encodeURIComponent([...selected].join(","))}`;
  }
  if (target.id === "deleteSelected") {
    await deleteMessages([...selected]);
  }
  if (target.classList.contains("preview")) {
    const row = target.closest("tr");
    const dataRow = table.row(row);
    const message = messages.find((item) => item.id === target.dataset.id);
    if (dataRow.child.isShown()) {
      dataRow.child.hide();
    } else {
      dataRow.child(attachmentHtml(message)).show();
    }
  }
  if (target.classList.contains("download")) {
    const message = messages.find((item) => item.id === target.dataset.id);
    if (message && message.attachments.length) {
      window.location = `/api/bulk-download?message_ids=${encodeURIComponent(message.id)}`;
    }
  }
  if (target.classList.contains("delete")) {
    await deleteMessages([target.dataset.id]);
  }
});

document.addEventListener("change", (event) => {
  if (event.target.classList.contains("row-select")) {
    if (event.target.checked) {
      selected.add(event.target.dataset.id);
    } else {
      selected.delete(event.target.dataset.id);
    }
    updateSummary();
  }
});

loadMessages();
