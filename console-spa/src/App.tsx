import { useMemo, useState } from "react";

type Tab = "diff" | "graph" | "market" | "assurance";

interface ClauseTemplate {
  template_id: string;
  title: string;
  cohort: string;
  signal_type: string;
  adoption_note: string;
  clause_text: string;
  disclaimer: string;
}

interface AssuranceException {
  exception_id: string;
  reference_id: string;
  severity: string;
  status: string;
  summary: string;
}

const CHAIN_NODES: Array<{ key: string; hint: string }> = [
  { key: "OBLIGATION", hint: "Canonical RBI clause version & exact citation span." },
  { key: "APPLIES_TO", hint: "Mapped NBFC layer, product, customer type & LSP." },
  { key: "CONTROL", hint: "Operational control required to satisfy obligation." },
  { key: "EVIDENCE", hint: "Hash-verified artifact proving control execution." },
  { key: "OWNER", hint: "Accountable compliance, legal, risk, or tech owner." },
  { key: "SYSTEM", hint: "LOS, LMS, V-CIP, CIC reporting, or core lending system." },
  { key: "RISK", hint: "Residual regulatory & operational risk classification." },
  { key: "DEADLINE", hint: "Statutory effective date or remediation SLA." },
];

const SEGMENTS = ["personal_loan_dla", "credit_card", "gold_loan", "housing_finance"];

const TAB_META: Record<Tab, { label: string; title: string; sub: string }> = {
  diff: {
    label: "Semantic Diffs",
    title: "Side-by-Side Regulatory Diff",
    sub: "Grounded obligation changes with modality shifts and exact source citations.",
  },
  graph: {
    label: "Obligation Graph",
    title: "8-Hop Canonical Obligation Graph",
    sub: "Trace every clause from regulatory text to control owner, system, risk, and deadline.",
  },
  market: {
    label: "Market Standard",
    title: "Market Standard & Opt-Out Controls",
    sub: "Anonymized peer templates (k >= 10) kept visibly separate from RBI requirements.",
  },
  assurance: {
    label: "Assurance Portal",
    title: "Assurance Portal — Sampling & Exceptions",
    sub: "Read-only, time-bound external reviewer workflows for auditors, counsel, and board.",
  },
};

export default function App() {
  const [tab, setTab] = useState<Tab>("diff");
  const [selectedNode, setSelectedNode] = useState<number>(0);
  const [token, setToken] = useState<string>(() => sessionStorage.getItem("complyr_token") ?? "");
  const [apiBase, setApiBase] = useState<string>("http://127.0.0.1:8000");
  const [oidcIssuer, setOidcIssuer] = useState<string>("");
  const [clauses, setClauses] = useState<ClauseTemplate[]>([]);
  const [optOuts, setOptOuts] = useState<string[]>([]);
  const [exceptions, setExceptions] = useState<AssuranceException[]>([]);
  const [sampleResult, setSampleResult] = useState<{ sample_id: string; selected_ids: string[]; sample_sha256: string } | null>(null);
  const [status, setStatus] = useState<string>("Ready — sign in via SSO (OIDC) or connect an API key.");

  const headers = useMemo(
    () => ({
      Authorization: `Bearer ${token}`,
      Accept: "application/json",
      "Content-Type": "application/json",
    }),
    [token]
  );

  async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
    if (!token.trim()) throw new Error("Connect a tenant API key or sign in via SSO first.");
    const res = await fetch(`${apiBase.replace(/\/+$/, "")}${path}`, {
      ...init,
      headers: { ...headers, ...(init?.headers ?? {}) },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.json()) as T;
  }

  function startSsoLogin() {
    if (!oidcIssuer.startsWith("https://")) {
      setStatus("Enter an https:// OIDC issuer URL (Keycloak, Auth0, or Entra ID).");
      return;
    }
    const redirect = `${window.location.origin}/callback`;
    const url = `${oidcIssuer.replace(/\/+$/, "")}/protocol/openid-connect/auth?response_type=code&client_id=complyr-console&redirect_uri=${encodeURIComponent(redirect)}&scope=openid+profile+email`;
    setStatus(`Redirecting to OIDC SSO: ${oidcIssuer}`);
    window.location.assign(url);
  }

  async function loadMarketStandard() {
    try {
      const [cls, opt] = await Promise.all([
        apiFetch<ClauseTemplate[]>("/v1/market-standard/clauses"),
        apiFetch<{ excluded_segments: string[] }>("/v1/market-standard/opt-outs"),
      ]);
      setClauses(cls);
      setOptOuts(opt.excluded_segments);
      setStatus(`Loaded ${cls.length} peer clause templates.`);
    } catch (e) {
      setStatus(`Error: ${(e as Error).message}`);
    }
  }

  async function toggleOptOut(segment: string) {
    const excluded = !optOuts.includes(segment);
    try {
      const res = await apiFetch<{ excluded_segments: string[] }>("/v1/market-standard/opt-outs", {
        method: "PUT",
        body: JSON.stringify({ segment, excluded }),
      });
      setOptOuts(res.excluded_segments);
      setStatus(`${excluded ? "Excluded" : "Included"} segment: ${segment}`);
    } catch (e) {
      setStatus(`Error: ${(e as Error).message}`);
    }
  }

  async function loadExceptions() {
    try {
      const res = await apiFetch<{ exceptions: AssuranceException[] }>("/v1/assurance/exceptions");
      setExceptions(res.exceptions);
      setStatus(`Loaded ${res.exceptions.length} assurance exceptions.`);
    } catch (e) {
      setStatus(`Error: ${(e as Error).message}`);
    }
  }

  async function runAuditSample() {
    try {
      const res = await apiFetch<{ sample_id: string; selected_ids: string[]; sample_sha256: string }>(
        "/v1/assurance/samples",
        {
          method: "POST",
          body: JSON.stringify({
            population_ids: ["CTL-101", "CTL-102", "CTL-103", "CTL-104", "CTL-105", "CTL-106"],
            sample_size: 3,
            seed: "fy26-q4",
          }),
        }
      );
      setSampleResult(res);
      setStatus(`Generated reproducible sample ${res.sample_id}.`);
    } catch (e) {
      setStatus(`Error: ${(e as Error).message}`);
    }
  }

  const activeMeta = TAB_META[tab];

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">C</div>
          <div>
            <div className="brand-title">Complyr</div>
            <div className="brand-sub">NBFC Compliance OS</div>
          </div>
        </div>

        <nav className="nav-list" aria-label="Primary navigation">
          {(Object.keys(TAB_META) as Tab[]).map((t) => (
            <button
              key={t}
              type="button"
              className={`nav-btn ${tab === t ? "active" : ""}`}
              onClick={() => {
                setTab(t);
                if (t === "market" && token) void loadMarketStandard();
                if (t === "assurance" && token) void loadExceptions();
              }}
            >
              <span>{TAB_META[t].label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <strong>Assurance Boundary</strong>
          <div>Zero unsupported conclusions released without citation &amp; human review.</div>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <h1 className="page-title">{activeMeta.title}</h1>
            <p className="page-sub">{activeMeta.sub}</p>
          </div>
          <div className="status-pill">
            <span className={`dot ${token ? "" : "warn"}`} />
            <span>{token ? "Session Connected" : "Not Connected"}</span>
          </div>
        </header>

        <div className="auth-bar">
          <input className="input" value={apiBase} onChange={(e) => setApiBase(e.target.value)} placeholder="API Base URL" />
          <input
            className="input"
            type="password"
            value={token}
            onChange={(e) => {
              setToken(e.target.value);
              sessionStorage.setItem("complyr_token", e.target.value);
            }}
            placeholder="Bearer API key (dev fallback)"
          />
          <input className="input" value={oidcIssuer} onChange={(e) => setOidcIssuer(e.target.value)} placeholder="https://idp.example.com" />
          <button type="button" className="btn" onClick={startSsoLogin}>SSO Login (OIDC)</button>
        </div>

        <div className="kpi-grid">
          <div className="kpi-card">
            <div className="kpi-label">API Domains</div>
            <div className="kpi-value">18</div>
            <div className="kpi-meta">Fail-closed RBAC scopes</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Graph Depth</div>
            <div className="kpi-value">8-Hop</div>
            <div className="kpi-meta">Obligation → Deadline</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">k-Anonymity</div>
            <div className="kpi-value">k ≥ 10</div>
            <div className="kpi-meta">Market Standard floor</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Opt-Out Segments</div>
            <div className="kpi-value">{optOuts.length}</div>
            <div className="kpi-meta">Active tenant exclusions</div>
          </div>
        </div>

        <div style={{ marginBottom: 14, fontSize: "0.82rem", color: "#8fa3c2" }}>{status}</div>

        {tab === "diff" && (
          <section className="diff-grid">
            <article className="card">
              <div className="row">
                <h3 style={{ margin: 0 }}>Prior Clause</h3>
                <span className="badge badge-danger">MODALITY: MAY</span>
              </div>
              <div className="diff-body removed">
                LSP data storage requirements referenced general outsourcing safeguards without strict domestic residency attestation.
              </div>
              <div className="kpi-meta">Citation: <code>rbi:prior#clause-4</code></div>
            </article>

            <article className="card card-accent">
              <div className="row">
                <h3 style={{ margin: 0 }}>Updated Clause</h3>
                <span className="badge badge-ok">MODALITY: MUST (SHIFT)</span>
              </div>
              <div className="diff-body added">
                All borrower data processed by LSPs must be stored exclusively in India with evidenced security attestation.
              </div>
              <div className="kpi-meta">Citation: <code>rbi:12957#clause-2</code></div>
            </article>
          </section>
        )}

        {tab === "graph" && (
          <section className="card">
            <div className="row" style={{ marginBottom: 10 }}>
              <h3 style={{ margin: 0 }}>8-Hop Canonical Obligation Graph</h3>
              <span className="badge badge-info">Interactive Node View</span>
            </div>
            <div className="graph-wrap">
              <svg width="990" height="106" role="img" aria-label="Obligation graph chain">
                {CHAIN_NODES.map((node, idx) => {
                  const x = 12 + idx * 122;
                  const active = idx === selectedNode;
                  return (
                    <g key={node.key} onClick={() => setSelectedNode(idx)} style={{ cursor: "pointer" }}>
                      <rect
                        x={x}
                        y={24}
                        width={106}
                        height={48}
                        rx={10}
                        fill={active ? "#152a4a" : "#0a1120"}
                        stroke={active ? "#38bdf8" : "#2d406b"}
                        strokeWidth={active ? 2 : 1.2}
                      />
                      <text x={x + 53} y={52} textAnchor="middle" fill={active ? "#e0f2fe" : "#cbd5e1"} fontSize="10.5" fontWeight="600">
                        {node.key}
                      </text>
                      {idx < CHAIN_NODES.length - 1 && (
                        <line x1={x + 106} y1={48} x2={x + 122} y2={48} stroke="#475569" strokeWidth={2} />
                      )}
                    </g>
                  );
                })}
              </svg>
            </div>
            <div className="graph-detail">
              <strong style={{ color: "#e0f2fe" }}>{CHAIN_NODES[selectedNode].key}:</strong>{" "}
              {CHAIN_NODES[selectedNode].hint}
            </div>
          </section>
        )}

        {tab === "market" && (
          <section className="stack">
            <div className="card">
              <h3 style={{ margin: 0 }}>Per-Segment Benchmarking Opt-Out</h3>
              <p className="page-sub">Exclude sensitive products from anonymized peer cohorts.</p>
              <div className="chip-grid">
                {SEGMENTS.map((seg) => {
                  const excluded = optOuts.includes(seg);
                  return (
                    <label key={seg} className={`chip-toggle ${excluded ? "excluded" : ""}`}>
                      <input type="checkbox" checked={excluded} onChange={() => void toggleOptOut(seg)} />
                      <span>Exclude {seg}</span>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="stack">
              <div className="row">
                <h3 style={{ margin: 0 }}>Templated Peer Clause Library</h3>
                <span className="badge badge-warn">MARKET_PRACTICE — Not RBI Approval</span>
              </div>
              {clauses.length === 0 ? (
                <div className="card" style={{ color: "#8fa3c2" }}>
                  Connect an API key and select <strong>Market Standard</strong> to load peer clause templates.
                </div>
              ) : (
                clauses.map((c) => (
                  <article key={c.template_id} className="card">
                    <div className="row">
                      <strong>{c.title}</strong>
                      <span className="badge badge-warn">{c.signal_type}</span>
                    </div>
                    <div className="diff-body">{c.clause_text}</div>
                    <div className="kpi-meta">{c.disclaimer}</div>
                  </article>
                ))
              )}
            </div>
          </section>
        )}

        {tab === "assurance" && (
          <section className="stack">
            <div className="card">
              <div className="row">
                <div>
                  <h3 style={{ margin: 0 }}>Assurance Portal — Audit Sampling</h3>
                  <p className="page-sub">Deterministic, SHA-256 verifiable control sample generation.</p>
                </div>
                <button type="button" className="btn btn-ghost" onClick={() => void runAuditSample()}>
                  Generate Sample
                </button>
              </div>
              {sampleResult && (
                <div className="graph-detail">
                  <strong style={{ color: "#86efac" }}>{sampleResult.sample_id}</strong> — Selected:{" "}
                  <code>{sampleResult.selected_ids.join(", ")}</code>
                  <div className="kpi-meta">SHA-256: <code>{sampleResult.sample_sha256}</code></div>
                </div>
              )}
            </div>

            <div className="card">
              <h3 style={{ marginTop: 0 }}>Exception Review Queue</h3>
              {exceptions.length === 0 ? (
                <p className="page-sub">No exceptions loaded yet. Connect an API key and select Assurance Portal.</p>
              ) : (
                <div className="stack">
                  {exceptions.map((ex) => (
                    <div key={ex.exception_id} className="graph-detail">
                      <div className="row">
                        <strong style={{ color: "#f1f5f9" }}>{ex.exception_id}</strong>
                        <span className={`badge ${ex.severity === "HIGH" || ex.severity === "CRITICAL" ? "badge-danger" : "badge-warn"}`}>
                          {ex.severity} • {ex.status}
                        </span>
                      </div>
                      <div style={{ marginTop: 6 }}>{ex.summary}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
