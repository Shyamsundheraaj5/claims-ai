const state = {
  user: null,
  authMode: "login",
  claims: [],
  filter: "all",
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

function extractError(data, fallback) {
  if (!data) return fallback;
  if (typeof data.detail === "string") return data.detail;
  if (data.detail?.message) return data.detail.message;
  if (Array.isArray(data.detail) && data.detail[0]?.msg) return data.detail[0].msg;
  return fallback;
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
    notify("Signed in.", "ok");
    updateUI();
  } finally {
    btn.disabled = false;
  }
});

function logout() {
  localStorage.removeItem("token");
  state.user = null;
  state.claims = [];
  notify("Signed out.");
  updateUI();
}

$("logout-btn").addEventListener("click", logout);

async function updateUI() {
  const loggedIn = !!getToken();
  $("auth-section").classList.toggle("hidden", loggedIn);
  $("app-section").classList.toggle("hidden", !loggedIn);
  $("user-info").classList.toggle("hidden", !loggedIn);
  if (!loggedIn) {
    state.user = null;
    return;
  }
  const meRes = await fetch("/me", { headers: { Authorization: `Bearer ${getToken()}` } });
  if (meRes.status === 401) return logout();
  state.user = await meRes.json();
  $("user-email").textContent = state.user.email;
  $("user-role").textContent = state.user.role;
  // Keep the claim form open for employees, collapsed by default for reviewers/admins
  $("new-claim-details").open = state.user.role === "employee";
  await loadClaims();
}

/* New Claim Form */
$("f-main-file").addEventListener("change", (e) => {
  const f = e.target.files[0];
  $("main-file-name").textContent = f ? f.name : "No main file selected";
});

$("add-custom-field-btn").addEventListener("click", () => {
  const row = document.createElement("div");
  row.className = "dynamic-row custom-field-row";
  row.innerHTML = `
    <input type="text" class="cf-key" placeholder="Field name (e.g. PNR, Patient)" aria-label="Custom field name" />
    <input type="text" class="cf-val" placeholder="Value" aria-label="Custom field value" />
    <button type="button" class="btn-danger btn-sm" data-remove-row aria-label="Remove custom field">Remove</button>
  `;
  $("custom-fields").appendChild(row);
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
  const amount = parseFloat($("f-amount").value);
  const currency = ($("f-currency").value || "INR").trim().toUpperCase();
  const category = $("f-category").value;
  const expenseDate = $("f-date").value;
  const mainFile = $("f-main-file").files[0];

  if (!title || title.length < 3 || !amount || amount <= 0 || !expenseDate) {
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
  btn.disabled = true;
  btn.textContent = "Submitting…";
  try {
    const res = await fetch("/claims", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${getToken()}`,
      },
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
      const attRes = await fetch(`/claims/${claim.id}/attachments`, {
        method: "POST",
        headers: { Authorization: `Bearer ${getToken()}` },
        body: form,
      });
      if (attRes.ok) attached++;
    }

    for (const row of document.querySelectorAll(".proof-field-row")) {
      const lbl = row.querySelector(".pf-label").value.trim() || "supporting";
      const f = row.querySelector(".pf-file").files[0];
      if (!f) continue;
      const form = new FormData();
      form.append("file", f);
      form.append("label", lbl);
      const attRes = await fetch(`/claims/${claim.id}/attachments`, {
        method: "POST",
        headers: { Authorization: `Bearer ${getToken()}` },
        body: form,
      });
      if (attRes.ok) attached++;
    }

    let verifyMsg = "";
    if (attached > 0) {
      btn.textContent = "Verifying…";
      const vRes = await fetch(`/claims/${claim.id}/verify`, {
        method: "POST",
        headers: { Authorization: `Bearer ${getToken()}` },
      });
      if (vRes.ok) {
        const verified = await vRes.json();
        verifyMsg = verified.review_warnings?.length
          ? ` (${verified.review_warnings.length} mismatch flagged)`
          : " (proof verified)";
      }
    }

    $("new-claim-form").reset();
    $("f-currency").value = "INR";
    $("main-file-name").textContent = "No main file selected";
    $("custom-fields").innerHTML = "";
    $("proof-fields").innerHTML = "";
    notify(`Claim #${claim.id} submitted${verifyMsg}.`, "ok");
    await loadClaims();
  } finally {
    btn.disabled = false;
    btn.textContent = "Submit & verify";
  }
});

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
    c.last_verified_status === "mismatch" ||
    c.last_verified_status === "stale"
  );
}

function updateSummaryCounts() {
  $("count-all").textContent = state.claims.length;
  $("count-pending").textContent = state.claims.filter(c => c.status === "pending" && !c.is_closed).length;
  $("count-attention").textContent = state.claims.filter(needsAttention).length;
  $("count-approved").textContent = state.claims.filter(c => c.status === "approved").length;
}

/* Actions on claim cards via event delegation */
async function openAuthedBlob(url) {
  const res = await fetch(url, { headers: { Authorization: `Bearer ${getToken()}` } });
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
    const res = await fetch(`/claims/${id}/verify`, {
      method: "POST",
      headers: { Authorization: `Bearer ${getToken()}` },
    });
    const data = await res.json();
    if (!res.ok) return notify(extractError(data, "Verification failed."), "error");
    if (data.review_warnings?.length) {
      notify(`Found ${data.review_warnings.length} mismatch(es) on claim #${id}.`, "error");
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
    title: isReject ? `Reject claim #${id}` : `Approve claim #${id}`,
    desc: isReject ? "A reason is required so the claimant knows what to fix." : "Add an optional note for the audit trail.",
    inputLabel: isReject ? "Rejection reason" : "Approval note (optional)",
    showInput: true,
    requireInput: isReject,
    confirmText: isReject ? "Reject claim" : "Approve claim",
    confirmClass: isReject ? "btn-danger-solid" : "btn-approve",
  });
  if (!result.confirmed) return;

  const res = await fetch(`/claims/${id}/review`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${getToken()}`,
    },
    body: JSON.stringify({ status, review_note: result.value }),
  });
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

  const res = await fetch(`/claims/${id}/followup`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${getToken()}`,
    },
    body: JSON.stringify({ note: result.value }),
  });
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Follow-up failed."), "error");
  notify(`Follow-up submitted on claim #${id}.`, "ok");
  await loadClaims();
}

async function doProceed(id) {
  const result = await openDialog({
    title: `Proceed without missing proof`,
    desc: "This waiver will be permanently recorded in the audit log.",
    inputLabel: "Reason for proceeding",
    showInput: true,
    requireInput: true,
    confirmText: "Record waiver",
  });
  if (!result.confirmed) return;

  const res = await fetch(`/claims/${id}/proceed`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${getToken()}`,
    },
    body: JSON.stringify({ reason: result.value }),
  });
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

  const res = await fetch(`/claims/${id}/close`, {
    method: "POST",
    headers: { Authorization: `Bearer ${getToken()}` },
  });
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

  const res = await fetch(`/claims/${id}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${getToken()}` },
  });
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
  const res = await fetch(`/claims/${id}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${getToken()}`,
    },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) return notify(extractError(data, "Could not update claim."), "error");
  notify(`Saved ${labelText} on claim #${id}.`, "ok");
  await loadClaims();
}

async function doToggleAudit(id) {
  const box = $(`audit-${id}`);
  if (!box.classList.contains("hidden")) {
    box.classList.add("hidden");
    return;
  }
  const res = await fetch(`/claims/${id}/audit`, {
    headers: { Authorization: `Bearer ${getToken()}` },
  });
  if (!res.ok) {
    const data = await res.json();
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
  box.classList.remove("hidden");
}

function addRequestRow(id) {
  const rows = $(`req-rows-${id}`);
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

async function doSubmitRequests(id) {
  const rows = Array.from(document.querySelectorAll(`#req-rows-${id} .req-input-row`));
  let sent = 0;
  for (const row of rows) {
    const label = row.querySelector(".rq-label").value.trim();
    const kind = row.querySelector(".rq-kind").value;
    const typeVal = row.querySelector(".rq-type").value;
    if (!label) continue;
    const accepted_types = kind === "file" && typeVal ? typeVal.split(",") : null;
    const res = await fetch(`/claims/${id}/request-info`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${getToken()}`,
      },
      body: JSON.stringify({ label, kind, accepted_types }),
    });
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

/* Delegated click & change handlers for claim list */
$("claims-list").addEventListener("click", async (e) => {
  const removeBtn = e.target.closest("[data-remove-row]");
  if (removeBtn) {
    removeBtn.parentElement.remove();
    return;
  }
  const el = e.target.closest("[data-action]");
  if (!el) return;
  const id = Number(el.dataset.id);
  switch (el.dataset.action) {
    case "verify": return doVerify(id, el);
    case "audit": return doToggleAudit(id);
    case "approve": return doReview(id, "approved");
    case "reject": return doReview(id, "rejected");
    case "followup": return doFollowup(id);
    case "proceed": return doProceed(id);
    case "close": return doClose(id);
    case "delete": return doDelete(id);
    case "view-file": return openAuthedBlob(`/claims/${id}/file`);
    case "view-att": return openAuthedBlob(`/claims/${id}/attachments/${Number(el.dataset.attId)}/file`);
    case "fill-missing": return doFillField(id, el.dataset.field, el.dataset.field.replace(/_/g, " "), false);
    case "fill-text-req": return doFillField(id, el.dataset.label, el.dataset.label, true);
    case "toggle-req-form": {
      const box = $(`req-form-${id}`);
      if (!box.classList.contains("hidden")) {
        box.classList.add("hidden");
        return;
      }
      if (!$(`req-rows-${id}`).children.length) addRequestRow(id);
      box.classList.remove("hidden");
      return;
    }
    case "add-req-row": return addRequestRow(id);
    case "submit-req": return doSubmitRequests(id);
  }
});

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
  const res = await fetch(`/claims/${id}/attachments`, {
    method: "POST",
    headers: { Authorization: `Bearer ${getToken()}` },
    body: form,
  });
  const data = await res.json();
  input.value = "";
  if (!res.ok) return notify(extractError(data, "Could not upload file."), "error");
  notify(`Attached ${data.filename} (${label}) to claim #${id}.`, "ok");
  await loadClaims();
});

function renderClaim(c) {
  const id = Number(c.id);
  const isReviewerOrAdmin = state.user && (state.user.role === "reviewer" || state.user.role === "admin");
  const isOwner = state.user && state.user.id === c.user_id;
  const isAdmin = state.user && state.user.role === "admin";
  const canReview = !c.is_closed && isReviewerOrAdmin && (isAdmin || (!isOwner && c.status === "pending"));
  const canDelete = !c.is_closed && (isAdmin || isOwner);
  const canFollowup = !c.is_closed && isOwner && c.status === "rejected";
  const canClose = !c.is_closed && isAdmin && c.status !== "pending";
  const canRequestInfo = !c.is_closed && isReviewerOrAdmin;

  const aiMap = {
    verified: ["badge-ai-verified", "AI verified"],
    mismatch: ["badge-ai-mismatch", "AI mismatch"],
    stale: ["badge-ai-stale", "AI stale"],
  };
  const [aiCls, aiText] = aiMap[c.last_verified_status] || ["badge-ai-none", "Not verified"];

  const hasExtraMetrics = c.estimated_repair_cost != null || c.indicative_net_amount != null || c.incident_date || c.submission_date;
  const extraMetrics = hasExtraMetrics
    ? `<div class="extra-metrics">
        ${c.estimated_repair_cost != null ? `<div><div class="extra-metric-label">Repair / invoice</div><div class="extra-metric-value">${fmtMoney(c.currency, c.estimated_repair_cost)}</div></div>` : ""}
        ${c.indicative_net_amount != null ? `<div><div class="extra-metric-label">Indicative net</div><div class="extra-metric-value">${fmtMoney(c.currency, c.indicative_net_amount)}</div></div>` : ""}
        ${c.incident_date ? `<div><div class="extra-metric-label">Incident date</div><div class="extra-metric-value">${esc(c.incident_date)}</div></div>` : ""}
        ${c.submission_date ? `<div><div class="extra-metric-label">Submitted date</div><div class="extra-metric-value">${esc(c.submission_date)}</div></div>` : ""}
      </div>`
    : "";

  const detailsEntries = Object.entries(c.details || {});
  const details = detailsEntries.length
    ? `<div class="block"><div class="block-label">Details</div><div class="chips">${detailsEntries.map(([k, v]) => `<span class="chip">${fmtLabel(k)}: <strong>${esc(v)}</strong></span>`).join("")}</div></div>`
    : "";

  const timeline = c.timeline?.length
    ? `<div class="block"><div class="block-label">Timeline</div><div class="chips">${c.timeline.map(t => `<span class="chip">${fmtLabel(t.event)}: <strong>${esc(t.event_date)}</strong></span>`).join("")}</div></div>`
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
    ? `<div class="callout callout-warn">${c.review_warnings.map(w => `<div><strong>Mismatch:</strong> ${esc(w)}</div>`).join("")}</div>`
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

      ${extraMetrics}
      ${details}
      ${timeline}
      ${reqItems}
      ${missing}
      ${attachments}
      ${reviewNote}
      ${warnings}

      <div class="claim-actions">
        <div class="btn-group">
          ${c.attachments?.length ? `<button type="button" class="btn-secondary btn-sm" data-action="verify" data-id="${id}">Verify proof</button>` : ""}
          ${canDelete ? `<label class="btn btn-secondary btn-sm">Attach file<input type="file" accept=".pdf,.png,.jpg,.jpeg" class="visually-hidden" data-upload-action="attach" data-id="${id}" /></label>` : ""}
          ${c.file_key && !c.attachments?.length ? `<button type="button" class="btn-secondary btn-sm" data-action="view-file" data-id="${id}">View file</button>` : ""}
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
    : `<div class="empty-state"><strong>No claims in this view</strong>${state.filter === "all" ? "Submit a claim above with your receipt or PDF proof." : "Try switching the filter above."}</div>`;
}

async function loadClaims() {
  const res = await fetch("/claims", { headers: { Authorization: `Bearer ${getToken()}` } });
  if (res.status === 401) return logout();
  state.claims = await res.json();
  updateSummaryCounts();
  renderClaimsList();
}

updateUI();
