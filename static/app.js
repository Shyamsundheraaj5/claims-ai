const state = {
  user: null,
  authMode: "login",
  view: "employee",
  claims: [],
  filter: "all",
  selectedReviewId: null,
  prefillFile: null,
  previewBlobUrl: null,
  toastTimer: null,
  dialogResolve: null,
  dialogRequireInput: false,
};

const $ = (id) => document.getElementById(id);

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (ch) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
));

const fmtMoney = (currency, val) =>
  val == null ? "—" : `${esc(currency)} ${Number(val).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

const fmtLabel = (s) => esc(String(s).replace(/_/g, " "));

const getToken = () => localStorage.getItem("token");

function notify(text, kind = "info") {
  const el = $("status-banner");
  clearTimeout(state.toastTimer);
  el.textContent = text;
  el.className = "status-banner show" + (kind === "error" ? " is-error" : kind === "ok" ? " is-ok" : "");
  state.toastTimer = setTimeout(() => el.classList.remove("show"), 4200);
}

function setAppError(msg) {
  const el = $("app-error");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
}

function extractError(data, fallback) {
  if (!data) return fallback;
  if (typeof data.detail === "string") return data.detail;
  if (data.detail?.message) return data.detail.message;
  if (Array.isArray(data.detail) && data.detail[0]?.msg) return data.detail[0].msg;
  return fallback;
}

function handleSessionExpired() {
  localStorage.removeItem("token");
  state.user = null;
  state.claims = [];
  $("session-expired-banner").classList.remove("hidden");
  updateUI(true);
}

async function apiFetch(url, options = {}) {
  const token = getToken();
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(url, { ...options, headers });
  if (res.status === 401 && token) {
    handleSessionExpired();
    return null;
  }
  return res;
}

/* Native <dialog> helper */
function openDialog({ title, desc = "", inputLabel = "", requireInput = false, confirmText = "Confirm", confirmClass = "btn-primary", showInput = false }) {
  const dlg = $("action-dialog");
  $("dialog-title").textContent = title;
  $("dialog-desc").textContent = desc;
  $("dialog-desc").classList.toggle("hidden", !desc);
  $("dialog-input-wrap").classList.toggle("hidden", !showInput);
  $("dialog-input-label").textContent = inputLabel;
  $("dialog-input").value = "";
  $("dialog-error").textContent = "";
  $("dialog-confirm").textContent = confirmText;
  $("dialog-confirm").className = confirmClass;
  state.dialogRequireInput = showInput && requireInput;

  return new Promise((resolve) => {
    state.dialogResolve = resolve;
    dlg.returnValue = "";
    dlg.showModal();
    if (showInput) {
      $("dialog-input").focus();
    } else {
      $("dialog-cancel").focus();
    }
  });
}

$("dialog-form").addEventListener("submit", (e) => {
  if (e.submitter?.value === "confirm" && state.dialogRequireInput) {
    const val = $("dialog-input").value.trim();
    if (!val) {
      e.preventDefault();
      $("dialog-error").textContent = "This field is required.";
      $("dialog-input").focus();
      return;
    }
  }
});

$("action-dialog").addEventListener("close", () => {
  const dlg = $("action-dialog");
  const val = dlg.returnValue;
  const inputVal = $("dialog-input").value.trim();
  dlg.returnValue = "";
  if (state.dialogResolve) {
    const fn = state.dialogResolve;
    state.dialogResolve = null;
    fn(val === "confirm" ? { confirmed: true, value: inputVal } : { confirmed: false, value: "" });
  }
});

/* Auth UI */
function setAuthMode(mode) {
  state.authMode = mode;
  const isLogin = mode === "login";
  $("tab-login").setAttribute("aria-selected", String(isLogin));
  $("tab-register").setAttribute("aria-selected", String(!isLogin));
  $("auth-submit").textContent = isLogin ? "Sign in" : "Create account";
  $("auth-password").setAttribute("autocomplete", isLogin ? "current-password" : "new-password");
  $("auth-error").textContent = "";
}

$("tab-login").addEventListener("click", () => setAuthMode("login"));
$("tab-register").addEventListener("click", () => setAuthMode("register"));

$("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("auth-error").textContent = "";
  const email = $("auth-email").value.trim();
  const password = $("auth-password").value;
  if (!email || password.length < 6) {
    $("auth-error").textContent = "Enter a valid email and a password of at least 6 characters.";
    return;
  }

  const btn = $("auth-submit");
  btn.disabled = true;
  btn.textContent = state.authMode === "register" ? "Creating…" : "Signing in…";
  try {
    if (state.authMode === "register") {
      const res = await fetch("/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      const data = await res.json();
      if (!res.ok) {
        $("auth-error").textContent = extractError(data, "Could not create account.");
        return;
      }
      notify("Account created. Sign in to continue.", "ok");
      setAuthMode("login");
      return;
    }

    const body = new URLSearchParams({ username: email, password });
    const res = await fetch("/login", { method: "POST", body });
    const data = await res.json();
    if (!res.ok) {
      $("auth-error").textContent = extractError(data, "Invalid email or password.");
      return;
    }
    localStorage.setItem("token", data.access_token);
    $("auth-password").value = "";
    $("session-expired-banner").classList.add("hidden");
    notify("Signed in.", "ok");
    updateUI();
  } catch {
    $("auth-error").textContent = "Network error. Please check your connection and try again.";
  } finally {
    btn.disabled = false;
    btn.textContent = state.authMode === "login" ? "Sign in" : "Create account";
  }
});

function logout() {
  localStorage.removeItem("token");
  state.user = null;
  state.claims = [];
  state.prefillFile = null;
  if (state.previewBlobUrl) {
    URL.revokeObjectURL(state.previewBlobUrl);
    state.previewBlobUrl = null;
  }
  $("session-expired-banner").classList.add("hidden");
  notify("Signed out.");
  updateUI();
}

$("logout-btn").addEventListener("click", logout);

/* Role Navigation */
function setView(view) {
  state.view = view;
  for (const btn of document.querySelectorAll("[data-view]")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.view === view));
  }
  $("view-employee").classList.toggle("hidden", view !== "employee");
  $("view-reviewer").classList.toggle("hidden", view !== "reviewer");
  $("view-admin").classList.toggle("hidden", view !== "admin");
  setAppError("");

  if (view === "reviewer") {
    renderReviewQueue();
  } else if (view === "admin") {
    loadAdminConsole();
  }
}

document.querySelector(".view-nav").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-view]");
  if (btn && !btn.classList.contains("hidden")) setView(btn.dataset.view);
});

async function updateUI(skipExpiredReset = false) {
  const loggedIn = !!getToken();
  $("auth-section").classList.toggle("hidden", loggedIn);
  $("app-section").classList.toggle("hidden", !loggedIn);
  $("user-info").classList.toggle("hidden", !loggedIn);
  if (!loggedIn) {
    state.user = null;
    if (!skipExpiredReset) setAppError("");
    return;
  }

  const meRes = await apiFetch("/me");
  if (!meRes) return;
  if (!meRes.ok) {
    handleSessionExpired();
    return;
  }
  state.user = await meRes.json();
  $("user-email").textContent = state.user.email;
  $("user-role").textContent = state.user.role;

  const isReviewerOrAdmin = state.user.role === "reviewer" || state.user.role === "admin";
  const isAdmin = state.user.role === "admin";
  $("nav-reviewer").classList.toggle("hidden", !isReviewerOrAdmin);
  $("nav-admin").classList.toggle("hidden", !isAdmin);
  $("new-claim-details").open = state.user.role === "employee";

  const defaultView = isAdmin ? "admin" : isReviewerOrAdmin ? "reviewer" : "employee";
  await loadClaims();
  setView(defaultView);
}

/* Step 1: Receipt Auto-fill (Employee) */
function setPrefillStatus(text, kind = "") {
  const el = $("prefill-status");
  if (!text) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = text;
  el.className = "prefill-status" + (kind === "error" ? " is-error" : kind === "ok" ? " is-ok" : "");
}

function addCustomFieldRow(k = "", v = "") {
  const row = document.createElement("div");
  row.className = "dynamic-row custom-field-row";
  row.innerHTML = `
    <input type="text" class="cf-key" placeholder="Field name (e.g. PNR, Vendor)" aria-label="Custom field name" value="${esc(k)}" />
    <input type="text" class="cf-val" placeholder="Value" aria-label="Custom field value" value="${esc(v)}" />
    <button type="button" class="btn-danger btn-sm" data-remove-row aria-label="Remove custom field">Remove</button>
  `;
  $("custom-fields").appendChild(row);
  return row;
}

async function handlePrefillFile(file) {
  if (!file) return;
  state.prefillFile = file;
  $("main-file-name").textContent = file.name;
  setPrefillStatus(`Scanning ${file.name} with AI…`);
  const form = new FormData();
  form.append("file", file);

  try {
    const res = await apiFetch("/claims/prefill", { method: "POST", body: form });
    if (!res) return;
    const data = await res.json();
    if (!res.ok) {
      setPrefillStatus(extractError(data, "Could not auto-fill from this file. You can fill the form manually."), "error");
      return;
    }

    if (data.title) $("f-title").value = data.title;
    if (data.claim_number) $("f-number").value = data.claim_number;
    if (data.amount) $("f-amount").value = data.amount;
    if (data.currency) $("f-currency").value = data.currency;
    if (data.expense_date) $("f-date").value = data.expense_date;

    const catLower = String(data.category || "").toLowerCase();
    const catSelect = $("f-category");
    for (const opt of catSelect.options) {
      if (catLower.includes(opt.value.toLowerCase())) {
        catSelect.value = opt.value;
        break;
      }
    }

    $("custom-fields").innerHTML = "";
    for (const [k, v] of Object.entries(data.details || {})) {
      if (v) addCustomFieldRow(k, v);
    }

    setPrefillStatus("Fields filled from receipt. Review them carefully, then click Submit & verify.", "ok");
    $("f-amount").focus();
  } catch {
    setPrefillStatus("Network error while scanning receipt. Fill the form manually.", "error");
  }
}

$("prefill-file").addEventListener("change", (e) => handlePrefillFile(e.target.files[0]));
$("prefill-camera").addEventListener("change", (e) => handlePrefillFile(e.target.files[0]));

$("f-main-file").addEventListener("change", (e) => {
  const f = e.target.files[0];
  if (f) {
    state.prefillFile = f;
    $("main-file-name").textContent = f.name;
  } else if (!state.prefillFile) {
    $("main-file-name").textContent = "No main file selected";
  }
});

$("add-custom-field-btn").addEventListener("click", () => {
  const row = addCustomFieldRow();
  row.querySelector(".cf-key").focus();
});

$("add-proof-field-btn").addEventListener("click", () => {
  const row = document.createElement("div");
  row.className = "dynamic-row proof-field-row";
  row.innerHTML = `
    <input type="text" class="pf-label" placeholder="Document label (e.g. Boarding Pass)" aria-label="Proof document label" />
    <input type="file" class="pf-file" accept=".pdf,.png,.jpg,.jpeg" aria-label="Proof document file" />
    <button type="button" class="btn-danger btn-sm" data-remove-row aria-label="Remove proof row">Remove</button>
  `;
  $("proof-fields").appendChild(row);
  row.querySelector(".pf-label").focus();
});

$("new-claim-form").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-remove-row]");
  if (btn) btn.parentElement.remove();
});

$("new-claim-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const title = $("f-title").value.trim();
  const claimNumber = $("f-number").value.trim() || null;
  const amount = $("f-amount").value.trim();
  const currency = ($("f-currency").value || "INR").trim().toUpperCase();
  const category = $("f-category").value;
  const expenseDate = $("f-date").value;
  const mainFile = $("f-main-file").files[0] || state.prefillFile;

  if (!title || title.length < 3 || !amount || Number(amount) <= 0 || !expenseDate) {
    notify("Fill Title (min 3 chars), Amount, and Expense date.", "error");
    return;
  }

  const details = {};
  for (const row of document.querySelectorAll(".custom-field-row")) {
    const k = row.querySelector(".cf-key").value.trim();
    const v = row.querySelector(".cf-val").value.trim();
    if (k && v) details[k] = v;
  }

  const btn = $("submit-claim-btn");
  if (btn.disabled) return;
  btn.disabled = true;
  btn.textContent = "Submitting…";
  try {
    const res = await apiFetch("/claims", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title,
        claim_number: claimNumber,
        amount,
        currency,
        category,
        expense_date: expenseDate,
        details,
      }),
    });
    if (!res) return;
    const claim = await res.json();
    if (!res.ok) {
      notify(extractError(claim, "Could not submit claim."), "error");
      return;
    }

    let attached = 0;
    if (mainFile) {
      const form = new FormData();
      form.append("file", mainFile);
      form.append("label", "main");
      const attRes = await apiFetch(`/claims/${claim.id}/attachments`, { method: "POST", body: form });
      if (attRes?.ok) attached++;
    }

    for (const row of document.querySelectorAll(".proof-field-row")) {
      const lbl = row.querySelector(".pf-label").value.trim() || "supporting";
      const f = row.querySelector(".pf-file").files[0];
      if (!f) continue;
      const form = new FormData();
      form.append("file", f);
      form.append("label", lbl);
      const attRes = await apiFetch(`/claims/${claim.id}/attachments`, { method: "POST", body: form });
      if (attRes?.ok) attached++;
    }

    let verifyMsg = "";
    if (attached > 0) {
      btn.textContent = "Verifying…";
      const vRes = await apiFetch(`/claims/${claim.id}/verify`, { method: "POST" });
      if (vRes?.ok) {
        const verified = await vRes.json();
        verifyMsg = verified.review_warnings?.length
          ? ` (${verified.review_warnings.length} flag(s))`
          : " (proof verified)";
      }
    }

    $("new-claim-form").reset();
    $("f-currency").value = "INR";
    $("prefill-file").value = "";
    $("prefill-camera").value = "";
    state.prefillFile = null;
    $("main-file-name").textContent = "No main file selected";
    $("custom-fields").innerHTML = "";
    $("proof-fields").innerHTML = "";
    setPrefillStatus("");
    notify(`Claim #${claim.id} submitted${verifyMsg}.`, "ok");
    await loadClaims();
  } finally {
    btn.disabled = false;
    btn.textContent = "Submit & verify";
  }
});

/* Export CSV */
async function exportCsv(statusFilter = "") {
  const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
  const res = await apiFetch(`/claims/export${qs}`);
  if (!res) return;
  if (!res.ok) return notify("Could not export CSV.", "error");
  const blob = await res.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objUrl;
  a.download = "claims_export.csv";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 10_000);
  notify("Exported claims CSV.", "ok");
}

$("export-csv-btn").addEventListener("click", () => {
  const filter = ["pending", "approved"].includes(state.filter) ? state.filter : "";
  exportCsv(filter);
});
$("admin-export-csv-btn").addEventListener("click", () => exportCsv(""));

/* Filter strip */
document.querySelector(".filter-strip").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-filter]");
  if (!btn) return;
  state.filter = btn.dataset.filter;
  for (const b of document.querySelectorAll("[data-filter]")) {
    b.setAttribute("aria-pressed", String(b === btn));
  }
  renderClaimsList();
});

function needsAttention(c) {
  return !c.is_closed && (
    (c.review_warnings?.length > 0) ||
    (c.missing_fields?.length > 0) ||
    (c.requested_items?.some(r => !r.fulfilled)) ||
    (c.policy_checks?.some(p => p.status === "failed")) ||
    c.last_verified_status === "mismatch" ||
    c.last_verified_status === "stale"
  );
}

function updateSummaryCounts() {
  const pendingCount = state.claims.filter(c => c.status === "pending" && !c.is_closed).length;
  $("count-all").textContent = state.claims.length;
  $("count-pending").textContent = pendingCount;
  $("count-attention").textContent = state.claims.filter(needsAttention).length;
  $("count-approved").textContent = state.claims.filter(c => c.status === "approved").length;
  $("nav-pending-count").textContent = pendingCount;
  $("queue-count").textContent = pendingCount;
}

/* Shared Claim Actions */
async function openAuthedBlob(url) {
  const res = await apiFetch(url);
  if (!res) return;
  if (!res.ok) {
    const data = await res.json();
    return notify(extractError(data, "Could not load file."), "error");
  }
  const blob = await res.blob();
  const objUrl = URL.createObjectURL(blob);
  window.open(objUrl, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(objUrl), 60_000);
}

async function doVerify(id, btn) {
  if (btn) { btn.disabled = true; btn.textContent = "Verifying…"; }
  try {
    const res = await apiFetch(`/claims/${id}/verify`, { method: "POST" });
    if (!res) return;
    const data = await res.json();
    if (!res.ok) return notify(extractError(data, "Verification failed."), "error");
    if (data.review_warnings?.length) {
      notify(`Found ${data.review_warnings.length} flag(s) on claim #${id}.`, "error");
    } else {
      notify(`Claim #${id} verified against attached proofs.`, "ok");
    }
    await loadClaims();
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Verify proof"; }
  }
}

async function doReview(id, status) {
  const isReject = status === "rejected";
  const result = await openDialog({
    title: isReject ? `Reject claim #${id}?` : `Approve claim #${id}?`,
    desc: isReject
      ? "A reason is required so the employee knows what to fix."
      : "Add an optional note for the audit trail.",
    inputLabel: isReject ? "Rejection reason" : "Approval note (optional)",
    showInput: true,
    requireInput: isReject,
    confirmText: isReject ? "Reject claim" : "Approve claim",
    confirmClass: isReject ? "btn-danger-solid" : "btn-approve",
  });
  if (!result.confirmed) return;

  const claim = state.claims.find(c => c.id === id);
  const res = await apiFetch(`/claims/${id}/review`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      status,
      review_note: result.value,
      ...(claim?.version ? { expected_version: claim.version } : {}),
    }),
  });
  if (!res) return;
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Review failed."), "error");
  notify(`Claim #${id} ${status}.`, "ok");
  await loadClaims();
}

async function doFollowup(id) {
  const result = await openDialog({
    title: `Follow up on claim #${id}`,
    desc: "Your note resets this claim to pending for re-review.",
    inputLabel: "Justification / follow-up note",
    showInput: true,
    requireInput: true,
    confirmText: "Submit follow-up",
  });
  if (!result.confirmed) return;

  const res = await apiFetch(`/claims/${id}/followup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note: result.value }),
  });
  if (!res) return;
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Follow-up failed."), "error");
  notify(`Follow-up submitted on claim #${id}.`, "ok");
  await loadClaims();
}

async function doProceed(id) {
  const result = await openDialog({
    title: "Proceed without missing proof",
    desc: "This waiver will be permanently recorded in the audit log.",
    inputLabel: "Reason for proceeding",
    showInput: true,
    requireInput: true,
    confirmText: "Record waiver",
  });
  if (!result.confirmed) return;

  const res = await apiFetch(`/claims/${id}/proceed`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: result.value }),
  });
  if (!res) return;
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Could not record waiver."), "error");
  notify(`Waiver recorded for claim #${id}.`, "ok");
  await loadClaims();
}

async function doClose(id) {
  const result = await openDialog({
    title: `Permanently close claim #${id}?`,
    desc: "Once closed, the verdict is final. Reviews, follow-ups, attachments, and deletion are permanently locked.",
    confirmText: "Close permanently",
    confirmClass: "btn-dark",
  });
  if (!result.confirmed) return;

  const res = await apiFetch(`/claims/${id}/close`, { method: "POST" });
  if (!res) return;
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Could not close claim."), "error");
  notify(`Claim #${id} permanently closed.`, "ok");
  await loadClaims();
}

async function doDelete(id) {
  const result = await openDialog({
    title: `Delete claim #${id}?`,
    desc: "The claim will be removed from active views. Its audit history stays preserved.",
    confirmText: "Delete claim",
    confirmClass: "btn-danger-solid",
  });
  if (!result.confirmed) return;

  const res = await apiFetch(`/claims/${id}`, { method: "DELETE" });
  if (!res) return;
  if (!res.ok) {
    const data = await res.json();
    return notify(extractError(data, "Could not delete claim."), "error");
  }
  notify(`Claim #${id} deleted.`, "ok");
  await loadClaims();
}

async function doFillField(id, field, labelText, isDetails) {
  const result = await openDialog({
    title: `Provide ${labelText}`,
    inputLabel: labelText,
    showInput: true,
    requireInput: true,
    confirmText: "Save",
  });
  if (!result.confirmed) return;

  const body = isDetails ? { details: { [field]: result.value } } : { [field]: result.value };
  const res = await apiFetch(`/claims/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res) return;
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Could not update claim."), "error");
  notify(`Saved ${labelText} on claim #${id}.`, "ok");
  await loadClaims();
}

async function doToggleAudit(id, scope) {
  const box = scope.querySelector(`[id="audit-${id}"]`);
  if (!box) return;
  if (!box.classList.contains("hidden")) {
    box.classList.add("hidden");
    return;
  }
  box.innerHTML = "Loading audit trail…";
  box.classList.remove("hidden");
  const res = await apiFetch(`/claims/${id}/audit`);
  if (!res) return;
  if (!res.ok) {
    const data = await res.json();
    box.classList.add("hidden");
    return notify(extractError(data, "Could not load audit trail."), "error");
  }
  const logs = await res.json();
  box.innerHTML = logs.length
    ? logs.map(l => {
      const ts = esc(new Date(l.created_at).toLocaleString("en-IN"));
      const transition = l.old_status && l.new_status && l.old_status !== l.new_status
        ? ` (${esc(l.old_status)} → ${esc(l.new_status)})`
        : "";
      const note = l.note ? ` — ${esc(l.note)}` : "";
      return `<div class="audit-row"><strong>${fmtLabel(l.action)}</strong>${transition} by ${esc(l.actor_email || `user #${Number(l.actor_id)}`)} · ${ts}${note}</div>`;
    }).join("")
    : "<div>No audit entries yet.</div>";
}

function addRequestRow(id, scope) {
  const rows = scope.querySelector(`[id="req-rows-${id}"]`);
  if (!rows) return;
  const row = document.createElement("div");
  row.className = "dynamic-row req-input-row";
  row.innerHTML = `
    <input type="text" class="rq-label" placeholder="Label (e.g. Boarding Pass, GST No)" aria-label="Request label" />
    <select class="rq-kind" aria-label="Request type">
      <option value="file">File</option>
      <option value="text">Text</option>
    </select>
    <select class="rq-type" aria-label="Allowed file type">
      <option value="">PDF / PNG / JPEG</option>
      <option value="pdf">PDF only</option>
      <option value="png">PNG only</option>
      <option value="jpeg">JPEG only</option>
      <option value="png,jpeg">PNG / JPEG</option>
    </select>
    <button type="button" class="btn-danger btn-sm" data-remove-row aria-label="Remove request row">Remove</button>
  `;
  row.querySelector(".rq-kind").addEventListener("change", (ev) => {
    row.querySelector(".rq-type").classList.toggle("hidden", ev.target.value !== "file");
  });
  rows.appendChild(row);
  row.querySelector(".rq-label").focus();
}

async function doSubmitRequests(id, scope) {
  const rows = Array.from(scope.querySelectorAll(`[id="req-rows-${id}"] .req-input-row`));
  let sent = 0;
  for (const row of rows) {
    const label = row.querySelector(".rq-label").value.trim();
    const kind = row.querySelector(".rq-kind").value;
    const typeVal = row.querySelector(".rq-type").value;
    if (!label) continue;
    const accepted_types = kind === "file" && typeVal ? typeVal.split(",") : null;
    const res = await apiFetch(`/claims/${id}/request-info`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label, kind, accepted_types }),
    });
    if (!res) return;
    if (!res.ok) {
      const data = await res.json();
      return notify(extractError(data, "Could not request info."), "error");
    }
    sent++;
  }
  if (!sent) return notify("Add at least one label.", "error");
  notify(`Sent ${sent} request(s) on claim #${id}.`, "ok");
  await loadClaims();
}

async function handleActionClick(e) {
  const removeBtn = e.target.closest("[data-remove-row]");
  if (removeBtn) {
    removeBtn.parentElement.remove();
    return;
  }
  const el = e.target.closest("[data-action]");
  if (!el) return;
  const scope = e.currentTarget;
  const id = Number(el.dataset.id);
  switch (el.dataset.action) {
    case "verify": return doVerify(id, el);
    case "audit": return doToggleAudit(id, scope);
    case "approve": return doReview(id, "approved");
    case "reject": return doReview(id, "rejected");
    case "followup": return doFollowup(id);
    case "proceed": return doProceed(id);
    case "close": return doClose(id);
    case "delete": return doDelete(id);
    case "view-file": return openAuthedBlob(`/claims/${id}/file`);
    case "view-att": return openAuthedBlob(`/claims/${id}/attachments/${Number(el.dataset.attId)}/file`);
    case "preview-att": return loadReceiptPreview(id, Number(el.dataset.attId), el.dataset.ctype);
    case "fill-missing": return doFillField(id, el.dataset.field, el.dataset.field.replace(/_/g, " "), false);
    case "fill-text-req": return doFillField(id, el.dataset.label, el.dataset.label, true);
    case "toggle-req-form": {
      const box = scope.querySelector(`[id="req-form-${id}"]`);
      if (!box) return;
      if (!box.classList.contains("hidden")) {
        box.classList.add("hidden");
        return;
      }
      const rows = scope.querySelector(`[id="req-rows-${id}"]`);
      if (rows && !rows.children.length) addRequestRow(id, scope);
      box.classList.remove("hidden");
      return;
    }
    case "add-req-row": return addRequestRow(id, scope);
    case "submit-req": return doSubmitRequests(id, scope);
  }
}

$("claims-list").addEventListener("click", handleActionClick);
$("review-detail-pane").addEventListener("click", handleActionClick);

$("claims-list").addEventListener("change", async (e) => {
  const input = e.target.closest("[data-upload-action]");
  if (!input) return;
  const file = input.files[0];
  if (!file) return;
  const id = Number(input.dataset.id);
  let label = input.dataset.label || "";
  if (!label) {
    const result = await openDialog({
      title: `Label for ${file.name}`,
      inputLabel: "Document label (e.g. Boarding Pass, GST Invoice)",
      showInput: true,
      requireInput: false,
      confirmText: "Upload",
    });
    if (!result.confirmed) { input.value = ""; return; }
    label = result.value || "supporting";
  }
  const form = new FormData();
  form.append("file", file);
  form.append("label", label);
  const res = await apiFetch(`/claims/${id}/attachments`, { method: "POST", body: form });
  input.value = "";
  if (!res) return;
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Could not upload file."), "error");
  notify(`Attached ${data.filename} (${label}) to claim #${id}.`, "ok");
  await loadClaims();
});

/* Render Employee Claims List */
function renderClaim(c) {
  const id = Number(c.id);
  const isReviewerOrAdmin = state.user && (state.user.role === "reviewer" || state.user.role === "admin");
  const isOwner = state.user && state.user.id === c.user_id;
  const isAdmin = state.user && state.user.role === "admin";
  const canReview = !c.is_closed && isReviewerOrAdmin && !isOwner && (isAdmin || c.status === "pending");
  const canDelete = !c.is_closed && (isAdmin || isOwner);
  const canFollowup = !c.is_closed && isOwner && c.status === "rejected";
  const canClose = !c.is_closed && isAdmin && !isOwner && c.status !== "pending";
  const canRequestInfo = !c.is_closed && isReviewerOrAdmin;

  const aiMap = {
    verified: ["badge-ai-verified", "AI verified"],
    mismatch: ["badge-ai-mismatch", "AI mismatch"],
    stale: ["badge-ai-stale", "AI stale"],
  };
  const [aiCls, aiText] = aiMap[c.last_verified_status] || ["badge-ai-none", "Not verified"];

  const checksBlock = (c.policy_checks?.length || c.verification_report?.length)
    ? `<div class="block"><div class="block-label">Policy &amp; match checks</div><div class="chips">
        ${(c.policy_checks || []).map(ch => {
          const cls = ch.status === "passed" ? "chip-done" : ch.status === "failed" ? "chip-fail" : "chip-missing";
          const mark = ch.status === "passed" ? "✓" : ch.status === "failed" ? "✗" : "•";
          return `<span class="chip ${cls}" title="${esc(ch.detail)}">${mark} ${esc(ch.detail)}</span>`;
        }).join("")}
        ${(c.verification_report || []).map(r => {
          const cls = r.status === "matched" ? "chip-done" : r.status === "mismatch" ? "chip-fail" : "";
          const mark = r.status === "matched" ? "✓" : r.status === "mismatch" ? "✗" : "•";
          return `<span class="chip ${cls}" title="${esc(r.detail)}">${mark} ${fmtLabel(r.field)}: ${esc(r.status)}</span>`;
        }).join("")}
      </div></div>`
    : "";

  const detailsEntries = Object.entries(c.details || {});
  const details = detailsEntries.length
    ? `<div class="block"><div class="block-label">Details</div><div class="chips">${detailsEntries.map(([k, v]) => `<span class="chip">${fmtLabel(k)}: <strong>${esc(v)}</strong></span>`).join("")}</div></div>`
    : "";

  const reqItems = c.requested_items?.length
    ? `<div class="block"><div class="block-label">Requested by reviewer</div><div class="chips">
        ${c.requested_items.map(r => {
          if (r.fulfilled) return `<span class="chip chip-done">✓ ${esc(r.label)}</span>`;
          if (!c.is_closed && (isOwner || isAdmin)) {
            const acceptAttr = r.accepted_types?.length
              ? r.accepted_types.map(t => t === "jpeg" ? ".jpg,.jpeg" : `.${t}`).join(",")
              : ".pdf,.png,.jpg,.jpeg";
            const typeHint = r.accepted_types?.length ? ` (${r.accepted_types.map(t => t.toUpperCase()).join("/")})` : "";
            return r.kind === "file"
              ? `<label class="chip chip-missing">Upload ${esc(r.label)}${typeHint}<input type="file" accept="${acceptAttr}" class="visually-hidden" data-upload-action="req" data-id="${id}" data-label="${esc(r.label)}" /></label>`
              : `<button type="button" class="chip chip-missing" data-action="fill-text-req" data-id="${id}" data-label="${esc(r.label)}">Fill ${esc(r.label)}</button>`;
          }
          return `<span class="chip chip-missing">${esc(r.label)} (${esc(r.kind)})</span>`;
        }).join("")}
      </div></div>`
    : "";

  const missing = c.missing_fields?.length
    ? `<div class="block"><div class="block-label">Missing fields</div><div class="chips">
        ${c.missing_fields.map(f => {
          const editable = f !== "signature" && !c.is_closed && (isOwner || isAdmin);
          return editable
            ? `<button type="button" class="chip chip-missing" data-action="fill-missing" data-id="${id}" data-field="${esc(f)}">Add ${fmtLabel(f)}</button>`
            : `<span class="chip chip-missing">${fmtLabel(f)}</span>`;
        }).join("")}
        ${!c.is_closed && isOwner ? `<button type="button" class="btn-secondary btn-sm" data-action="proceed" data-id="${id}">Proceed without proof</button>` : ""}
      </div></div>`
    : "";

  const attachments = c.attachments?.length
    ? `<div class="block"><div class="block-label">Attachments (${c.attachments.length})</div><div class="chips">${c.attachments.map(a => `<button type="button" class="chip chip-action" data-action="view-att" data-id="${id}" data-att-id="${Number(a.id)}"><strong>${esc(a.label || "file")}:</strong> ${esc(a.filename)}</button>`).join("")}</div></div>`
    : "";

  const reviewNote = c.review_note
    ? `<div class="callout"><strong>Review note:</strong> ${esc(c.review_note)}${c.reviewed_by ? ` (${esc(c.reviewed_by_email || `user #${Number(c.reviewed_by)}`)})` : ""}</div>`
    : "";

  const warnings = c.review_warnings?.length
    ? `<div class="callout callout-warn">${c.review_warnings.map(w => `<div><strong>Flag:</strong> ${esc(w)}</div>`).join("")}</div>`
    : "";

  return `
    <article class="claim-card">
      <div class="claim-head">
        <div class="claim-identity">
          <div class="claim-title-row">
            <h3 class="claim-title">${esc(c.title)}</h3>
            ${c.claim_number ? `<span class="badge badge-id">${esc(c.claim_number)}</span>` : ""}
            <span class="badge badge-${esc(c.status)}">${esc(c.status)}</span>
            <span class="badge ${aiCls}">${aiText}</span>
            ${c.is_closed ? `<span class="badge badge-closed">Closed</span>` : ""}
          </div>
          <p class="claim-meta">${esc(c.category)} &middot; ${esc(c.expense_date)} &middot; Claim #${id}</p>
        </div>
        <div class="claim-amount-block">
          <div class="claim-amount">${fmtMoney(c.currency, c.amount)}</div>
          <div class="claim-amount-sub">Claimed amount</div>
        </div>
      </div>

      ${checksBlock}
      ${details}
      ${reqItems}
      ${missing}
      ${attachments}
      ${reviewNote}
      ${warnings}

      <div class="claim-actions">
        <div class="btn-group">
          ${c.attachments?.length ? `<button type="button" class="btn-secondary btn-sm" data-action="verify" data-id="${id}">Verify proof</button>` : ""}
          ${canDelete ? `<label class="btn btn-secondary btn-sm">Attach file<input type="file" accept=".pdf,.png,.jpg,.jpeg" class="visually-hidden" data-upload-action="attach" data-id="${id}" /></label>` : ""}
          <button type="button" class="btn-secondary btn-sm" data-action="audit" data-id="${id}">Audit trail</button>
          ${canRequestInfo ? `<button type="button" class="btn-secondary btn-sm" data-action="toggle-req-form" data-id="${id}">Request proof</button>` : ""}
        </div>
        <div class="btn-group">
          ${canFollowup ? `<button type="button" class="btn-primary btn-sm" data-action="followup" data-id="${id}">Follow up</button>` : ""}
          ${canReview ? `<button type="button" class="btn-approve btn-sm" data-action="approve" data-id="${id}">Approve</button>` : ""}
          ${canReview ? `<button type="button" class="btn-danger btn-sm" data-action="reject" data-id="${id}">Reject</button>` : ""}
          ${canClose ? `<button type="button" class="btn-dark btn-sm" data-action="close" data-id="${id}">Close</button>` : ""}
          ${canDelete ? `<button type="button" class="btn-danger btn-sm" data-action="delete" data-id="${id}">Delete</button>` : ""}
        </div>
      </div>

      <div id="req-form-${id}" class="subpanel hidden">
        <div class="block-label">Request additional fields or proofs</div>
        <div id="req-rows-${id}"></div>
        <div class="btn-group" style="margin-top:0.45rem;">
          <button type="button" class="btn-secondary btn-sm" data-action="add-req-row" data-id="${id}">+ Add row</button>
          <button type="button" class="btn-primary btn-sm" data-action="submit-req" data-id="${id}">Send request</button>
        </div>
      </div>
      <div id="audit-${id}" class="subpanel hidden"></div>
    </article>
  `;
}

function renderClaimsList() {
  let filtered = state.claims;
  if (state.filter === "pending") filtered = state.claims.filter(c => c.status === "pending" && !c.is_closed);
  else if (state.filter === "attention") filtered = state.claims.filter(needsAttention);
  else if (state.filter === "approved") filtered = state.claims.filter(c => c.status === "approved");

  $("claims-list").innerHTML = filtered.length
    ? filtered.map(renderClaim).join("")
    : `<div class="empty-state"><strong>No claims in this view</strong>${state.filter === "all" ? "Upload a receipt above to submit your first expense claim." : "Try switching the filter above."}</div>`;
}

/* Reviewer Pending Queue (Side-by-side) */
function renderReviewQueue() {
  const pending = state.claims.filter(c => c.status === "pending" && !c.is_closed);
  $("queue-count").textContent = pending.length;

  if (!pending.length) {
    $("review-queue-list").innerHTML = `<div class="empty-state" style="border:none;"><strong>All caught up</strong>No pending claims waiting for review.</div>`;
    $("review-detail-pane").innerHTML = `<div class="empty-state" style="border:none;"><strong>No pending claims</strong>New submissions will appear here automatically.</div>`;
    state.selectedReviewId = null;
    return;
  }

  if (!pending.some(c => c.id === state.selectedReviewId)) {
    state.selectedReviewId = pending[0].id;
  }

  $("review-queue-list").innerHTML = pending.map(c => {
    const flags = (c.review_warnings?.length || 0) + (c.policy_checks?.filter(p => p.status === "failed").length || 0);
    return `
      <button type="button" class="queue-item" role="option" data-queue-id="${c.id}" aria-selected="${String(c.id === state.selectedReviewId)}">
        <div class="queue-item-top">
          <span>${esc(c.title)}</span>
          <span class="queue-item-amount">${fmtMoney(c.currency, c.amount)}</span>
        </div>
        <div class="queue-item-meta">
          #${c.id} · ${esc(c.category)} · ${esc(c.expense_date)}
          ${flags ? ` · <span class="badge badge-rejected">${flags} flag${flags > 1 ? "s" : ""}</span>` : ""}
        </div>
      </button>
    `;
  }).join("");

  const active = pending.find(c => c.id === state.selectedReviewId);
  if (active) renderReviewDetail(active);
}

$("review-queue-list").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-queue-id]");
  if (!btn) return;
  state.selectedReviewId = Number(btn.dataset.queueId);
  renderReviewQueue();
});

async function loadReceiptPreview(claimId, attId, contentType) {
  const slot = $("receipt-preview-slot");
  if (!slot) return;
  slot.innerHTML = `<div class="loading-state" style="border:none;">Loading receipt preview…</div>`;
  const res = await apiFetch(`/claims/${claimId}/attachments/${attId}/file`);
  if (!res) return;
  if (!res.ok) {
    slot.innerHTML = `<div class="empty-state" style="border:none;"><strong>Could not load preview</strong>Try opening the file directly.</div>`;
    return;
  }
  const blob = await res.blob();
  if (state.previewBlobUrl) URL.revokeObjectURL(state.previewBlobUrl);
  state.previewBlobUrl = URL.createObjectURL(blob);
  const ctype = contentType || blob.type || "";
  if (ctype.includes("pdf")) {
    slot.innerHTML = `<iframe src="${state.previewBlobUrl}" title="Receipt PDF preview"></iframe>`;
  } else {
    slot.innerHTML = `<img src="${state.previewBlobUrl}" alt="Receipt image preview" />`;
  }
}

function renderReviewDetail(c) {
  const id = Number(c.id);
  const isOwner = state.user && state.user.id === c.user_id;
  const firstAtt = c.attachments?.[0];

  const reportRows = (c.verification_report?.length)
    ? c.verification_report.map(r => {
      const cls = r.status === "matched" ? "row-matched" : r.status === "mismatch" ? "row-mismatch" : "";
      return `<tr class="${cls}">
        <td><strong>${fmtLabel(r.field)}</strong></td>
        <td>${esc(r.claimed)}</td>
        <td>${esc(r.proof)}</td>
        <td>${esc(r.status)}</td>
      </tr>`;
    }).join("")
    : `
      <tr><td><strong>Amount</strong></td><td>${fmtMoney(c.currency, c.amount)}</td><td>—</td><td>Run verify</td></tr>
      <tr><td><strong>Currency</strong></td><td>${esc(c.currency)}</td><td>—</td><td>Run verify</td></tr>
      <tr><td><strong>Expense date</strong></td><td>${esc(c.expense_date)}</td><td>—</td><td>Run verify</td></tr>
      <tr><td><strong>Reference #</strong></td><td>${esc(c.claim_number || "—")}</td><td>—</td><td>Run verify</td></tr>
    `;

  const policyRows = (c.policy_checks || []).map(p => {
    const cls = p.status === "passed" ? "chip-done" : p.status === "failed" ? "chip-fail" : "chip-missing";
    const mark = p.status === "passed" ? "✓" : p.status === "failed" ? "✗" : "•";
    return `<span class="chip ${cls}">${mark} ${esc(p.detail)}</span>`;
  }).join("");

  const warnings = c.review_warnings?.length
    ? `<div class="callout callout-warn">${c.review_warnings.map(w => `<div><strong>Flag:</strong> ${esc(w)}</div>`).join("")}</div>`
    : "";

  const attButtons = (c.attachments || []).map(a =>
    `<button type="button" class="btn-secondary btn-sm" data-action="preview-att" data-id="${id}" data-att-id="${Number(a.id)}" data-ctype="${esc(a.content_type)}">${esc(a.label || a.filename)}</button>`
  ).join("");

  $("review-detail-pane").innerHTML = `
    <div class="panel-header">
      <div>
        <h2 class="panel-title">${esc(c.title)} <span class="badge badge-id">#${id}</span></h2>
        <div class="field-hint">${esc(c.category)} · ${esc(c.expense_date)} · Claimed ${fmtMoney(c.currency, c.amount)}</div>
      </div>
      <div class="btn-group">
        ${c.attachments?.length ? `<button type="button" class="btn-secondary btn-sm" data-action="verify" data-id="${id}">Verify proof</button>` : ""}
        ${!isOwner ? `<button type="button" class="btn-approve btn-sm" data-action="approve" data-id="${id}">Approve</button>` : `<span class="badge badge-ai-none">Own claim</span>`}
        ${!isOwner ? `<button type="button" class="btn-danger btn-sm" data-action="reject" data-id="${id}">Reject</button>` : ""}
        <button type="button" class="btn-secondary btn-sm" data-action="toggle-req-form" data-id="${id}">Request proof</button>
      </div>
    </div>

    <div class="review-detail-body">
      <div class="receipt-preview-box">
        <div class="receipt-preview-bar">
          <div class="btn-group">${attButtons || `<span class="field-hint">No attachments uploaded</span>`}</div>
          ${firstAtt ? `<button type="button" class="btn-secondary btn-sm" data-action="view-att" data-id="${id}" data-att-id="${Number(firstAtt.id)}">Open full file</button>` : ""}
        </div>
        <div id="receipt-preview-slot">
          ${firstAtt ? "" : `<div class="empty-state" style="border:none;"><strong>No receipt attached</strong>Ask the employee to upload proof before approving.</div>`}
        </div>
      </div>

      <div>
        <div class="block-label">Claimed vs extracted values</div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Field</th><th>Claimed</th><th>Extracted</th><th>Status</th></tr></thead>
            <tbody>${reportRows}</tbody>
          </table>
        </div>

        <div class="block">
          <div class="block-label">Policy checks</div>
          <div class="chips">${policyRows}</div>
        </div>

        ${warnings}

        <div id="req-form-${id}" class="subpanel hidden">
          <div class="block-label">Request additional fields or proofs</div>
          <div id="req-rows-${id}"></div>
          <div class="btn-group" style="margin-top:0.45rem;">
            <button type="button" class="btn-secondary btn-sm" data-action="add-req-row" data-id="${id}">+ Add row</button>
            <button type="button" class="btn-primary btn-sm" data-action="submit-req" data-id="${id}">Send request</button>
          </div>
        </div>
      </div>
    </div>
  `;

  if (firstAtt) loadReceiptPreview(id, Number(firstAtt.id), firstAtt.content_type);
}

/* Admin Console */
async function loadAdminConsole() {
  $("admin-users-container").innerHTML = `<div class="loading-state">Loading users…</div>`;
  $("admin-limits-container").innerHTML = `<div class="loading-state">Loading limits…</div>`;
  $("admin-audit-container").innerHTML = `<div class="loading-state">Loading audit history…</div>`;

  const [uRes, lRes, aRes] = await Promise.all([
    apiFetch("/admin/users"),
    apiFetch("/admin/limits"),
    apiFetch("/admin/audit"),
  ]);
  if (!uRes || !lRes || !aRes) return;

  if (uRes.ok) {
    const users = await uRes.json();
    $("admin-users-container").innerHTML = users.length
      ? `<table class="data-table">
          <thead><tr><th>ID</th><th>Email</th><th>Role</th><th>Action</th></tr></thead>
          <tbody>
            ${users.map(u => `
              <tr>
                <td>#${Number(u.id)}</td>
                <td>${esc(u.email)}</td>
                <td>
                  <select class="table-input" data-user-role="${Number(u.id)}" aria-label="Role for ${esc(u.email)}">
                    <option value="employee" ${u.role === "employee" ? "selected" : ""}>employee</option>
                    <option value="reviewer" ${u.role === "reviewer" ? "selected" : ""}>reviewer</option>
                    <option value="admin" ${u.role === "admin" ? "selected" : ""}>admin</option>
                  </select>
                </td>
                <td><button type="button" class="btn-secondary btn-sm" data-save-role="${Number(u.id)}">Save</button></td>
              </tr>
            `).join("")}
          </tbody>
        </table>`
      : `<div class="empty-state">No users found.</div>`;
  } else {
    $("admin-users-container").innerHTML = `<div class="callout callout-warn">Could not load users.</div>`;
  }

  if (lRes.ok) {
    const limits = await lRes.json();
    $("admin-limits-container").innerHTML = `<table class="data-table">
      <thead><tr><th>Category</th><th>Max Amount (INR)</th><th>Deadline (Days)</th><th>Action</th></tr></thead>
      <tbody>
        ${limits.map(l => `
          <tr>
            <td><strong>${esc(l.category)}</strong></td>
            <td><input type="number" step="0.01" min="1" class="table-input" data-limit-amt="${esc(l.category)}" value="${esc(l.max_amount_inr)}" aria-label="Max INR for ${esc(l.category)}" /></td>
            <td><input type="number" min="1" max="365" class="table-input" data-limit-days="${esc(l.category)}" value="${Number(l.submission_deadline_days)}" aria-label="Deadline days for ${esc(l.category)}" /></td>
            <td><button type="button" class="btn-secondary btn-sm" data-save-limit="${esc(l.category)}">Save</button></td>
          </tr>
        `).join("")}
      </tbody>
    </table>`;
  } else {
    $("admin-limits-container").innerHTML = `<div class="callout callout-warn">Could not load limits.</div>`;
  }

  if (aRes.ok) {
    const logs = await aRes.json();
    $("admin-audit-container").innerHTML = logs.length
      ? `<table class="data-table">
          <thead><tr><th>Time</th><th>Claim</th><th>Action</th><th>Actor</th><th>Note</th></tr></thead>
          <tbody>
            ${logs.map(l => `
              <tr>
                <td>${esc(new Date(l.created_at).toLocaleString("en-IN"))}</td>
                <td>#${Number(l.claim_id)}</td>
                <td><strong>${fmtLabel(l.action)}</strong></td>
                <td>${esc(l.actor_email || `user #${Number(l.actor_id)}`)}</td>
                <td>${esc(l.note || "—")}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>`
      : `<div class="empty-state">No audit logs recorded yet.</div>`;
  } else {
    $("admin-audit-container").innerHTML = `<div class="callout callout-warn">Could not load audit history.</div>`;
  }
}

$("admin-users-container").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-save-role]");
  if (!btn) return;
  const userId = Number(btn.dataset.saveRole);
  const role = document.querySelector(`[data-user-role="${userId}"]`).value;
  btn.disabled = true;
  btn.textContent = "Saving…";
  try {
    const res = await apiFetch(`/admin/users/${userId}/role`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role }),
    });
    if (!res) return;
    const data = await res.json();
    if (!res.ok) return notify(extractError(data, "Could not update role."), "error");
    notify(`Updated user #${userId} to ${role}.`, "ok");
  } finally {
    btn.disabled = false;
    btn.textContent = "Save";
  }
});

$("admin-limits-container").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-save-limit]");
  if (!btn) return;
  const cat = btn.dataset.saveLimit;
  const max_amount_inr = document.querySelector(`[data-limit-amt="${cat}"]`).value;
  const submission_deadline_days = Number(document.querySelector(`[data-limit-days="${cat}"]`).value);
  btn.disabled = true;
  btn.textContent = "Saving…";
  try {
    const res = await apiFetch(`/admin/limits/${encodeURIComponent(cat)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_amount_inr, submission_deadline_days }),
    });
    if (!res) return;
    const data = await res.json();
    if (!res.ok) return notify(extractError(data, "Could not update limit."), "error");
    notify(`Updated ${cat} policy limit.`, "ok");
    await loadClaims();
  } finally {
    btn.disabled = false;
    btn.textContent = "Save";
  }
});

$("admin-refresh-audit-btn").addEventListener("click", loadAdminConsole);

/* Load Claims */
async function loadClaims() {
  $("claims-list").innerHTML = `<div class="loading-state">Loading claims…</div>`;
  const res = await apiFetch("/claims");
  if (!res) return;
  if (!res.ok) {
    setAppError("Could not load claims. Please refresh and try again.");
    $("claims-list").innerHTML = `<div class="empty-state"><strong>Failed to load claims</strong>Please try again shortly.</div>`;
    return;
  }
  setAppError("");
  state.claims = await res.json();
  updateSummaryCounts();
  renderClaimsList();
  if (state.view === "reviewer") renderReviewQueue();
}

updateUI();
