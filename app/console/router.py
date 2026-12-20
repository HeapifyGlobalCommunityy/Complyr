"""FastAPI router serving the self-contained Complyr Console HTML shell.

The HTML shell contains zero tenant data, zero secrets, and zero external CDN
dependencies. All data requests are issued client-side using the user's
Bearer API key stored strictly in ``sessionStorage``.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["Console"])

_CONSOLE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Complyr Console — NBFC Compliance OS</title>
  <style>
    :root {
      --bg: #0f172a; --card: #1e293b; --muted: #94a3b8;
      --text: #f8fafc; --accent: #38bdf8; --ok: #22c55e;
      --warn: #f59e0b; --danger: #ef4444; --border: #334155;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg); color: var(--text); padding-bottom: 72px;
    }
    header {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; padding: 14px 18px; border-bottom: 1px solid var(--border);
      background: #0b1220; position: sticky; top: 0; z-index: 10;
    }
    header h1 { font-size: 1.05rem; margin: 0; letter-spacing: 0.02em; }
    .auth-bar { display: flex; gap: 8px; flex-wrap: wrap; }
    input[type="password"], input[type="text"] {
      background: var(--card); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 8px 10px; min-width: 220px; font-size: 0.9rem;
    }
    button {
      background: var(--accent); color: #0b1220; border: 0; border-radius: 8px;
      padding: 8px 14px; font-weight: 600; cursor: pointer; font-size: 0.9rem;
    }
    button.secondary { background: var(--card); color: var(--text); border: 1px solid var(--border); }
    button.approve { background: var(--ok); color: #052e16; min-height: 44px; min-width: 120px; }
    button.reject { background: var(--danger); color: #fff; min-height: 44px; min-width: 100px; }
    nav {
      display: flex; gap: 6px; padding: 10px 18px; overflow-x: auto;
      border-bottom: 1px solid var(--border);
    }
    nav button.active { background: var(--accent); color: #0b1220; }
    main { max-width: 1080px; margin: 0 auto; padding: 18px; }
    .panel { display: none; }
    .card pre { white-space: pre-wrap; overflow-wrap: anywhere; }
    #panel-atlas label { display: block; margin: 8px 0; }
    #atlasMappings input:not([type="checkbox"]), #atlasMappings textarea {
      display: block; width: 100%; min-width: 0; max-width: 100%; padding: 8px;
      background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 6px;
    }
    .panel.active { display: block; }
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 12px; padding: 14px 16px; margin-bottom: 12px;
    }
    .row { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; }
    .muted { color: var(--muted); font-size: 0.85rem; }
    .badge {
      display: inline-block; padding: 2px 8px; border-radius: 999px;
      font-size: 0.75rem; font-weight: 700; background: var(--border);
    }
    .badge.CRITICAL, .badge.HIGH { background: var(--danger); color: #fff; }
    .badge.MEDIUM { background: var(--warn); color: #0b1220; }
    .badge.LOW, .badge.VERIFIED { background: var(--ok); color: #052e16; }
    #status { padding: 8px 18px; font-size: 0.85rem; color: var(--muted); }
    @media (max-width: 640px) {
      nav {
        position: fixed; bottom: 0; left: 0; right: 0; background: #0b1220;
        border-top: 1px solid var(--border); border-bottom: 0; z-index: 20;
        justify-content: space-around;
      }
      nav button { padding: 10px 8px; font-size: 0.78rem; }
    }
  </style>
</head>
<body>
  <header>
    <h1>Complyr Console</h1>
    <div class="auth-bar">
      <input id="apiKeyInput" type="password" placeholder="Paste tenant API key" autocomplete="off" />
      <button id="saveKeyBtn" type="button">Connect</button>
      <button id="clearKeyBtn" type="button" class="secondary">Clear</button>
    </div>
  </header>

  <nav id="tabs">
    <button type="button" data-tab="radar" class="active">Radar</button>
    <button type="button" data-tab="approvals" class="secondary">Approvals</button>
    <button type="button" data-tab="exports" class="secondary">Exports</button>
    <button type="button" data-tab="kyc" class="secondary">KYC / AML</button>
    <button type="button" data-tab="vendors" class="secondary">Vendors</button>
    <button type="button" data-tab="atlas" class="secondary">Atlas Intake</button>
  </nav>

  <div id="status">Enter an API key (kept only in sessionStorage) to load tenant data.</div>

  <main>
    <section id="panel-atlas" class="panel">
      <h2>Atlas Intake</h2>
      <p class="muted">Upload internal compliance documents, not borrower records. Every proposal needs explicit human review.
        Scores are heuristic, not verification. OCR is local; semantic vision and external connectors are not enabled.</p>
      <label>Document <input id="atlasFile" type="file" accept=".csv,.xlsx,.pdf,.txt,.png,.jpg,.jpeg" /></label>
      <label>Source type <select id="atlasSourceKind">
        <option value="risk_register">Risk register</option><option value="sop">SOP</option>
        <option value="policy">Policy</option><option value="vendor_contract">Vendor contract</option>
        <option value="los_export">LOS export</option><option value="lms_export">LMS export</option>
        <option value="product_document">Product document</option><option value="consent_screen">Consent screen</option>
        <option value="system_screenshot">System screenshot</option>
      </select></label>
      <button id="atlasUploadBtn" type="button">Upload for parsing</button>
      <button id="atlasRefreshBtn" type="button" class="secondary">Refresh</button>
      <label>Reviewer name (self-declared; API-key identity is logged)
        <input id="atlasReviewer" type="text" maxlength="200" /></label>
      <div id="atlasImports"></div>
      <div id="atlasMappings"></div>
    </section>
    <section id="panel-radar" class="panel active">
      <div class="row">
        <h2>Regulatory Radar</h2>
        <button id="triggerCrawlBtn" type="button">Trigger Crawl</button>
      </div>
      <div id="radarList"></div>
    </section>

    <section id="panel-approvals" class="panel">
      <h2>Mobile Approvals</h2>
      <p class="muted">Human-in-the-loop gate: every approval requires explicit confirmation.</p>
      <div id="approvalsList"></div>
    </section>

    <section id="panel-exports" class="panel">
      <div class="row">
        <h2>Evidence Exports</h2>
        <button id="refreshExportsBtn" type="button" class="secondary">Refresh</button>
      </div>
      <div id="exportsList"></div>
    </section>

    <section id="panel-kyc" class="panel">
      <h2>KYC / V-CIP / AML Scenarios</h2>
      <div id="kycList"></div>
    </section>

    <section id="panel-vendors" class="panel">
      <div class="row">
        <h2>Continuous Vendor Risk</h2>
        <button id="alertsOnlyBtn" type="button" class="secondary">Alerts Only</button>
      </div>
      <div id="vendorsList"></div>
    </section>
  </main>

  <script>
    (function () {
      const KEY_STORE = "complyr_console_api_key";
      const statusEl = document.getElementById("status");
      const keyInput = document.getElementById("apiKeyInput");

      function getKey() { return sessionStorage.getItem(KEY_STORE) || ""; }
      function setStatus(msg) { statusEl.textContent = msg; }

      function el(tag, props, text) {
        const node = document.createElement(tag);
        if (props) Object.keys(props).forEach(k => node.setAttribute(k, props[k]));
        if (text !== undefined && text !== null) node.textContent = String(text);
        return node;
      }

      async function api(method, path, body) {
        const key = getKey();
        if (!key) throw new Error("Connect with a valid API key first.");
        const res = await fetch(path, {
          method,
          headers: Object.assign(
            { "Authorization": "Bearer " + key, "Accept": "application/json" },
            body ? { "Content-Type": "application/json" } : {}
          ),
          body: body ? JSON.stringify(body) : undefined,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error((data.detail || (data.error && data.error.message)) || ("HTTP " + res.status));
        return data;
      }

      async function loadTab(tab) {
        try {
          if (tab === "radar") {
            const rows = await api("GET", "/v1/regulations/sources");
            const box = document.getElementById("radarList");
            box.replaceChildren();
            (Array.isArray(rows) ? rows : rows.sources || []).forEach(s => {
              const card = el("div", { class: "card" });
              card.appendChild(el("strong", null, s.name || s.id));
              card.appendChild(el("div", { class: "muted" }, (s.regulator || "") + " • " + (s.category || "")));
              box.appendChild(card);
            });
          } else if (tab === "approvals") {
            const rows = await api("GET", "/v1/compliance/remediate");
            const box = document.getElementById("approvalsList");
            box.replaceChildren();
            (Array.isArray(rows) ? rows : rows.plans || []).forEach(p => {
              const card = el("div", { class: "card" });
              const row = el("div", { class: "row" });
              const info = el("div");
              info.appendChild(el("strong", null, p.plan_id || p.id || "Plan"));
              info.appendChild(el("div", { class: "muted" }, p.status || ""));
              row.appendChild(info);
              const btn = el("button", { class: "approve", type: "button" }, "Approve");
              btn.addEventListener("click", async () => {
                if (!window.confirm("Approve remediation plan " + (p.plan_id || p.id) + "?")) return;
                await api("POST", "/v1/compliance/remediate/" + encodeURIComponent(p.plan_id || p.id) + "/approve", { decision: "APPROVED" });
                setStatus("Approved " + (p.plan_id || p.id));
                loadTab("approvals");
              });
              row.appendChild(btn);
              card.appendChild(row);
              box.appendChild(card);
            });
          } else if (tab === "exports") {
            const rows = await api("GET", "/v1/exports");
            const box = document.getElementById("exportsList");
            box.replaceChildren();
            (Array.isArray(rows) ? rows : rows.exports || []).forEach(x => {
              const card = el("div", { class: "card" });
              card.appendChild(el("strong", null, x.export_id || x.id));
              card.appendChild(el("div", { class: "muted" }, x.bundle_sha256 || ""));
              box.appendChild(card);
            });
          } else if (tab === "kyc") {
            const rows = await api("GET", "/v1/kyc/aml/scenarios");
            const box = document.getElementById("kycList");
            box.replaceChildren();
            (Array.isArray(rows) ? rows : rows.scenarios || []).forEach(s => {
              const card = el("div", { class: "card" });
              card.appendChild(el("strong", null, s.code || s.id));
              card.appendChild(el("div", { class: "muted" }, s.description || s.name || ""));
              box.appendChild(card);
            });
          } else if (tab === "vendors") {
            await loadVendors(false);
          } else if (tab === "atlas") {
            await loadAtlas();
          }
          setStatus("Loaded " + tab + ".");
        } catch (err) {
          setStatus("Error: " + err.message);
        }
      }

      async function loadAtlas() {
        const rows = await api("GET", "/v1/atlas/imports");
        const box = document.getElementById("atlasImports");
        box.replaceChildren();
        (rows.imports || []).forEach(item => {
          const card = el("div", { class: "card" });
          card.appendChild(el("strong", null, item.filename + " - " + item.status));
          const progress = item.review_progress || {};
          card.appendChild(el("p", { class: "muted" }, "Mappings: " + (progress.total || 0) +
            " | pending " + (progress.pending || 0) + " | approved " + (progress.approved || 0) +
            " | rejected " + (progress.rejected || 0) + (progress.complete ? " | REVIEW COMPLETE" : "")));
          if (item.error) card.appendChild(el("p", null, item.error));
          const open = el("button", { type: "button", class: "secondary" }, "Review mappings");
          open.addEventListener("click", () => showAtlasMappings(item.import_id).catch(e => setStatus(e.message)));
          card.appendChild(open); box.appendChild(card);
          const graph = el("button", { type: "button", class: "secondary" }, "View approved graph");
          graph.addEventListener("click", async () => {
            try {
              const result = await api("GET", "/v1/atlas/imports/" + encodeURIComponent(item.import_id) + "/graph");
              const box = document.getElementById("atlasMappings");
              box.replaceChildren(el("p", null, "Showing " + result.nodes.length + " of " + result.total_nodes +
                " approved nodes; edges are limited to this page. API supports limit/offset pagination."),
                el("pre", null, JSON.stringify(result, null, 2)));
            } catch (e) { setStatus(e.message); }
          });
          card.appendChild(graph);
          if (progress.complete) {
            const pack = el("button", { type: "button", class: "secondary" }, "Download validation evidence JSON");
            pack.addEventListener("click", async () => {
              try {
                const result = await api("POST", "/v1/atlas/imports/" + encodeURIComponent(item.import_id) + "/evidence-pack");
                const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }));
                const a = el("a", { href: url, download: item.import_id + "-validation.json" });
                a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
                setStatus("Evidence snapshot downloaded. It does not certify regulatory compliance.");
              } catch (e) { setStatus(e.message); }
            });
            card.appendChild(pack);
          }
          if (item.status === "FAILED") {
            const retry = el("button", { type: "button", class: "secondary" }, "Retry after fixing dependency/format issue");
            retry.addEventListener("click", async () => {
              try { await api("POST", "/v1/atlas/imports/" + encodeURIComponent(item.import_id) + "/retry"); await loadAtlas(); }
              catch (e) { setStatus(e.message); }
            });
            card.appendChild(retry);
          }
        });
      }

      async function showAtlasMappings(importId) {
        const box = document.getElementById("atlasMappings");
        box.replaceChildren();
        const selected = [];
        let offset = 0;
        const comments = el("textarea", { maxlength: "2000", "aria-label": "Atlas review comments", rows: "2" });
        comments.placeholder = "Review comments (recorded in the audit trail)";
        const count = el("p", { role: "status" }, "0 selected (maximum 100 per batch)");
        const updateCount = () => { count.textContent = selected.filter(s => s.select.checked).length + " selected (maximum 100 per batch)"; };
        box.appendChild(comments); box.appendChild(count);
        const selectAll = el("button", { type: "button", class: "secondary" }, "Select up to 100 pending mappings");
        selectAll.addEventListener("click", () => {
          let remaining = 100;
          selected.forEach(s => { s.select.checked = !s.select.disabled && remaining-- > 0; });
          updateCount();
        });
        const clearAll = el("button", { type: "button", class: "secondary" }, "Clear selection");
        clearAll.addEventListener("click", () => { selected.forEach(s => { s.select.checked = false; }); updateCount(); });
        box.appendChild(selectAll); box.appendChild(clearAll);
        let loading = false;
        async function page() {
          if (loading) return;
          loading = true; more.disabled = true;
          try {
          const rows = await api("GET", "/v1/atlas/imports/" + encodeURIComponent(importId) + "/mappings?limit=100&offset=" + offset);
          (rows.mappings || []).forEach(item => {
            const p = item.proposal;
            const card = el("div", { class: "card" });
            const select = el("input", { type: "checkbox", "aria-label": "Select mapping" });
            select.disabled = item.status !== "PENDING_REVIEW";
            select.addEventListener("change", updateCount);
            card.appendChild(select);
            card.appendChild(el("strong", null, item.status + " | confidence " + item.confidence +
              (p.high_risk ? " | HIGH RISK" : "") + (p.low_confidence ? " | LOW CONFIDENCE" : "")));
            const fields = {};
            for (const name of ["title", "description", "owner", "risk", "system", "product", "journey", "vendor",
              "policy", "data_elements", "exceptions", "evidence"]) {
              const label = el("label", null, name.replaceAll("_", " ") + " ");
              const input = el(name === "description" ? "textarea" : "input", {
                "aria-label": "Correct " + name.replaceAll("_", " "), maxlength: name === "title" ? "500" : "4000"
              });
              input.value = p.fields[name] || ""; input.disabled = select.disabled;
              fields[name] = input; label.appendChild(input); card.appendChild(label);
            }
            card.appendChild(el("pre", null, JSON.stringify({ fields: p.fields, source: p.source, warnings: p.warnings }, null, 2)));
            if (item.review) card.appendChild(el("pre", null, JSON.stringify({ recorded_review: item.review }, null, 2)));
            selected.push({ item, select, fields }); box.appendChild(card);
          });
          offset += (rows.mappings || []).length;
          more.disabled = (rows.mappings || []).length < 100;
          } catch (e) { more.disabled = false; throw e; } finally { loading = false; }
        }
        const more = el("button", { type: "button", class: "secondary" }, "Load next 100");
        more.addEventListener("click", () => page().catch(e => setStatus(e.message)));
        for (const decision of ["APPROVED", "REJECTED"]) {
          const button = el("button", { type: "button", class: decision === "APPROVED" ? "approve" : "reject" }, decision + " selected");
          button.addEventListener("click", async () => {
            try {
              button.disabled = true;
              const chosen = selected.filter(s => s.select.checked);
              const reviewer = document.getElementById("atlasReviewer").value.trim();
              if (!reviewer || !chosen.length || chosen.length > 100) throw new Error("Enter your name and select 1 to 100 mappings.");
              if (!window.confirm("I have reviewed these mappings, their source and uncertainty. Record " + decision + "?")) return;
              await api("POST", "/v1/atlas/imports/" + encodeURIComponent(importId) + "/review", {
                confirm_human_review: true, reviewer_name: reviewer, comments: comments.value,
                decisions: chosen.map(s => ({ mapping_id: s.item.mapping_id, decision,
                  corrections: Object.fromEntries(Object.entries(s.fields).filter(([key, input]) =>
                    input.value !== (s.item.proposal.fields[key] || "")).map(([key, input]) => [key, input.value])) }))
              });
              await loadAtlas(); await showAtlasMappings(importId); setStatus("Atlas review recorded.");
            } catch (e) { setStatus(e.message); } finally { button.disabled = false; }
          });
          box.appendChild(button);
        }
        box.appendChild(more);
        await page();
      }

      document.getElementById("atlasUploadBtn").addEventListener("click", async () => {
        try {
          const file = document.getElementById("atlasFile").files[0];
          if (!getKey() || !file || file.size > 10 * 1024 * 1024) throw new Error("Connect and choose a file up to 10 MiB.");
          const response = await fetch("/v1/atlas/imports?filename=" + encodeURIComponent(file.name) +
            "&source_kind=" + encodeURIComponent(document.getElementById("atlasSourceKind").value), {
            method: "POST", headers: { "Authorization": "Bearer " + getKey(), "Content-Type": "application/octet-stream" }, body: file
          });
          if (!response.ok) throw new Error("Upload failed (HTTP " + response.status + ").");
          await loadAtlas(); setStatus("Saved; refresh after the worker parses the document.");
        } catch (e) { setStatus(e.message); }
      });
      document.getElementById("atlasRefreshBtn").addEventListener("click", () => loadAtlas().catch(e => setStatus(e.message)));

      async function loadVendors(alertsOnly) {
        const rows = await api("GET", alertsOnly ? "/v1/vendors/alerts" : "/v1/vendors");
        const box = document.getElementById("vendorsList");
        box.replaceChildren();
        (Array.isArray(rows) ? rows : []).forEach(v => {
          const card = el("div", { class: "card" });
          const row = el("div", { class: "row" });
          row.appendChild(el("strong", null, v.name + " (" + v.vendor_type + ")"));
          row.appendChild(el("span", { class: "badge " + v.risk_band }, v.risk_band + " " + v.risk_score));
          card.appendChild(row);
          card.appendChild(el("div", { class: "muted" }, "Findings: " + (v.findings || []).length));
          box.appendChild(card);
        });
      }

      document.getElementById("saveKeyBtn").addEventListener("click", () => {
        const v = keyInput.value.trim();
        if (!v) return setStatus("API key cannot be empty.");
        sessionStorage.setItem(KEY_STORE, v);
        document.getElementById("atlasImports").replaceChildren();
        document.getElementById("atlasMappings").replaceChildren();
        document.getElementById("atlasReviewer").value = "";
        keyInput.value = "";
        setStatus("Connected. Loading active tab...");
        const active = document.querySelector("#tabs button.active");
        if (active) loadTab(active.dataset.tab);
      });

      document.getElementById("clearKeyBtn").addEventListener("click", () => {
        sessionStorage.removeItem(KEY_STORE);
        document.getElementById("atlasImports").replaceChildren();
        document.getElementById("atlasMappings").replaceChildren();
        document.getElementById("atlasReviewer").value = "";
        setStatus("API key cleared from session.");
      });

      document.getElementById("triggerCrawlBtn").addEventListener("click", async () => {
        try {
          await api("POST", "/crawl");
          setStatus("Crawl triggered.");
        } catch (err) { setStatus("Error: " + err.message); }
      });

      document.getElementById("refreshExportsBtn").addEventListener("click", () => loadTab("exports"));
      document.getElementById("alertsOnlyBtn").addEventListener("click", () => loadVendors(true).catch(e => setStatus("Error: " + e.message)));

      document.querySelectorAll("#tabs button").forEach(btn => {
        btn.addEventListener("click", () => {
          document.querySelectorAll("#tabs button").forEach(b => { b.classList.remove("active"); b.classList.add("secondary"); });
          document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
          btn.classList.add("active"); btn.classList.remove("secondary");
          document.getElementById("panel-" + btn.dataset.tab).classList.add("active");
          if (getKey()) loadTab(btn.dataset.tab);
        });
      });
    })();
  </script>
</body>
</html>
"""


@router.get("/console", response_class=HTMLResponse, include_in_schema=False)
def console_shell() -> HTMLResponse:
    """Serve the static Complyr Console HTML shell (no tenant data included)."""
    return HTMLResponse(content=_CONSOLE_HTML, headers={"Cache-Control": "no-store"})
