import React, { useState, useEffect, useMemo, useRef } from "react";

/* ===========================================================================
   SREAgent console
   The console uses the control-plane API for authentication, managed
   connections, Alertmanager operations and notification delivery.
   =========================================================================== */

const MONO = '"SFMono-Regular", "JetBrains Mono", Menlo, Consolas, monospace';
const SANS = 'ui-sans-serif, -apple-system, "Segoe UI", Roboto, sans-serif';

const C = {
  bg: "#070A10", panel: "#0D131D", panelHi: "#121A27", line: "#202A3A",
  text: "#F4F7FB", muted: "#94A3B8", dim: "#627086",
  ice: "#68A7FF", mint: "#42D3A4", gold: "#F6C453", rose: "#FF6B81", violet: "#A78BFA",
};

const PRODUCT_NAME = "SREAgent";
const PRODUCT_WORDMARK = "SREAGENT";
const API = "/api/v1";

function Icon({ name, size = 16, strokeWidth = 1.8 }) {
  const paths = {
    overview: <><rect x="3" y="3" width="7" height="7" rx="2" /><rect x="14" y="3" width="7" height="7" rx="2" /><rect x="3" y="14" width="7" height="7" rx="2" /><rect x="14" y="14" width="7" height="7" rx="2" /></>,
    fleet: <><path d="M3 12h4l2.1-5 4.2 10 2.2-5H21" /><path d="M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z" /></>,
    watch: <><path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z" /><circle cx="12" cy="12" r="2.5" /></>,
    alerts: <><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9" /><path d="M10 21h4" /></>,
    servers: <><rect x="3" y="4" width="18" height="6" rx="2" /><rect x="3" y="14" width="18" height="6" rx="2" /><path d="M7 7h.01M7 17h.01M11 7h6M11 17h6" /></>,
    admin: <><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06-2.83 2.83-.06-.06A1.7 1.7 0 0 0 15 19.4a1.7 1.7 0 0 0-1 .6 1.7 1.7 0 0 0-.4 1V21h-4v-.09a1.7 1.7 0 0 0-1.1-1.51 1.7 1.7 0 0 0-1.88.34l-.06.06-2.83-2.83.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-.6-1 1.7 1.7 0 0 0-1-.4H3v-4h.09A1.7 1.7 0 0 0 4.6 8.5a1.7 1.7 0 0 0-.34-1.88l-.06-.06 2.83-2.83.06.06A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-.6 1.7 1.7 0 0 0 .4-1V3h4v.09A1.7 1.7 0 0 0 15.5 4.6a1.7 1.7 0 0 0 1.88-.34l.06-.06 2.83 2.83-.06.06A1.7 1.7 0 0 0 19.4 9c.14.38.36.72.6 1 .27.3.64.48 1 .5h.09v4H21a1.7 1.7 0 0 0-1.6.5Z" /></>,
    spark: <><path d="m12 3 1.05 4.25L17 9l-3.95 1.75L12 15l-1.05-4.25L7 9l3.95-1.75L12 3Z" /><path d="m18.5 15 .55 2.2L21 18l-1.95.8-.55 2.2-.55-2.2L16 18l1.95-.8.55-2.2ZM5.5 13l.7 2.8L9 17l-2.8 1.2L5.5 21l-.7-2.8L2 17l2.8-1.2.7-2.8Z" /></>,
    menu: <><path d="M4 7h16M4 12h16M4 17h16" /></>,
    chevron: <path d="m9 18 6-6-6-6" />,
    close: <><path d="m7 7 10 10M17 7 7 17" /></>,
    logo: <><path d="M5 17 12 5l7 12" /><path d="M8 14h8M12 5v14" /></>,
  };
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round"
    strokeLinejoin="round" aria-hidden="true">{paths[name] || paths.overview}</svg>;
}

function initials(name = "") {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (parts.length > 1 ? `${parts[0][0]}${parts.at(-1)[0]}` : parts[0]?.slice(0, 2) || "SR")
    .toUpperCase();
}

function cookie(name) {
  const encoded = `${encodeURIComponent(name)}=`;
  return document.cookie.split("; ").find((item) => item.startsWith(encoded))
    ?.slice(encoded.length) || "";
}

async function apiFetch(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = {
    Accept: "application/json",
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = decodeURIComponent(cookie("sreagent_csrf"));
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const response = await fetch(`${API}${path}`, { ...options, method, headers });
  const body = response.status === 204 ? null : await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((item) => item.msg).join("; ")
      : body?.detail || `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return body;
}

async function apiStream(path, options, onEvent) {
  const method = (options.method || "POST").toUpperCase();
  const headers = {
    Accept: "text/event-stream",
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = decodeURIComponent(cookie("sreagent_csrf"));
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const response = await fetch(`${API}${path}`, { ...options, method, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((item) => item.msg).join("; ")
      : body?.detail || `HTTP ${response.status}`;
    throw new Error(detail);
  }
  if (!response.body) throw new Error("This browser cannot read streamed investigations.");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    let boundary = buffer.match(/\r?\n\r?\n/);
    while (boundary) {
      const block = buffer.slice(0, boundary.index);
      buffer = buffer.slice(boundary.index + boundary[0].length);
      let event = "message";
      const data = [];
      block.split(/\r?\n/).forEach((line) => {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      });
      if (data.length) {
        let payload;
        try { payload = JSON.parse(data.join("\n")); }
        catch { payload = { message: data.join("\n") }; }
        onEvent(event, payload);
      }
      boundary = buffer.match(/\r?\n\r?\n/);
    }
    if (done) break;
  }
}

const DS = {
  prom: { label: "PROM", color: C.gold },
  loki: { label: "LOKI", color: C.mint },
  tempo: { label: "TEMPO", color: C.violet },
  pg: { label: "PG", color: C.ice },
  am: { label: "ALERTMGR", color: C.rose },
};

/* --- data ----------------------------------------------------------------- */
const rnd = (seed) => { let s = seed; return () => ((s = (s * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff); };

function makeSeries(seed, base, spikeAt, mult, noise = 0.1) {
  const r = rnd(seed);
  return Array.from({ length: 96 }, (_, i) => {
    const wave = Math.sin(i / 11) * base * 0.09;
    const burst = i >= spikeAt ? Math.min((i - spikeAt) / 5, 1) * base * (mult - 1) : 0;
    return Math.max(0, base + wave + burst + (r() - 0.5) * base * noise);
  });
}

const SERVICES = [
  { name: "checkout", tier: 0, team: "payments", slo: "availability", obj: 99.9, budget: 0.61, burn: 18.2, eta: "24h", state: "page" },
  { name: "ledger", tier: 0, team: "payments", slo: "availability", obj: 99.95, budget: 0.94, burn: 0.4, eta: "—", state: "ok" },
  { name: "fraud-scoring", tier: 1, team: "risk", slo: "latency", obj: 99.0, budget: 0.38, burn: 2.9, eta: "4d", state: "ticket" },
  { name: "search", tier: 1, team: "discovery", slo: "availability", obj: 99.5, budget: 0.81, burn: 1.1, eta: "22d", state: "ok" },
  { name: "notifications", tier: 2, team: "growth", slo: "freshness", obj: 99.0, budget: 0.22, burn: 3.4, eta: "2d", state: "ticket" },
  { name: "recommendations", tier: 2, team: "discovery", slo: "availability", obj: 99.0, budget: 0.97, burn: 0.2, eta: "—", state: "ok" },
  { name: "media-resize", tier: 3, team: "platform", slo: "availability", obj: 98.0, budget: 0.88, burn: 0.6, eta: "—", state: "ok" },
];

const ALERTS = [
  { id: "a1", sev: "page", service: "checkout", summary: "availability SLO burning 18.2x over 1h", dur: "12m", owner: "payments", acked: "you", rule: "1h/5m @14.4x" },
  { id: "a2", sev: "page", service: "checkout", summary: "p99 latency above 3s for 10m", dur: "9m", owner: "payments", acked: null, rule: "latency-slo" },
  { id: "a3", sev: "ticket", service: "notifications", summary: "freshness budget 22% remaining", dur: "6h", owner: "growth", acked: "s.patel", rule: "24h/2h @3x" },
  { id: "a4", sev: "ticket", service: "fraud-scoring", summary: "latency SLO burning 2.9x over 24h", dur: "1d 4h", owner: "risk", acked: null, rule: "24h/2h @3x" },
];

const SILENCES = [
  { matcher: 'service="media-resize"', by: "a.reyes", expires: "in 3h", comment: "planned node drain", stale: false },
  { matcher: 'alertname="DiskWillFill"', by: "j.kim", expires: "in 41d", comment: "", stale: true },
];

const QUALITY = [
  { alert: "SLOBurnPage1h", fired: 11, ack: "2m", inc: 9, rate: 0.82, owner: "payments" },
  { alert: "HighCPU", fired: 214, ack: "31m", inc: 1, rate: 0.04, owner: "platform" },
  { alert: "PodRestart", fired: 88, ack: "18m", inc: 3, rate: 0.19, owner: "platform" },
  { alert: "SLOBurnTicket24h", fired: 19, ack: "4h", inc: 6, rate: 0.63, owner: "risk" },
];

const PATTERNS = [
  { n: 8412, txt: "timeout acquiring connection from pool after <_>ms", lvl: "error" },
  { n: 2190, txt: "context deadline exceeded: POST /checkout", lvl: "error" },
  { n: 604, txt: "fraud-scoring call failed open, order <_> flagged", lvl: "warn" },
  { n: 118, txt: "TLS renegotiation for peer <_>", lvl: "warn" },
];

const TRACES = [
  { id: "4b1f8ae0d211", root: "POST /checkout", dur: 3004, status: "error", spans: 18 },
  { id: "9c02de71ba4f", root: "POST /checkout", dur: 2971, status: "error", spans: 17 },
  { id: "1a77b0c39e28", root: "POST /checkout/confirm", dur: 1840, status: "ok", spans: 12 },
];

const ROLE_RANK = { Viewer: 0, Editor: 1, Admin: 2, Owner: 3 };
const STATUS_COLOR = {
  healthy: C.mint,
  degraded: C.gold,
  unhealthy: C.rose,
  offline: C.rose,
  unknown: C.dim,
  disabled: C.dim,
};

function relativeTime(value) {
  if (!value) return "never";
  const seconds = Math.max(0, Math.round((Date.now() - new Date(value).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

function formatBytes(value) {
  if (!value) return "—";
  const gib = Number(value) / (1024 ** 3);
  return `${gib >= 10 ? gib.toFixed(0) : gib.toFixed(1)} GiB`;
}

/* --- primitives ----------------------------------------------------------- */
const Label = ({ children, style }) => (
  <div className="sre-label" style={{ fontFamily: MONO, ...style }}>{children}</div>
);

const DsBadge = ({ ds }) => (
  <span style={{ font: `500 8px ${MONO}`, letterSpacing: "0.1em", color: DS[ds].color,
    border: `1px solid ${DS[ds].color}44`, background: `${DS[ds].color}12`,
    padding: "2px 6px", borderRadius: 999 }}>{DS[ds].label}</span>
);

function Panel({ title, ds, right, children, pad = 14, note, style }) {
  return (
    <div className="sre-panel" style={style}>
      {title && (
        <div className="sre-panel-head">
          <Label>{title}</Label>
          {ds && <DsBadge ds={ds} />}
          <div style={{ flex: 1 }} />
          {right}
        </div>
      )}
      <div style={{ padding: pad, flex: 1, minWidth: 0 }}>{children}</div>
      {note && (
        <div className="sre-panel-note" style={{ fontFamily: SANS }}>{note}</div>
      )}
    </div>
  );
}

function Spark({ data, color, height = 46, threshold, marker }) {
  const w = 300;
  const max = Math.max(...data) * 1.14 || 1;
  const pts = data.map((v, i) => [(i / (data.length - 1)) * w, height - (v / max) * height]);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const gid = `sp${color.slice(1)}${height}${Math.round(max)}`;
  return (
    <svg viewBox={`0 0 ${w} ${height}`} preserveAspectRatio="none"
      style={{ width: "100%", height, display: "block", overflow: "visible" }}>
      <defs><linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stopColor={color} stopOpacity="0.28" />
        <stop offset="100%" stopColor={color} stopOpacity="0" />
      </linearGradient></defs>
      {threshold != null && (
        <line x1="0" x2={w} y1={height - (threshold / max) * height} y2={height - (threshold / max) * height}
          stroke={C.dim} strokeDasharray="2 4" strokeWidth="1" />
      )}
      <path d={`${d} L${w},${height} L0,${height} Z`} fill={`url(#${gid})`} />
      <path d={d} fill="none" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
      {marker != null && (
        <g><line x1={(marker / (data.length - 1)) * w} x2={(marker / (data.length - 1)) * w}
          y1="-3" y2={height} stroke={C.gold} strokeWidth="1" strokeDasharray="3 3" opacity="0.75" />
          <circle cx={(marker / (data.length - 1)) * w} cy="-3" r="2.5" fill={C.gold} /></g>
      )}
    </svg>
  );
}

const Bar = ({ v, color, h = 4 }) => (
  <div style={{ height: h, background: "#0A1018", borderRadius: 1, overflow: "hidden" }}>
    <div style={{ width: `${Math.min(v, 1) * 100}%`, height: "100%", background: color,
      transition: "width .5s ease" }} />
  </div>
);

const Btn = ({ children, kind = "ghost", disabled, title, onClick, style }) => {
  return (
    <button className={`sre-button is-${kind}`} disabled={disabled} title={title}
      onClick={onClick} style={{ fontFamily: MONO, ...style }}>
      {children}
    </button>
  );
};

const Sev = ({ s }) => {
  const map = { page: C.rose, ticket: C.gold, info: C.dim, ok: C.mint };
  return (
    <span style={{ font: `500 9px ${MONO}`, letterSpacing: "0.1em", textTransform: "uppercase",
      color: map[s], border: `1px solid ${map[s]}55`, background: `${map[s]}14`,
      padding: "2px 6px", borderRadius: 2 }}>{s}</span>
  );
};

const StatusPill = ({ status = "unknown" }) => {
  const color = STATUS_COLOR[status] || C.dim;
  return <span style={{ display: "inline-flex", alignItems: "center", gap: 6,
    color, border: `1px solid ${color}55`, background: `${color}12`,
    padding: "3px 7px", borderRadius: 2, font: `500 9px ${MONO}`,
    letterSpacing: "0.08em", textTransform: "uppercase", whiteSpace: "nowrap" }}>
    <span style={{ width: 5, height: 5, borderRadius: "50%", background: color,
      boxShadow: status === "healthy" ? `0 0 7px ${color}` : "none" }} />
    {status}
  </span>;
};

/* --- login ---------------------------------------------------------------- */
function FirstRunSetup({ onComplete }) {
  const [token, setToken] = useState("");
  const [login, setLogin] = useState("admin");
  const [name, setName] = useState("SREAgent Administrator");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (password.length < 12) {
      setError("Use a password with at least 12 characters.");
      return;
    }
    if (password !== confirm) {
      setError("The passwords do not match.");
      return;
    }
    setBusy(true); setError("");
    try {
      const user = await apiFetch("/auth/bootstrap", {
        method: "POST",
        body: JSON.stringify({ setup_token: token, login, name, password }),
      });
      onComplete({
        ...user,
        role: user.role[0].toUpperCase() + user.role.slice(1),
        via: "first-run setup",
      });
    } catch (exception) {
      setError(exception.message);
    } finally {
      setBusy(false);
    }
  };

  return <div style={{ minHeight: 780, background: C.bg, color: C.text,
    fontFamily: SANS, display: "grid", placeItems: "center",
    border: `1px solid ${C.line}`, borderRadius: 5 }}>
    <div style={{ width: "min(620px, calc(100% - 48px))", background: C.panel,
      border: `1px solid ${C.line}`, borderRadius: 5, padding: 28 }}>
      <Label>First-run setup</Label>
      <div style={{ font: `500 23px ${SANS}`, marginTop: 8 }}>Create the first owner</div>
      <div style={{ font: `400 12px/1.7 ${SANS}`, color: C.muted, margin: "10px 0 22px" }}>
        SREAgent is running. Retrieve the one-time token with{" "}
        <code style={{ color: C.ice }}>docker compose logs bootstrap-secrets</code>
        {" "}(or <code style={{ color: C.ice }}>docker-compose logs bootstrap-secrets</code>),
        then create the owner account here. The token becomes unusable after this step.
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
        <Field label="setup token" wide><TextInput type="password" value={token}
          autoComplete="off" onChange={(event) => setToken(event.target.value)} /></Field>
        <Field label="login"><TextInput value={login}
          onChange={(event) => setLogin(event.target.value)} /></Field>
        <Field label="display name"><TextInput value={name}
          onChange={(event) => setName(event.target.value)} /></Field>
        <Field label="password"><TextInput type="password" value={password}
          autoComplete="new-password" onChange={(event) => setPassword(event.target.value)} /></Field>
        <Field label="confirm password"><TextInput type="password" value={confirm}
          autoComplete="new-password" onChange={(event) => setConfirm(event.target.value)}
          onKeyDown={(event) => event.key === "Enter" && submit()} /></Field>
      </div>
      {error && <div style={{ color: C.rose, font: `400 11px ${MONO}`, marginTop: 12 }}>{error}</div>}
      <Btn kind="primary" disabled={busy || !token || !login || !name}
        onClick={submit} style={{ marginTop: 18, width: "100%", padding: "11px 0" }}>
        {busy ? "Creating owner…" : "Complete first-run setup"}
      </Btn>
    </div>
  </div>;
}

function Login({ onIn }) {
  const [mode, setMode] = useState("form");
  const [email, setEmail] = useState("admin");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [providers, setProviders] = useState([]);

  useEffect(() => {
    apiFetch("/auth/providers")
      .then((body) => setProviders(body.providers || []))
      .catch(() => setProviders([]));
  }, []);

  const submit = async () => {
    if (pw.length < 1) { setErr("Enter your password to continue."); return; }
    setBusy(true);
    try {
      const user = await apiFetch("/auth/login", {
        method: "POST",
        body: JSON.stringify({ login: email, password: pw, org: "main" }),
      });
      onIn({ ...user, role: user.role[0].toUpperCase() + user.role.slice(1), via: "password" });
    } catch (error) {
      setErr(error.message);
    } finally {
      setBusy(false);
    }
  };
  const sso = () => {
    const provider = providers[0];
    if (!provider) {
      setErr("No SSO provider is enabled.");
      return;
    }
    setMode("sso");
    window.location.assign(`/api${provider.start_url}`);
  };

  return (
    <div style={{ display: "flex", height: 780, background: C.bg, color: C.text,
      fontFamily: SANS, borderRadius: 5, overflow: "hidden", border: `1px solid ${C.line}` }}>
      {/* Bifröst side */}
      <div style={{ flex: "1 1 46%", position: "relative", overflow: "hidden",
        borderRight: `1px solid ${C.line}`, minWidth: 260 }}>
        <div style={{ position: "absolute", inset: -80, opacity: 0.55,
          background:
            `radial-gradient(50% 40% at 20% 30%, ${C.violet}55, transparent 70%),` +
            `radial-gradient(45% 35% at 70% 20%, ${C.ice}4D, transparent 70%),` +
            `radial-gradient(55% 45% at 55% 75%, ${C.mint}33, transparent 70%)`,
          filter: "blur(30px)", animation: "sreDrift 22s ease-in-out infinite alternate" }} />
        <div style={{ position: "absolute", inset: 0,
          background: `linear-gradient(180deg, transparent, ${C.bg} 88%)` }} />
        <div style={{ position: "relative", padding: "44px 40px", height: "100%",
          display: "flex", flexDirection: "column", justifyContent: "space-between" }}>
          <div>
            <div style={{ font: `500 15px ${MONO}`, letterSpacing: "0.34em", color: C.text }}>
              {PRODUCT_WORDMARK}
            </div>
            <div style={{ font: `400 11px ${MONO}`, color: C.muted, marginTop: 8, letterSpacing: "0.04em" }}>
              open reliability platform
            </div>
          </div>
          <div>
            <div style={{ font: `400 25px/1.35 ${SANS}`, letterSpacing: "-0.015em", maxWidth: 330 }}>
              An agent is worth exactly as much as the evidence it shows you.
            </div>
            <div style={{ font: `400 12.5px/1.7 ${SANS}`, color: C.muted, marginTop: 14, maxWidth: 340 }}>
              Prometheus and Loki for signal. Error budgets for judgement.
              A copilot on your own model that cites every query it ran, and cannot
              touch production without you.
            </div>
          </div>
          <div style={{ display: "flex", gap: 7, flexWrap: "wrap" }}>
            {["prometheus", "loki", "tempo", "alertmanager", "clickhouse"].map((t) => (
              <span key={t} style={{ font: `400 9.5px ${MONO}`, color: C.dim,
                border: `1px solid ${C.line}`, padding: "3px 7px", borderRadius: 2 }}>{t}</span>
            ))}
          </div>
        </div>
      </div>

      {/* form side */}
      <div style={{ flex: "1 1 54%", display: "flex", alignItems: "center",
        justifyContent: "center", padding: 32, minWidth: 300 }}>
        <div style={{ width: "100%", maxWidth: 340 }}>
          <Label>Sign in</Label>
          <div style={{ font: `400 19px ${SANS}`, marginTop: 9, marginBottom: 22 }}>
            Continue to <span style={{ color: C.ice }}>acme · main</span>
          </div>

          {mode === "sso" ? (
            <div style={{ font: `400 12px ${MONO}`, color: C.muted, padding: "40px 0" }}>
              <span style={{ animation: "srePulse 1.1s ease-in-out infinite" }}>
                Redirecting to Okta…
              </span>
            </div>
          ) : (
            <>
              <button onClick={sso} disabled={!providers.length} style={{ width: "100%", background: C.panelHi,
                border: `1px solid ${C.line}`, color: C.text, font: `500 12.5px ${SANS}`,
                padding: "11px 14px", borderRadius: 3, cursor: providers.length ? "pointer" : "not-allowed",
                opacity: providers.length ? 1 : .45, display: "flex",
                alignItems: "center", justifyContent: "center", gap: 9 }}>
                <span style={{ width: 7, height: 7, borderRadius: 2, background: C.ice }} />
                {providers.length ? `Continue with ${providers[0].name}` : "SSO not configured"}
              </button>
              <div style={{ display: "flex", alignItems: "center", gap: 11, margin: "18px 0" }}>
                <div style={{ flex: 1, height: 1, background: C.line }} />
                <span style={{ font: `400 9.5px ${MONO}`, color: C.dim, letterSpacing: "0.12em" }}>OR</span>
                <div style={{ flex: 1, height: 1, background: C.line }} />
              </div>

              <Label style={{ marginBottom: 6 }}>Login</Label>
              <input className="sre-input" value={email} onChange={(e) => setEmail(e.target.value)}
                style={inputStyle} />
              <Label style={{ margin: "14px 0 6px" }}>Password</Label>
              <input className="sre-input" type="password" value={pw} placeholder="Your SREAgent password"
                onChange={(e) => { setPw(e.target.value); setErr(""); }}
                onKeyDown={(e) => e.key === "Enter" && submit()} style={inputStyle} />

              {err && (
                <div style={{ font: `400 11px ${MONO}`, color: C.rose, marginTop: 9 }}>{err}</div>
              )}

              <Btn kind="primary" onClick={submit} disabled={busy}
                style={{ width: "100%", marginTop: 18, padding: "11px 0", fontSize: 12 }}>
                {busy ? "Signing in…" : "Sign in"}
              </Btn>

              <div style={{ font: `400 10.5px/1.7 ${SANS}`, color: C.dim, marginTop: 18 }}>
                Sessions last 12 hours and end after 2 hours idle. MFA enrollment
                and recovery are not yet available in this pre-alpha build.
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const inputStyle = {
  fontFamily: MONO,
};

function GlobalAsk({ can, context, onClose, onConfigure }) {
  const [question, setQuestion] = useState("");
  const [feedback, setFeedback] = useState("");
  const [llm, setLlm] = useState({
    loading: true, configured: false, provider: "", model: "", reason: "",
  });
  const [run, setRun] = useState({
    status: "idle", runId: "", progress: "", answer: "", evidence: [], error: "",
  });
  const controllerRef = useRef(null);

  useEffect(() => () => controllerRef.current?.abort(), []);
  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const status = await apiFetch("/copilot/status");
        if (active) setLlm({
          loading: false,
          configured: status.configured === true,
          provider: status.provider || "",
          model: status.model || "",
          reason: status.reason || "",
        });
      } catch (error) {
        if (active) setLlm({
          loading: false, configured: false, provider: "", model: "",
          reason: `Cannot verify the LLM connection: ${error.message}`,
        });
      }
    };
    const refresh = () => load();
    load();
    window.addEventListener("sreagent:llm-config-changed", refresh);
    return () => {
      active = false;
      window.removeEventListener("sreagent:llm-config-changed", refresh);
    };
  }, []);

  const stop = () => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    setRun((current) => ({
      ...current,
      status: "cancelled",
      progress: "",
      error: "Investigation stopped.",
    }));
  };

  const ask = async () => {
    const clean = question.trim();
    if (clean.length < 3) {
      setFeedback("Enter a question with at least three characters.");
      return;
    }
    if (llm.loading) {
      setFeedback("Wait while SREAgent verifies the LLM connection.");
      return;
    }
    if (!llm.configured) {
      setFeedback(llm.reason || "Connect an LLM provider before investigating.");
      return;
    }
    if (!can("Editor") || run.status === "running") return;
    const controller = new AbortController();
    controllerRef.current = controller;
    let finished = false;
    setFeedback("");
    setRun({
      status: "running", runId: "", progress: "Starting authenticated investigation…",
      answer: "", evidence: [], error: "",
    });
    try {
      await apiStream("/copilot/investigations/stream", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          question: clean,
          context: {
            view: context.view,
            ...(context.service ? { service: context.service } : {}),
          },
        }),
      }, (event, payload) => {
        if (event === "accepted") {
          setRun((current) => ({ ...current, runId: payload.run_id || "" }));
        } else if (event === "tool_start") {
          const tool = String(payload.tool || "evidence query").replaceAll("_", " ");
          setRun((current) => ({
            ...current, progress: `Running ${tool}…`,
          }));
        } else if (event === "tool_result") {
          const tool = String(payload.tool || "query").replaceAll("_", " ");
          setRun((current) => ({
            ...current,
            progress: payload.ok === false
              ? `${tool} returned a gap; continuing…`
              : `${tool} complete; analysing evidence…`,
          }));
        } else if (event === "done") {
          finished = true;
          setRun((current) => ({
            ...current,
            status: "completed",
            progress: "",
            answer: payload.answer || "The model returned an empty answer.",
            evidence: Array.isArray(payload.evidence) ? payload.evidence : [],
          }));
        } else if (event === "error") {
          finished = true;
          setRun((current) => ({
            ...current,
            status: "failed",
            progress: "",
            error: payload.message || "The investigation failed.",
          }));
        }
      });
      if (!finished && !controller.signal.aborted) {
        setRun((current) => ({
          ...current,
          status: "failed",
          progress: "",
          error: "The investigation stream ended without a final result.",
        }));
      }
    } catch (error) {
      if (error.name !== "AbortError") {
        if (/configure and enable a model provider/i.test(error.message)) {
          setLlm({
            loading: false, configured: false, provider: "", model: "",
            reason: "Ask an administrator to configure and enable a model provider.",
          });
        }
        setRun((current) => ({
          ...current, status: "failed", progress: "", error: error.message,
        }));
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
    }
  };

  const statusColor = run.status === "completed" ? C.mint
    : run.status === "failed" || run.status === "cancelled" ? C.rose
    : C.gold;
  return <section className="sre-ask">
    <div className="sre-ask-head">
      <span className="sre-ai-orb"><Icon name="spark" size={14} /></span>
      <span style={{ font: `650 11px ${MONO}`, color: C.text }}>
        Ask {PRODUCT_NAME}
      </span>
      <span style={{ font: `400 9px ${MONO}`, color: C.violet,
        border: `1px solid ${C.violet}55`, padding: "2px 7px", borderRadius: 999 }}>
        AI INVESTIGATION
      </span>
      <span className={`sre-llm-state ${llm.configured ? "is-ready" : "is-offline"}`}
        style={{ fontFamily: MONO }}>
        {llm.loading ? "CHECKING LLM" : llm.configured ? "LLM CONNECTED" : "LLM NOT CONNECTED"}
      </span>
      <span style={{ font: `400 10px ${MONO}`, color: C.dim }}>
        Scoped to {context.label}{context.service ? ` / ${context.service}` : ""}
      </span>
      <div style={{ flex: 1 }} />
      <button className="sre-icon-button" aria-label={`Close Ask ${PRODUCT_NAME}`} title="Close"
        onClick={onClose}><Icon name="close" size={14} /></button>
    </div>
    <div className="sre-ask-row">
      <input className="sre-input" value={question}
        onChange={(event) => { setQuestion(event.target.value); setFeedback(""); }}
        disabled={run.status === "running"}
        onKeyDown={(event) => event.key === "Enter" && !event.shiftKey && ask()}
        placeholder="Ask about a service, server, agent, alert, metric, log, or runbook…"
        style={{ ...inputStyle, flex: 1, minWidth: 220, padding: "8px 11px" }} />
      <Btn kind="primary"
        disabled={!can("Editor") || run.status === "running" || llm.loading || !llm.configured}
        onClick={ask}
        title={!can("Editor") ? "Viewers cannot start investigations"
          : !llm.configured ? "Connect an LLM provider before investigating" : ""}>
        {run.status === "running" ? "Investigating…" : "Investigate"}
      </Btn>
      {run.status === "running" && <Btn onClick={stop}>Stop</Btn>}
    </div>
    {!llm.loading && !llm.configured && <div className="sre-llm-warning">
      <span>{llm.reason || "Connect an LLM provider before starting an investigation."}</span>
      {can("Admin") && <Btn onClick={onConfigure}>Open LLM settings</Btn>}
    </div>}
    {!llm.loading && llm.configured && <div className="sre-llm-model" style={{ fontFamily: MONO }}>
      Using {llm.provider} · {llm.model}
    </div>}
    {feedback && <div style={{ font: `400 9.5px/1.5 ${MONO}`, color: C.gold,
      marginTop: 6 }}>{feedback}</div>}
    {run.status !== "idle" && <div className="sre-ask-result">
      <div style={{ display: "flex", alignItems: "center", gap: 7,
        font: `500 9px ${MONO}`, color: statusColor, letterSpacing: ".08em",
        textTransform: "uppercase" }}>
        <span style={{ width: 5, height: 5, borderRadius: "50%", background: statusColor,
          animation: run.status === "running" ? "srePulse 1.2s ease-in-out infinite" : "none" }} />
        {run.status}
        {run.runId && <span style={{ color: C.dim, textTransform: "none",
          letterSpacing: 0 }}>run · {run.runId.slice(0, 8)}</span>}
      </div>
      {run.progress && <div style={{ font: `400 10.5px ${MONO}`, color: C.muted,
        marginTop: 7 }}>{run.progress}</div>}
      {run.error && <div style={{ font: `400 10.5px/1.55 ${MONO}`, color: C.rose,
        marginTop: 7 }}>{run.error}</div>}
      {run.answer && <div style={{ font: `400 12px/1.65 ${SANS}`, color: C.text,
        marginTop: 9, whiteSpace: "pre-wrap" }}>{run.answer}</div>}
      {run.evidence.length > 0 && <div style={{ marginTop: 10 }}>
        <Label style={{ marginBottom: 6 }}>Evidence queries · {run.evidence.length}</Label>
        <div style={{ display: "grid", gap: 5 }}>
          {run.evidence.map((item, index) => <div key={`${item.tool}-${index}`}
            style={{ padding: "6px 8px", border: `1px solid ${C.line}`,
              background: C.panel, borderRadius: 2 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center",
              font: `500 9.5px ${MONO}`, color: C.ice }}>
              {String(item.tool || "query").replaceAll("_", " ")}
              {item.rows != null && <span style={{ color: C.dim }}>{item.rows} rows</span>}
            </div>
            {item.note && <div style={{ color: C.muted, font: `400 10px/1.45 ${SANS}`,
              marginTop: 4 }}>{item.note}</div>}
            {item.query && <code style={{ display: "block", color: C.dim,
              font: `400 9px/1.45 ${MONO}`, marginTop: 4, whiteSpace: "pre-wrap",
              overflowWrap: "anywhere" }}>{item.query}</code>}
          </div>)}
        </div>
      </div>}
    </div>}
  </section>;
}

/* --- Command -------------------------------------------------------------- */
function Command() {
  const stats = [
    { k: "SLOs meeting objective", v: "71", u: "%", c: C.gold, ds: "prom", sub: "5 of 7" },
    { k: "Budget consumed", v: "31.4", u: "%", c: C.gold, ds: "prom", sub: "period day 19 of 30" },
    { k: "MTTM · 90d median", v: "18", u: "min", c: C.mint, ds: "pg", sub: "sev1 + sev2" },
    { k: "Pages per shift", v: "3.1", u: "", c: C.rose, ds: "pg", sub: "target under 2" },
  ];
  const heat = useMemo(() => {
    const r = rnd(91);
    return SERVICES.map((s) => Array.from({ length: 24 }, (_, h) => {
      const base = s.state === "page" ? (h > 18 ? 8 + r() * 12 : r() * 1.5)
        : s.state === "ticket" ? 1 + r() * 3 : r() * 0.8;
      return base;
    }));
  }, []);
  const heatColor = (v) => v > 14 ? C.rose : v > 6 ? "#C4574F" : v > 3 ? C.gold : v > 1 ? "#4A5D3E" : "#141D2B";

  return (
    <div style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px,1fr))", gap: 10 }}>
        {stats.map((s) => (
          <Panel key={s.k} pad={13}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
              <Label>{s.k}</Label><DsBadge ds={s.ds} />
            </div>
            <div style={{ display: "flex", alignItems: "baseline", gap: 5, marginTop: 9 }}>
              <span style={{ font: `500 30px ${MONO}`, fontVariantNumeric: "tabular-nums", color: s.c }}>{s.v}</span>
              <span style={{ font: `400 12px ${MONO}`, color: C.dim }}>{s.u}</span>
            </div>
            <div style={{ font: `400 10px ${MONO}`, color: C.dim, marginTop: 6 }}>{s.sub}</div>
          </Panel>
        ))}
      </div>

      <div className="sre-layout-two" style={{ display: "grid", gridTemplateColumns: "1.35fr 1fr", gap: 10 }}>
        <Panel title="Error budget by service" ds="prom" pad={0}
          note="Sorted by who runs out first. This is the meeting agenda.">
          <div style={{ display: "grid", gridTemplateColumns: "1.4fr .9fr 1.5fr .6fr .6fr .9fr",
            gap: 8, padding: "8px 13px", borderBottom: `1px solid ${C.line}` }}>
            {["service", "slo", "budget left", "burn", "empty in", "team"].map((h) => (
              <Label key={h}>{h}</Label>
            ))}
          </div>
          {[...SERVICES].sort((a, b) => a.budget - b.budget).map((s) => {
            const col = s.budget < 0.25 ? C.rose : s.budget < 0.6 ? C.gold : C.mint;
            return (
              <div key={s.name} style={{ display: "grid",
                gridTemplateColumns: "1.4fr .9fr 1.5fr .6fr .6fr .9fr", gap: 8,
                padding: "9px 13px", borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
                <span style={{ font: `500 11.5px ${MONO}`, color: C.text }}>
                  <span style={{ color: C.dim, marginRight: 6 }}>T{s.tier}</span>{s.name}
                </span>
                <span style={{ font: `400 11px ${MONO}`, color: C.muted }}>{s.slo}</span>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <div style={{ flex: 1 }}><Bar v={s.budget} color={col} /></div>
                  <span style={{ font: `400 10.5px ${MONO}`, color: col, width: 34,
                    fontVariantNumeric: "tabular-nums" }}>{(s.budget * 100).toFixed(0)}%</span>
                </div>
                <span style={{ font: `400 11px ${MONO}`, color: s.burn > 6 ? C.rose : C.muted,
                  fontVariantNumeric: "tabular-nums" }}>{s.burn}x</span>
                <span style={{ font: `400 11px ${MONO}`, color: C.dim }}>{s.eta}</span>
                <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>{s.team}</span>
              </div>
            );
          })}
        </Panel>

        <Panel title="Burn rate · 24h by service" ds="prom"
          note="A warm band is chronic burn. A single dark cell is an incident. Different problems, different fixes.">
          <div style={{ display: "grid", gridTemplateColumns: "88px 1fr", gap: 8, alignItems: "center" }}>
            {SERVICES.map((s, si) => (
              <React.Fragment key={s.name}>
                <span style={{ font: `400 10px ${MONO}`, color: C.muted, textAlign: "right",
                  overflow: "hidden", textOverflow: "ellipsis" }}>{s.name}</span>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(24,1fr)", gap: 2 }}>
                  {heat[si].map((v, h) => (
                    <div key={h} title={`${v.toFixed(1)}x`} style={{ aspectRatio: "1",
                      background: heatColor(v), borderRadius: 1 }} />
                  ))}
                </div>
              </React.Fragment>
            ))}
          </div>
          <div style={{ display: "flex", gap: 12, marginTop: 14, alignItems: "center" }}>
            <Label>legend</Label>
            {[["<1x", "#141D2B"], ["3x", C.gold], ["6x", "#C4574F"], ["14x+", C.rose]].map(([l, c]) => (
              <span key={l} style={{ display: "flex", gap: 5, alignItems: "center",
                font: `400 9.5px ${MONO}`, color: C.dim }}>
                <span style={{ width: 9, height: 9, background: c, borderRadius: 1 }} />{l}
              </span>
            ))}
          </div>
        </Panel>
      </div>

      <div className="sre-layout-three" style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
        <Panel title="Delivery health · 30d" ds="prom">
          {[["Deploy frequency", "4.2 / day", C.mint, 0.8],
            ["Change failure rate", "9.1%", C.gold, 0.4],
            ["Time to restore", "18 min", C.mint, 0.75],
            ["Lead time", "1.4 days", C.mint, 0.7]].map(([k, v, c, f]) => (
            <div key={k} style={{ marginBottom: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
                <span style={{ font: `400 11px ${MONO}`, color: C.muted }}>{k}</span>
                <span style={{ font: `500 11px ${MONO}`, color: c }}>{v}</span>
              </div>
              <Bar v={f} color={c} h={3} />
            </div>
          ))}
        </Panel>

        <Panel title="Where on-call time went" ds="pg"
          note="Categorised from postmortems. A big 'known issue' bar is a roadmap conversation.">
          {[["Known issue, no fix scheduled", 0.34, C.rose],
            ["Capacity and scaling", 0.24, C.gold],
            ["Bad deploy", 0.19, C.gold],
            ["Dependency failure", 0.14, C.ice],
            ["Genuinely novel", 0.09, C.mint]].map(([k, v, c]) => (
            <div key={k} style={{ marginBottom: 11 }}>
              <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                <span style={{ font: `400 10.5px ${MONO}`, color: C.muted }}>{k}</span>
                <span style={{ font: `400 10.5px ${MONO}`, color: c }}>{(v * 100).toFixed(0)}%</span>
              </div>
              <Bar v={v} color={c} h={3} />
            </div>
          ))}
        </Panel>

        <Panel title="Instrumentation gaps" ds="pg"
          note="Tier 0 and 1 services missing something they should have. The list should be empty. It never is.">
          {[["notifications", "no runbook", C.gold],
            ["media-resize", "no SLO", C.gold],
            ["fraud-scoring", "no traces", C.rose],
            ["search", "runbook 14 months old", C.dim]].map(([s, gap, c]) => (
            <div key={s} style={{ display: "flex", justifyContent: "space-between",
              padding: "7px 0", borderBottom: `1px solid rgba(34,48,71,.5)` }}>
              <span style={{ font: `400 11px ${MONO}`, color: C.text }}>{s}</span>
              <span style={{ font: `400 10.5px ${MONO}`, color: c }}>{gap}</span>
            </div>
          ))}
        </Panel>
      </div>
    </div>
  );
}

/* --- Watch ---------------------------------------------------------------- */
function Watch({ svcName, setSvc, can }) {
  const svc = SERVICES.find((s) => s.name === svcName) || SERVICES[0];
  const hot = svc.state === "page";
  const DEPLOY = 70;
  const sig = useMemo(() => ({
    rate: makeSeries(7, 412, 999, 1, 0.07),
    err: makeSeries(13, 0.004, hot ? DEPLOY : 999, 22, 0.5),
    p99: makeSeries(29, 186, hot ? DEPLOY : 999, 22.5, 0.12),
    logs: makeSeries(41, 120, hot ? DEPLOY : 999, 9, 0.3),
  }), [svcName]);

  const ladder = hot
    ? [["1h", "5m", 14.4, 18.2, 22.4, "page"], ["6h", "30m", 6, 3.4, 19.1, "page"],
       ["24h", "2h", 3, 0.9, 8.7, "ticket"], ["3d", "6h", 1, 0.4, 3.4, "ticket"]]
    : [["1h", "5m", 14.4, 0.3, 0.1, "page"], ["6h", "30m", 6, 0.4, 0.2, "page"],
       ["24h", "2h", 3, 0.6, 0.4, "ticket"], ["3d", "6h", 1, 0.5, 0.4, "ticket"]];

  return (
    <div style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <Label>service</Label>
        <select className="sre-input" value={svcName} onChange={(e) => setSvc(e.target.value)}
          style={{ ...inputStyle, width: "auto", padding: "6px 10px", fontSize: 11.5 }}>
          {SERVICES.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
        </select>
        <Label style={{ marginLeft: 8 }}>env</Label>
        <select className="sre-input"
          style={{ ...inputStyle, width: "auto", padding: "6px 10px", fontSize: 11.5 }}>
          <option>prod</option><option>staging</option>
        </select>
        <div style={{ flex: 1 }} />
        <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>
          tier {svc.tier} · {svc.team} · {svc.slo} {svc.obj}
        </span>
      </div>

      {/* budget + ladder */}
      <div style={{ background: C.panel, border: `1px solid ${hot ? "#4A2434" : C.line}`,
        borderRadius: 4, padding: "15px 17px", display: "flex", gap: 26, flexWrap: "wrap" }}>
        <div style={{ minWidth: 180 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <Label>Error budget · 30d</Label><DsBadge ds="prom" />
          </div>
          <div style={{ display: "flex", alignItems: "baseline", gap: 7, marginTop: 9 }}>
            <span style={{ font: `500 38px ${MONO}`, fontVariantNumeric: "tabular-nums",
              color: hot ? C.gold : C.mint, lineHeight: 1 }}>{(svc.budget * 100).toFixed(1)}</span>
            <span style={{ font: `400 12px ${MONO}`, color: C.muted }}>% left</span>
          </div>
          <div style={{ marginTop: 12 }}><Bar v={svc.budget} color={hot ? C.gold : C.mint} h={5} /></div>
          <div style={{ font: `400 10.5px ${MONO}`, color: hot ? C.rose : C.dim, marginTop: 8 }}>
            {hot ? `exhausted in ~${svc.eta} at current burn` : "no measurable burn"}
          </div>
        </div>
        <div style={{ flex: 1, minWidth: 360 }}>
          <Label style={{ marginBottom: 9 }}>Burn ladder · both windows must trip</Label>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(4,1fr)", gap: 8 }}>
            {ladder.map(([lw, sw, th, lv, sv, sev]) => {
              const trip = lv >= th && sv >= th;
              const armed = !trip && (lv >= th || sv >= th);
              const col = trip ? (sev === "page" ? C.rose : C.gold) : armed ? C.gold : C.dim;
              return (
                <div key={lw} style={{ border: `1px solid ${trip ? col : C.line}`, borderRadius: 3,
                  padding: "8px 9px", background: trip ? `${col}12` : armed ? `${C.gold}08` : "transparent" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span style={{ font: `500 10.5px ${MONO}`, color: trip ? col : C.muted }}>{lw}/{sw}</span>
                    <span style={{ width: 6, height: 6, borderRadius: "50%",
                      background: trip ? col : armed ? C.gold : "#1B2739",
                      boxShadow: trip ? `0 0 8px ${col}` : "none" }} />
                  </div>
                  <div style={{ font: `500 18px ${MONO}`, fontVariantNumeric: "tabular-nums",
                    color: trip ? C.text : C.dim, marginTop: 4 }}>{lv.toFixed(1)}
                    <span style={{ fontSize: 11, color: C.dim }}>x</span></div>
                  <div style={{ font: `400 9px ${MONO}`, color: C.dim, marginTop: 2 }}>
                    short {sv.toFixed(1)}x · fires {th}x</div>
                  <div style={{ font: `500 8.5px ${MONO}`, letterSpacing: "0.1em", marginTop: 5,
                    textTransform: "uppercase", color: trip ? col : C.dim }}>
                    {trip ? sev : armed ? "armed" : "clear"}</div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* golden signals */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(210px,1fr))", gap: 10 }}>
        {[["Throughput", sig.rate, "rps", C.ice, "prom", (v) => v.toFixed(0)],
          ["Error rate", sig.err, "%", hot ? C.rose : C.mint, "prom", (v) => (v * 100).toFixed(2)],
          ["Latency p99", sig.p99, "ms", hot ? C.rose : C.mint, "prom", (v) => v.toFixed(0)],
          ["Log volume", sig.logs, "lines/s", hot ? C.gold : C.mint, "loki", (v) => v.toFixed(0)],
        ].map(([k, d, u, c, ds, f]) => (
          <Panel key={k} pad={0}>
            <div style={{ padding: "11px 13px 2px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <Label>{k}</Label><DsBadge ds={ds} />
              </div>
              <div style={{ display: "flex", alignItems: "baseline", gap: 5, marginTop: 7 }}>
                <span style={{ font: `500 24px ${MONO}`, fontVariantNumeric: "tabular-nums", color: c }}>
                  {f(d[d.length - 1])}</span>
                <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>{u}</span>
              </div>
            </div>
            <div style={{ paddingTop: 8 }}>
              <Spark data={d} color={c} marker={hot ? DEPLOY : null} />
            </div>
          </Panel>
        ))}
      </div>

      {hot && (
        <div style={{ display: "flex", gap: 8, alignItems: "center",
          font: `400 10.5px ${MONO}`, color: C.muted }}>
          <span style={{ width: 10, height: 1, background: C.gold }} />
          03:13 · deploy v487 · m.okafor · "bump pgx, tune pool" · annotation from Prometheus
        </div>
      )}

      <div className="sre-layout-two" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <Panel title="Error patterns" ds="loki"
          note="Clustered by Loki's pattern parser. 11,324 lines become four distinct failures.">
          {PATTERNS.map((p) => (
            <div key={p.txt} style={{ display: "flex", gap: 10, padding: "6px 0",
              borderBottom: `1px solid rgba(34,48,71,.5)` }}>
              <span style={{ font: `500 11px ${MONO}`, fontVariantNumeric: "tabular-nums",
                color: p.lvl === "error" ? C.rose : C.gold, width: 44, textAlign: "right" }}>
                {p.n.toLocaleString()}</span>
              <span style={{ font: `400 10.5px/1.5 ${MONO}`, color: C.muted, flex: 1 }}>{p.txt}</span>
            </div>
          ))}
          <div style={{ marginTop: 10, font: `400 10px ${MONO}`, color: C.dim }}>
            {`{service="checkout"} | level=~"error|fatal" | pattern \`<_>\``}
          </div>
        </Panel>

        <Panel title="Slowest and failed traces" ds="tempo"
          note="Linked from log lines by derived trace_id — no copy-paste between tools.">
          <div style={{ display: "grid", gridTemplateColumns: "1.2fr 1.5fr .7fr .6fr",
            gap: 8, paddingBottom: 6, borderBottom: `1px solid ${C.line}` }}>
            {["trace", "root span", "duration", "spans"].map((h) => <Label key={h}>{h}</Label>)}
          </div>
          {TRACES.map((t) => (
            <div key={t.id} style={{ display: "grid", gridTemplateColumns: "1.2fr 1.5fr .7fr .6fr",
              gap: 8, padding: "8px 0", borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
              <span style={{ font: `400 10.5px ${MONO}`, color: C.ice, cursor: "pointer" }}>{t.id}</span>
              <span style={{ font: `400 10.5px ${MONO}`, color: C.muted }}>{t.root}</span>
              <span style={{ font: `400 10.5px ${MONO}`, color: t.status === "error" ? C.rose : C.muted,
                fontVariantNumeric: "tabular-nums" }}>{t.dur}ms</span>
              <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>{t.spans}</span>
            </div>
          ))}
        </Panel>
      </div>

    </div>
  );
}

/* --- Alerts ----------------------------------------------------------------- */
function Alerts({ can }) {
  const [acked, setAcked] = useState({});
  const grouped = useMemo(() => {
    const m = {};
    ALERTS.forEach((a) => { (m[a.service] ||= []).push(a); });
    return Object.entries(m);
  }, []);

  return (
    <div className="sre-layout-two" style={{ display: "grid", gridTemplateColumns: "1.7fr 1fr", gap: 10, alignItems: "start" }}>
      <div style={{ display: "grid", gap: 10 }}>
        <Panel title="Firing now" ds="am" pad={0}
          right={<span style={{ font: `400 10px ${MONO}`, color: C.dim }}>grouped by service</span>}
          note="Five alerts from one service is one problem. Every row carries its runbook link from the catalog.">
          {grouped.map(([service, list]) => (
            <div key={service} style={{ borderBottom: `1px solid ${C.line}` }}>
              <div style={{ padding: "7px 13px", background: C.panelHi, display: "flex",
                alignItems: "center", gap: 9 }}>
                <span style={{ font: `500 11.5px ${MONO}`, color: C.text }}>{service}</span>
                <span style={{ font: `400 10px ${MONO}`, color: C.dim }}>{list.length} firing</span>
                <div style={{ flex: 1 }} />
                <Btn disabled={!can("Editor")} title={can("Editor") ? "" : "Needs alerts:*#silence"}>
                  Silence group
                </Btn>
                <Btn kind="warn" disabled={!can("Editor")}>Declare incident</Btn>
              </div>
              {list.map((a) => {
                const isAck = acked[a.id] ?? a.acked;
                return (
                  <div key={a.id} style={{ padding: "10px 13px", display: "flex", gap: 11,
                    alignItems: "center", borderTop: `1px solid rgba(34,48,71,.5)` }}>
                    <Sev s={a.sev} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ font: `400 12px ${SANS}`, color: C.text }}>{a.summary}</div>
                      <div style={{ font: `400 10px ${MONO}`, color: C.dim, marginTop: 3 }}>
                        {a.rule} · firing {a.dur} · {a.owner}
                        {isAck && <span style={{ color: C.mint }}> · ack {isAck}</span>}
                      </div>
                    </div>
                    <Btn onClick={() => setAcked({ ...acked, [a.id]: "you" })}
                      disabled={!can("Editor") || !!isAck}>
                      {isAck ? "Acked" : "Ack"}
                    </Btn>
                    <Btn disabled={!can("Editor")}>Silence</Btn>
                    <Btn kind="primary" disabled={!can("Editor")}>Investigate</Btn>
                  </div>
                );
              })}
            </div>
          ))}
        </Panel>

        <Panel title="Alert quality · 30d" ds="pg"
          note="Actionable rate = firings where a human did something other than acknowledge. Under 30% belongs in a deletion review, not on the rotation.">
          <div style={{ display: "grid", gridTemplateColumns: "1.5fr .6fr .7fr .6fr 1fr .8fr",
            gap: 8, paddingBottom: 7, borderBottom: `1px solid ${C.line}` }}>
            {["alert", "fired", "median ack", "→ inc", "actionable", "owner"].map((h) =>
              <Label key={h}>{h}</Label>)}
          </div>
          {[...QUALITY].sort((a, b) => a.rate - b.rate).map((q) => {
            const bad = q.rate < 0.3;
            return (
              <div key={q.alert} style={{ display: "grid",
                gridTemplateColumns: "1.5fr .6fr .7fr .6fr 1fr .8fr", gap: 8, padding: "8px 0",
                borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
                <span style={{ font: `400 11px ${MONO}`, color: bad ? C.rose : C.text }}>{q.alert}</span>
                <span style={{ font: `400 11px ${MONO}`, color: C.muted }}>{q.fired}</span>
                <span style={{ font: `400 11px ${MONO}`, color: C.muted }}>{q.ack}</span>
                <span style={{ font: `400 11px ${MONO}`, color: C.muted }}>{q.inc}</span>
                <div style={{ display: "flex", gap: 7, alignItems: "center" }}>
                  <div style={{ flex: 1 }}><Bar v={q.rate} color={bad ? C.rose : C.mint} h={3} /></div>
                  <span style={{ font: `400 10px ${MONO}`, color: bad ? C.rose : C.mint, width: 28 }}>
                    {(q.rate * 100).toFixed(0)}%</span>
                </div>
                <span style={{ font: `400 10px ${MONO}`, color: C.dim }}>{q.owner}</span>
              </div>
            );
          })}
        </Panel>
      </div>

      <div style={{ display: "grid", gap: 10 }}>
        <Panel title="On call" ds="pg">
          {[["payments-primary", "Maya Okafor", "you", "4h 12m"],
            ["payments-secondary", "Sam Patel", "", "4h 12m"],
            ["platform-primary", "Jae Kim", "", "1d 4h"]].map(([rot, who, me, handoff]) => (
            <div key={rot} style={{ padding: "8px 0", borderBottom: `1px solid rgba(34,48,71,.5)` }}>
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>{rot}</span>
                <span style={{ font: `400 10px ${MONO}`, color: C.dim }}>handoff {handoff}</span>
              </div>
              <div style={{ font: `500 12px ${SANS}`, color: C.text, marginTop: 3 }}>
                {who}{me && <span style={{ color: C.ice, font: `400 10px ${MONO}` }}> · {me}</span>}
              </div>
            </div>
          ))}
          <div style={{ display: "flex", gap: 7, marginTop: 11 }}>
            <Btn disabled={!can("Editor")}>Request cover</Btn>
            <Btn disabled={!can("Editor")}>Page me instead</Btn>
          </div>
        </Panel>

        <Panel title="Active silences" ds="am"
          note="Silences over a week old, or with no reason given, are flagged. A permanent silence is a deleted alert nobody agreed to delete.">
          {SILENCES.map((s) => (
            <div key={s.matcher} style={{ padding: "8px 0",
              borderBottom: `1px solid rgba(34,48,71,.5)` }}>
              <div style={{ font: `400 10.5px ${MONO}`, color: s.stale ? C.gold : C.text }}>
                {s.matcher}</div>
              <div style={{ font: `400 10px ${MONO}`, color: C.dim, marginTop: 3 }}>
                {s.by} · expires {s.expires}
                {s.comment ? ` · ${s.comment}` : <span style={{ color: C.gold }}> · no reason given</span>}
              </div>
            </div>
          ))}
          <Btn disabled={!can("Editor")} style={{ marginTop: 11, width: "100%" }}>New silence</Btn>
        </Panel>

        <Panel title="Notification routing" ds="am"
          note="Generated from service tiers in the catalog. Adding a service never means editing Alertmanager.">
          <pre style={{ font: `400 10px/1.7 ${MONO}`, color: C.muted, margin: 0,
            whiteSpace: "pre-wrap" }}>{`route
├─ tier0-page      → pagerduty-critical
│                    group_wait 10s, repeat 1h
├─ tier[12]-page   → pagerduty-standard
├─ severity=ticket → tickets (webhook)
└─ default         → slack #sre-alerts

inhibit: page suppresses ticket
         on equal (service, slo)`}</pre>
        </Panel>
      </div>
    </div>
  );
}

/* --- Admin ---------------------------------------------------------------- */
function LLMProviderPanel() {
  const blank = {
    provider: "openai_compatible", base_url: "", model: "", enabled: true,
    api_key: "", clear_api_key: false, request_timeout_s: 120,
    connect_timeout_s: 10, max_retries: 2, retry_backoff_s: 0.5,
    max_output_tokens: 4096, temperature: 0.1, verify_tls: true,
    allowed_cidrs: "",
  };
  const [status, setStatus] = useState(null);
  const [form, setForm] = useState(blank);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState("");
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);

  const loadStatus = async () => {
    setLoading(true);
    try {
      const body = await apiFetch("/admin/llm");
      setStatus(body);
      if (body.provider) {
        setForm({
          ...blank, ...body.provider, api_key: "", clear_api_key: false,
          allowed_cidrs: (body.provider.allowed_cidrs || []).join(", "),
        });
      }
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { loadStatus(); }, []);
  const set = (key, value) => setForm((current) => ({ ...current, [key]: value }));

  const payload = () => ({
    provider: form.provider,
    base_url: form.base_url,
    model: form.model,
    enabled: form.enabled,
    api_key: form.api_key || null,
    clear_api_key: form.clear_api_key,
    request_timeout_s: Number(form.request_timeout_s),
    connect_timeout_s: Number(form.connect_timeout_s),
    max_retries: Number(form.max_retries),
    retry_backoff_s: Number(form.retry_backoff_s),
    max_output_tokens: Number(form.max_output_tokens),
    temperature: Number(form.temperature),
    verify_tls: form.verify_tls,
    allowed_cidrs: form.allowed_cidrs.split(",").map((item) => item.trim()).filter(Boolean),
  });

  const save = async () => {
    setSaving(true); setFeedback("");
    try {
      await apiFetch("/admin/llm", {
        method: "PUT", body: JSON.stringify(payload()),
      });
      setFeedback("Model provider saved. The copilot will reload it without a container restart.");
      setForm((current) => ({ ...current, api_key: "", clear_api_key: false }));
      await loadStatus();
      window.dispatchEvent(new Event("sreagent:llm-config-changed"));
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setSaving(false);
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setFeedback("");
    try {
      const body = await apiFetch("/admin/llm/test", { method: "POST" });
      const modelState = body.model_available === false ? "model not listed" : "model available";
      setFeedback(`Connected in ${body.latency_ms}ms · ${modelState}`);
      await loadStatus();
    } catch (error) {
      setFeedback(`Connection failed · ${error.message}`);
    } finally {
      setTesting(false);
    }
  };

  const configured = status?.configured === true;
  const statusColor = configured ? C.mint : C.gold;

  return (
    <Panel title="LLM provider" style={{ gridColumn: "span 2" }}
      right={
        <span style={{ font: `500 9.5px ${MONO}`, color: statusColor }}>
          {loading ? "checking…" : configured ? "configured" : "needs configuration"}
        </span>
      }
      note="Settings are stored in Postgres. The API key is encrypted before storage and is never returned to the browser.">
      <div style={{ display: "grid", gridTemplateColumns: ".8fr 1.7fr 1.2fr", gap: 10 }}>
        <Field label="provider"><SelectInput value={form.provider}
          onChange={(event) => set("provider", event.target.value)}>
          {["openai_compatible","openai","openrouter","vllm","nim","ollama","anthropic"]
            .map((provider) => <option key={provider}>{provider}</option>)}
        </SelectInput></Field>
        <Field label="custom base URL"><TextInput value={form.base_url}
          placeholder="https://provider.example.com/v1"
          onChange={(event) => set("base_url", event.target.value)} /></Field>
        <Field label="model"><TextInput value={form.model}
          placeholder="your-tool-capable-model"
          onChange={(event) => set("model", event.target.value)} /></Field>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1fr .7fr .7fr .7fr", gap: 10,
        marginTop: 11 }}>
        <Field label="provider API key"><TextInput type="password" value={form.api_key}
          autoComplete="new-password"
          placeholder={status?.provider?.api_key_configured ? "Configured; blank preserves it" : "Required unless using Ollama"}
          onChange={(event) => set("api_key", event.target.value)} /></Field>
        <Field label="allowed private CIDRs"><TextInput value={form.allowed_cidrs}
          placeholder="10.1.16.12/32"
          onChange={(event) => set("allowed_cidrs", event.target.value)} /></Field>
        <Field label="request timeout"><TextInput type="number" value={form.request_timeout_s}
          onChange={(event) => set("request_timeout_s", event.target.value)} /></Field>
        <Field label="connect timeout"><TextInput type="number" value={form.connect_timeout_s}
          onChange={(event) => set("connect_timeout_s", event.target.value)} /></Field>
        <Field label="retries"><TextInput type="number" value={form.max_retries}
          onChange={(event) => set("max_retries", event.target.value)} /></Field>
      </div>
      <div style={{ display: "flex", gap: 18, alignItems: "center", marginTop: 12 }}>
        <Check checked={form.enabled} onChange={(value) => set("enabled", value)}>enabled</Check>
        <Check checked={form.verify_tls} onChange={(value) => set("verify_tls", value)}>verify TLS</Check>
        {status?.provider?.api_key_configured && <Check checked={form.clear_api_key}
          onChange={(value) => set("clear_api_key", value)}>clear stored API key</Check>}
        <Btn disabled={testing || !configured} onClick={testConnection}
          style={{ marginLeft: "auto" }}>{testing ? "Testing…" : "Test connection"}</Btn>
        <Btn kind="primary" disabled={saving || !form.base_url || !form.model}
          onClick={save}>{saving ? "Saving…" : "Save provider"}</Btn>
      </div>
      <div style={{ marginTop: 10 }}><Feedback value={feedback} /></div>
    </Panel>
  );
}

const Field = ({ label, children, wide }) => (
  <label style={{ display: "block", minWidth: 0, gridColumn: wide ? "1 / -1" : undefined }}>
    <Label style={{ marginBottom: 6 }}>{label}</Label>
    {children}
  </label>
);

const TextInput = (props) => <input {...props} className={`sre-input ${props.className || ""}`}
  style={{ ...inputStyle, ...(props.style || {}) }} />;
const TextArea = (props) => (
  <textarea {...props} className={`sre-input ${props.className || ""}`}
    style={{ ...inputStyle, resize: "vertical", minHeight: 72,
    lineHeight: 1.5, ...(props.style || {}) }} />
);
const SelectInput = (props) => (
  <select {...props} className={`sre-input ${props.className || ""}`}
    style={{ ...inputStyle, appearance: "auto", ...(props.style || {}) }} />
);
const Check = ({ checked, onChange, children }) => (
  <label style={{ display: "flex", gap: 7, alignItems: "center",
    font: `400 10.5px ${MONO}`, color: C.muted, cursor: "pointer" }}>
    <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
    {children}
  </label>
);

function Feedback({ value }) {
  if (!value) return null;
  const good = /saved|healthy|delivered|created|registered|updated|copied|rotated|enabled|connected/i.test(value);
  return <div style={{ padding: "8px 10px", border: `1px solid ${good ? C.mint : C.gold}44`,
    background: `${good ? C.mint : C.gold}0D`, color: good ? C.mint : C.gold,
    borderRadius: 3, font: `400 10.5px/1.5 ${MONO}` }}>{value}</div>;
}

const blankConnection = {
  uid: "", kind: "prometheus", name: "", url: "", description: "",
  enabled: true, is_default: false, timeout_s: 10, headers: "{}",
  multi_tenant_header: "", tls_verify: true, ca_pem: "", clear_custom_ca: false,
  allowed_cidrs: "",
  auth_type: "none", username: "", secret: "", secret_headers: "{}",
  replace_credentials: true, clear_secrets: false,
};

function connectionForm(item) {
  if (!item) return { ...blankConnection };
  return {
    ...blankConnection, ...item,
    headers: JSON.stringify(item.headers || {}, null, 2),
    allowed_cidrs: (item.allowed_cidrs || []).join(", "),
    auth_type: item.auth_type || "none",
    multi_tenant_header: item.multi_tenant_header || "",
    replace_credentials: false,
    clear_secrets: false,
    ca_pem: "",
  };
}

function ConnectionsPanel() {
  const [items, setItems] = useState([]);
  const [form, setForm] = useState(null);
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState("");

  const load = async () => {
    try { setItems(await apiFetch("/admin/connections")); }
    catch (error) { setFeedback(error.message); }
  };
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 15000);
    return () => window.clearInterval(timer);
  }, []);
  const set = (key, value) => setForm((current) => ({ ...current, [key]: value }));

  const payload = () => {
    const value = {
      uid: form.uid, kind: form.kind, name: form.name, url: form.url,
      description: form.description, enabled: form.enabled, is_default: form.is_default,
      timeout_s: Number(form.timeout_s), headers: JSON.parse(form.headers || "{}"),
      multi_tenant_header: form.multi_tenant_header || null,
      allowed_cidrs: form.allowed_cidrs.split(",").map((item) => item.trim()).filter(Boolean),
      tls: { verify: form.tls_verify, ca_pem: form.ca_pem || null },
      clear_custom_ca: form.clear_custom_ca,
      clear_secrets: form.clear_secrets,
    };
    if (!editing || form.replace_credentials) {
      value.auth = { kind: form.auth_type };
      if (form.auth_type === "basic") {
        value.auth.username = form.username;
        value.auth.password = form.secret;
      } else if (form.auth_type === "bearer") {
        value.auth.bearer_token = form.secret;
      } else if (form.auth_type === "custom_headers") {
        value.auth.secret_headers = JSON.parse(form.secret_headers || "{}");
      }
    }
    return value;
  };

  const save = async () => {
    setBusy("save"); setFeedback("");
    try {
      await apiFetch(`/admin/connections${editing ? `/${editing}` : ""}`, {
        method: editing ? "PUT" : "POST", body: JSON.stringify(payload()),
      });
      setFeedback(`Connection ${editing ? "saved" : "created"}.`);
      setForm(null); setEditing(null); await load();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };
  const test = async (item) => {
    setBusy(item.id); setFeedback("");
    try {
      const result = await apiFetch(`/admin/connections/${item.id}/test`, { method: "POST" });
      setFeedback(`${result.ok ? "Healthy" : "Unhealthy"} · ${result.message} · ${result.latency_ms}ms`);
      await load();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };
  const makeDefault = async (item) => {
    setBusy(item.id);
    try {
      await apiFetch(`/admin/connections/${item.id}/default`, { method: "POST" });
      setFeedback(`${item.name} is now the default ${item.kind} connection.`);
      await load();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };
  const remove = async (item) => {
    if (!window.confirm(`Delete ${item.name}? Stored credentials will be removed.`)) return;
    setBusy(item.id);
    try {
      await apiFetch(`/admin/connections/${item.id}`, { method: "DELETE" });
      setFeedback(`${item.name} deleted.`); await load();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };

  return (
    <div style={{ display: "grid", gap: 10 }}>
      <Panel title="Managed connections" ds="pg"
        right={<Btn kind="primary" onClick={() => { setEditing(null); setForm(connectionForm()); }}>
          Add connection</Btn>}
        note="The API container performs every test and query. Credentials are encrypted and only redacted metadata returns to this page.">
        <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr .8fr .7fr auto",
          gap: 8, paddingBottom: 7, borderBottom: `1px solid ${C.line}` }}>
          {["source", "base URL", "health", "default", "actions"].map((h) => <Label key={h}>{h}</Label>)}
        </div>
        {items.length === 0 && <div style={{ padding: "18px 0", color: C.dim,
          font: `400 11px ${MONO}` }}>No connections yet. Add your existing telemetry stack.</div>}
        {items.map((item) => {
          const color = item.health_status === "healthy" ? C.mint
            : item.health_status === "unhealthy" ? C.rose : C.dim;
          return <div key={item.id} style={{ display: "grid",
            gridTemplateColumns: "1fr 2fr .8fr .7fr auto", gap: 8, padding: "9px 0",
            borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
            <div>
              <div style={{ font: `500 11.5px ${MONO}`, color: C.text }}>{item.name}</div>
              <div style={{ font: `400 9.5px ${MONO}`, color: C.dim, marginTop: 2 }}>
                {item.kind} · {item.auth_type}{item.credentials_configured ? " · secret" : ""}
              </div>
            </div>
            <span title={item.url} style={{ font: `400 10.5px ${MONO}`, color: C.muted,
              overflow: "hidden", whiteSpace: "nowrap", textOverflow: "ellipsis" }}>{item.url}</span>
            <span title={item.health_message || ""} style={{ font: `400 10px ${MONO}`, color }}>
              ● {item.health_status}{item.last_latency_ms != null ? ` · ${item.last_latency_ms}ms` : ""}
            </span>
            <span style={{ font: `400 10px ${MONO}`, color: item.is_default ? C.ice : C.dim }}>
              {item.is_default ? "default" : "—"}</span>
            <div style={{ display: "flex", gap: 5, justifyContent: "flex-end" }}>
              {item.kind === "grafana" && <Btn onClick={() =>
                window.open(item.url, "_blank", "noopener,noreferrer")}>Open</Btn>}
              <Btn disabled={busy === item.id} onClick={() => test(item)}>Test</Btn>
              {!item.is_default && <Btn disabled={!item.enabled || busy === item.id}
                onClick={() => makeDefault(item)}>Default</Btn>}
              <Btn onClick={() => { setEditing(item.id); setForm(connectionForm(item)); }}>Edit</Btn>
              <Btn disabled={busy === item.id} onClick={() => remove(item)}
                style={{ color: C.rose }}>Delete</Btn>
            </div>
          </div>;
        })}
      </Panel>
      <Feedback value={feedback} />

      {form && <Panel title={editing ? "Edit connection" : "New connection"}
        right={<Btn onClick={() => { setForm(null); setEditing(null); }}>Cancel</Btn>}>
        <div style={{ display: "grid", gridTemplateColumns: ".8fr 1fr 1.2fr 2fr", gap: 10 }}>
          <Field label="type"><SelectInput value={form.kind} onChange={(e) => set("kind", e.target.value)}>
            {["prometheus","loki","tempo","alertmanager","clickhouse","grafana"].map((kind) =>
              <option key={kind}>{kind}</option>)}</SelectInput></Field>
          <Field label="uid"><TextInput value={form.uid} placeholder="prod-prometheus"
            onChange={(e) => set("uid", e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ""))} /></Field>
          <Field label="display name"><TextInput value={form.name}
            onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label="base URL"><TextInput value={form.url} placeholder="http://10.1.16.12:9090"
            onChange={(e) => set("url", e.target.value)} /></Field>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1.3fr .6fr .8fr 1fr 1.2fr", gap: 10, marginTop: 10 }}>
          <Field label="description"><TextInput value={form.description}
            onChange={(e) => set("description", e.target.value)} /></Field>
          <Field label="timeout seconds"><TextInput type="number" min="1" max="60" value={form.timeout_s}
            onChange={(e) => set("timeout_s", e.target.value)} /></Field>
          <Field label="authentication"><SelectInput value={form.auth_type}
            disabled={editing && !form.replace_credentials}
            onChange={(e) => set("auth_type", e.target.value)}>
            {["none","basic","bearer","custom_headers"].map((kind) => <option key={kind}>{kind}</option>)}
          </SelectInput></Field>
          <Field label="tenant header value"><TextInput value={form.multi_tenant_header}
            placeholder="optional X-Scope-OrgID"
            onChange={(e) => set("multi_tenant_header", e.target.value)} /></Field>
          <Field label="allowed private CIDRs"><TextInput value={form.allowed_cidrs}
            placeholder="10.1.16.12/32"
            onChange={(e) => set("allowed_cidrs", e.target.value)} /></Field>
        </div>
        {editing && <div style={{ display: "flex", gap: 18, marginTop: 10 }}>
          <Check checked={form.replace_credentials} onChange={(v) => {
            setForm((current) => ({ ...current, replace_credentials: v,
              clear_secrets: v ? false : current.clear_secrets }));
          }}>
            replace stored credentials</Check>
          <Check checked={form.clear_secrets} onChange={(v) => {
            setForm((current) => ({ ...current, clear_secrets: v,
              replace_credentials: v ? false : current.replace_credentials }));
          }}>
            clear stored credentials</Check>
        </div>}
        {(!editing || form.replace_credentials) && form.auth_type !== "none" &&
          <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: 10, marginTop: 10 }}>
            {form.auth_type === "basic" && <Field label="username"><TextInput value={form.username}
              onChange={(e) => set("username", e.target.value)} /></Field>}
            {["basic","bearer"].includes(form.auth_type) && <Field label={form.auth_type === "basic" ? "password" : "bearer token"}>
              <TextInput type="password" autoComplete="new-password" value={form.secret}
                onChange={(e) => set("secret", e.target.value)} /></Field>}
            {form.auth_type === "custom_headers" && <Field label="secret headers JSON" wide>
              <TextArea value={form.secret_headers}
                onChange={(e) => set("secret_headers", e.target.value)} /></Field>}
          </div>}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginTop: 10 }}>
          <Field label="public headers JSON"><TextArea value={form.headers}
            onChange={(e) => set("headers", e.target.value)} /></Field>
          <Field label="custom CA PEM (optional)"><TextArea value={form.ca_pem}
            placeholder={editing && form.custom_ca_configured ? "A custom CA is stored; leave blank to preserve it." : ""}
            onChange={(e) => set("ca_pem", e.target.value)} /></Field>
        </div>
        <div style={{ display: "flex", gap: 18, alignItems: "center", marginTop: 11 }}>
          <Check checked={form.enabled} onChange={(v) => set("enabled", v)}>enabled</Check>
          <Check checked={form.is_default} onChange={(v) => set("is_default", v)}>default for this type</Check>
          <Check checked={form.tls_verify} onChange={(v) => set("tls_verify", v)}>verify TLS</Check>
          {editing && form.custom_ca_configured && <Check checked={form.clear_custom_ca}
            onChange={(v) => set("clear_custom_ca", v)}>remove custom CA</Check>}
          <Btn kind="primary" disabled={busy === "save"} onClick={save} style={{ marginLeft: "auto" }}>
            {busy === "save" ? "Saving…" : "Save connection"}</Btn>
        </div>
      </Panel>}
    </div>
  );
}

const blankChannel = {
  uid: "", name: "", url: "", method: "POST", enabled: true,
  content_type: "application/json", headers: "{}", body_template:
    '{"status": {{ status | json }}, "receiver": {{ receiver | json }}, "labels": {{ commonLabels | json }}, "annotations": {{ commonAnnotations | json }}, "alerts": {{ alerts | json }}}',
  timeout_s: 10, max_retries: 2, retry_backoff_s: 1, success_codes: "200,201,202,204",
  allowed_cidrs: "",
  tls_verify: true, ca_pem: "", auth_type: "none", username: "", secret: "",
  secret_headers: "{}", hmac_secret: "", replace_credentials: true, clear_secrets: false,
  clear_custom_ca: false,
};

function channelForm(item) {
  if (!item) return { ...blankChannel };
  return {
    ...blankChannel, ...item, headers: JSON.stringify(item.headers || {}, null, 2),
    success_codes: (item.success_codes || []).join(","), replace_credentials: false,
    allowed_cidrs: (item.allowed_cidrs || []).join(", "),
    url: "", ca_pem: "", hmac_secret: "",
  };
}

function AlertManagementPanel({ user }) {
  const [channels, setChannels] = useState([]);
  const [routes, setRoutes] = useState([]);
  const [deliveries, setDeliveries] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [silences, setSilences] = useState([]);
  const [alertConfig, setAlertConfig] = useState({
    webhook_enabled: false,
    webhook_org: user.org?.slug || "main",
    webhook_path: `/v1/integrations/alertmanager/${user.org?.slug || "main"}`,
  });
  const [channel, setChannel] = useState(null);
  const [channelId, setChannelId] = useState(null);
  const [route, setRoute] = useState(null);
  const [routeId, setRouteId] = useState(null);
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState("");

  const loadControl = async () => {
    try {
      const [c, r, d, config] = await Promise.all([
        apiFetch("/admin/alert-channels"), apiFetch("/admin/alert-routes"),
        apiFetch("/admin/alert-deliveries?limit=50"),
        apiFetch("/admin/alerting-settings"),
      ]);
      setChannels(c); setRoutes(r); setDeliveries(d); setAlertConfig(config);
    } catch (error) { setFeedback(error.message); }
  };
  const loadAlertmanager = async () => {
    try {
      const [a, s] = await Promise.all([apiFetch("/alerting/alerts"), apiFetch("/alerting/silences")]);
      setAlerts(a || []); setSilences((s || []).filter((item) => item.status?.state !== "expired"));
    } catch (error) { setFeedback(error.message); }
  };
  useEffect(() => { loadControl(); loadAlertmanager(); }, []);
  const cset = (key, value) => setChannel((current) => ({ ...current, [key]: value }));
  const rset = (key, value) => setRoute((current) => ({ ...current, [key]: value }));

  const channelPayload = () => {
    const value = {
      uid: channel.uid, name: channel.name, url: channel.url || null, method: channel.method,
      enabled: channel.enabled, content_type: channel.content_type,
      headers: JSON.parse(channel.headers || "{}"), body_template: channel.body_template,
      timeout_s: Number(channel.timeout_s), max_retries: Number(channel.max_retries),
      retry_backoff_s: Number(channel.retry_backoff_s),
      success_codes: channel.success_codes.split(",").map((v) => Number(v.trim())).filter(Boolean),
      allowed_cidrs: channel.allowed_cidrs.split(",").map((item) => item.trim()).filter(Boolean),
      tls: { verify: channel.tls_verify, ca_pem: channel.ca_pem || null },
      clear_secrets: channel.clear_secrets, clear_custom_ca: channel.clear_custom_ca,
    };
    if (channel.hmac_secret) value.hmac_secret = channel.hmac_secret;
    if (!channelId || channel.replace_credentials) {
      value.auth = { kind: channel.auth_type };
      if (channel.auth_type === "basic") {
        value.auth.username = channel.username; value.auth.password = channel.secret;
      } else if (channel.auth_type === "bearer") value.auth.bearer_token = channel.secret;
      else if (channel.auth_type === "custom_headers") {
        value.auth.secret_headers = JSON.parse(channel.secret_headers || "{}");
      }
    }
    return value;
  };
  const saveChannel = async () => {
    setBusy("channel-save"); setFeedback("");
    try {
      await apiFetch(`/admin/alert-channels${channelId ? `/${channelId}` : ""}`, {
        method: channelId ? "PUT" : "POST", body: JSON.stringify(channelPayload()),
      });
      setFeedback(`Notification channel ${channelId ? "saved" : "created"}.`);
      setChannel(null); setChannelId(null); await loadControl();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };
  const testChannel = async (item) => {
    setBusy(item.id); setFeedback("");
    try {
      const result = await apiFetch(`/admin/alert-channels/${item.id}/test`, { method: "POST" });
      setFeedback(`${result.ok ? "Delivered" : result.status} · ${result.message} · ${result.latency_ms}ms`);
      await loadControl();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };
  const removeChannel = async (item) => {
    if (!window.confirm(`Delete notification channel ${item.name}?`)) return;
    try {
      await apiFetch(`/admin/alert-channels/${item.id}`, { method: "DELETE" });
      setFeedback(`${item.name} deleted.`); await loadControl();
    } catch (error) { setFeedback(error.message); }
  };
  const saveRoute = async () => {
    setBusy("route-save"); setFeedback("");
    try {
      const value = {
        name: route.name, enabled: route.enabled, priority: Number(route.priority),
        matchers: JSON.parse(route.matchers || "[]"), channel_ids: route.channel_ids,
        continue: route.continue,
      };
      await apiFetch(`/admin/alert-routes${routeId ? `/${routeId}` : ""}`, {
        method: routeId ? "PUT" : "POST", body: JSON.stringify(value),
      });
      setFeedback(`Alert route ${routeId ? "saved" : "created"}.`);
      setRoute(null); setRouteId(null); await loadControl();
    } catch (error) { setFeedback(error.message); }
    finally { setBusy(""); }
  };
  const removeRoute = async (item) => {
    if (!window.confirm(`Delete route ${item.name}?`)) return;
    try {
      await apiFetch(`/admin/alert-routes/${item.id}`, { method: "DELETE" });
      setFeedback(`${item.name} deleted.`); await loadControl();
    } catch (error) { setFeedback(error.message); }
  };
  const silenceAlert = async (item) => {
    const labels = item.labels || {};
    const names = ["alertname", "service", "instance"].filter((name) => labels[name]);
    if (!names.length) { setFeedback("This alert has no safe identifying labels."); return; }
    if (!window.confirm(`Silence ${names.map((n) => `${n}=${labels[n]}`).join(", ")} for one hour?`)) return;
    const starts = new Date(), ends = new Date(starts.getTime() + 60 * 60 * 1000);
    try {
      await apiFetch("/alerting/silences", { method: "POST", body: JSON.stringify({
        matchers: names.map((name) => ({ name, value: labels[name], isRegex: false, isEqual: true })),
        startsAt: starts.toISOString(), endsAt: ends.toISOString(),
        createdBy: user.login, comment: "Created from SREAgent alert management",
      }) });
      setFeedback("One-hour silence created."); await loadAlertmanager();
    } catch (error) { setFeedback(error.message); }
  };
  const expireSilence = async (item) => {
    try {
      await apiFetch(`/alerting/silences/${item.id}`, { method: "DELETE" });
      setFeedback("Silence expired."); await loadAlertmanager();
    } catch (error) { setFeedback(error.message); }
  };

  return <div style={{ display: "grid", gap: 10 }}>
    <div className="sre-layout-two" style={{ display: "grid", gridTemplateColumns: "1.45fr 1fr", gap: 10 }}>
      <Panel title="Live Alertmanager alerts" ds="am"
        right={<Btn onClick={loadAlertmanager}>Refresh</Btn>}
        note="Alert state and silences are read from the default managed Alertmanager connection.">
        {alerts.length === 0 && <div style={{ color: C.dim, font: `400 11px ${MONO}` }}>
          No firing alerts, or Alertmanager is not connected.</div>}
        {alerts.slice(0, 12).map((item, index) => {
          const labels = item.labels || {};
          return <div key={item.fingerprint || index} style={{ display: "flex", gap: 10,
            padding: "9px 0", borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
            <Sev s={labels.severity === "page" || labels.severity === "critical" ? "page" : "ticket"} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ font: `500 11.5px ${MONO}`, color: C.text }}>
                {labels.alertname || "unnamed alert"} · {labels.service || labels.instance || "unknown target"}</div>
              <div style={{ font: `400 10.5px ${SANS}`, color: C.muted, marginTop: 3 }}>
                {item.annotations?.summary || item.annotations?.description || "No summary"}</div>
            </div>
            <Btn onClick={() => silenceAlert(item)}>Silence 1h</Btn>
          </div>;
        })}
      </Panel>
      <Panel title="Active silences" ds="am">
        {silences.length === 0 && <div style={{ color: C.dim, font: `400 11px ${MONO}` }}>No active silences.</div>}
        {silences.slice(0, 10).map((item) => <div key={item.id} style={{ padding: "8px 0",
          borderBottom: `1px solid rgba(34,48,71,.5)` }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <span style={{ flex: 1, font: `400 10px ${MONO}`, color: C.text }}>
              {(item.matchers || []).map((m) => `${m.name}${m.isRegex ? "=~" : "="}"${m.value}"`).join(", ")}</span>
            <Btn onClick={() => expireSilence(item)}>Expire</Btn>
          </div>
          <div style={{ font: `400 9.5px ${MONO}`, color: C.dim, marginTop: 3 }}>
            {item.createdBy} · {item.comment} · until {item.endsAt ? new Date(item.endsAt).toLocaleString() : "unknown"}</div>
        </div>)}
      </Panel>
    </div>
    <Feedback value={feedback} />

    <Panel title="HTTP notification channels" ds="pg"
      right={<Btn kind="primary" onClick={() => { setChannelId(null); setChannel(channelForm()); }}>Add channel</Btn>}
      note="A channel is a bounded HTTP request—not a shell command. Redirects are blocked, retries are bounded, and each delivery has an idempotency key.">
      {channels.length === 0 && <div style={{ color: C.dim, font: `400 11px ${MONO}` }}>
        No custom notification channels.</div>}
      {channels.map((item) => {
        const color = item.health_status === "healthy" ? C.mint
          : item.health_status === "unhealthy" ? C.rose : C.dim;
        return <div key={item.id} style={{ display: "grid",
          gridTemplateColumns: "1fr 2fr .8fr auto", gap: 8, padding: "9px 0",
          borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
          <div><div style={{ font: `500 11.5px ${MONO}` }}>{item.name}</div>
            <div style={{ font: `400 9.5px ${MONO}`, color: C.dim }}>{item.method} · {item.auth_type}
              {item.signing_configured ? " · HMAC" : ""}</div></div>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
            font: `400 10.5px ${MONO}`, color: C.muted }}>{item.url}</span>
          <span style={{ font: `400 10px ${MONO}`, color }}>● {item.health_status}</span>
          <div style={{ display: "flex", gap: 5 }}>
            <Btn disabled={busy === item.id} onClick={() => testChannel(item)}>Send test</Btn>
            <Btn onClick={() => { setChannelId(item.id); setChannel(channelForm(item)); }}>Edit</Btn>
            <Btn onClick={() => removeChannel(item)} style={{ color: C.rose }}>Delete</Btn>
          </div>
        </div>;
      })}
    </Panel>

    {channel && <Panel title={channelId ? "Edit HTTP channel" : "New HTTP channel"}
      right={<Btn onClick={() => { setChannel(null); setChannelId(null); }}>Cancel</Btn>}>
      <div style={{ display: "grid", gridTemplateColumns: ".8fr 1.2fr .7fr 2fr", gap: 10 }}>
        <Field label="uid"><TextInput value={channel.uid}
          onChange={(e) => cset("uid", e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ""))} /></Field>
        <Field label="name"><TextInput value={channel.name} onChange={(e) => cset("name", e.target.value)} /></Field>
        <Field label="method"><SelectInput value={channel.method} onChange={(e) => cset("method", e.target.value)}>
          {["POST","PUT","PATCH"].map((v) => <option key={v}>{v}</option>)}</SelectInput></Field>
        <Field label="destination URL"><TextInput value={channel.url}
          placeholder={channelId
            ? `${channels.find((item) => item.id === channelId)?.url || "Encrypted destination"}; blank preserves it`
            : "https://hooks.example.net/alerts"}
          onChange={(e) => cset("url", e.target.value)} /></Field>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr .5fr .5fr .5fr .8fr 1.2fr", gap: 10, marginTop: 10 }}>
        <Field label="content type"><TextInput value={channel.content_type}
          onChange={(e) => cset("content_type", e.target.value)} /></Field>
        <Field label="timeout"><TextInput type="number" value={channel.timeout_s}
          onChange={(e) => cset("timeout_s", e.target.value)} /></Field>
        <Field label="retries"><TextInput type="number" value={channel.max_retries}
          onChange={(e) => cset("max_retries", e.target.value)} /></Field>
        <Field label="backoff"><TextInput type="number" value={channel.retry_backoff_s}
          onChange={(e) => cset("retry_backoff_s", e.target.value)} /></Field>
        <Field label="success status codes"><TextInput value={channel.success_codes}
          onChange={(e) => cset("success_codes", e.target.value)} /></Field>
        <Field label="allowed private CIDRs"><TextInput value={channel.allowed_cidrs}
          placeholder="10.1.16.12/32"
          onChange={(e) => cset("allowed_cidrs", e.target.value)} /></Field>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: 10, marginTop: 10 }}>
        <Field label="authentication"><SelectInput value={channel.auth_type}
          disabled={channelId && !channel.replace_credentials}
          onChange={(e) => cset("auth_type", e.target.value)}>
          {["none","basic","bearer","custom_headers"].map((v) => <option key={v}>{v}</option>)}
        </SelectInput></Field>
        <Field label="HMAC signing secret (optional)"><TextInput type="password"
          placeholder={channelId && channel.signing_configured ? "Configured; leave blank to preserve" : ""}
          value={channel.hmac_secret} onChange={(e) => cset("hmac_secret", e.target.value)} /></Field>
      </div>
      {channelId && <div style={{ display: "flex", gap: 18, marginTop: 10 }}>
        <Check checked={channel.replace_credentials} onChange={(v) => {
          setChannel((current) => ({ ...current, replace_credentials: v,
            clear_secrets: v ? false : current.clear_secrets }));
        }}>
          replace stored credentials</Check>
        <Check checked={channel.clear_secrets} onChange={(v) => {
          setChannel((current) => ({ ...current, clear_secrets: v,
            replace_credentials: v ? false : current.replace_credentials,
            hmac_secret: v ? "" : current.hmac_secret }));
        }}>
          clear authentication and signing secrets</Check>
      </div>}
      {(!channelId || channel.replace_credentials) && channel.auth_type !== "none" &&
        <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: 10, marginTop: 10 }}>
          {channel.auth_type === "basic" && <Field label="username"><TextInput value={channel.username}
            onChange={(e) => cset("username", e.target.value)} /></Field>}
          {["basic","bearer"].includes(channel.auth_type) && <Field label={channel.auth_type === "basic" ? "password" : "bearer token"}>
            <TextInput type="password" value={channel.secret}
              onChange={(e) => cset("secret", e.target.value)} /></Field>}
          {channel.auth_type === "custom_headers" && <Field label="secret headers JSON" wide>
            <TextArea value={channel.secret_headers}
              onChange={(e) => cset("secret_headers", e.target.value)} /></Field>}
        </div>}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr 1fr", gap: 10, marginTop: 10 }}>
        <Field label="public headers JSON"><TextArea value={channel.headers}
          onChange={(e) => cset("headers", e.target.value)} /></Field>
        <Field label="body template"><TextArea value={channel.body_template} style={{ minHeight: 104 }}
          onChange={(e) => cset("body_template", e.target.value)} /></Field>
        <Field label="custom CA PEM"><TextArea value={channel.ca_pem}
          placeholder={channelId && channel.custom_ca_configured ? "Stored; blank preserves it" : ""}
          onChange={(e) => cset("ca_pem", e.target.value)} /></Field>
      </div>
      <div style={{ marginTop: 10, padding: 10, background: "#0A1018",
        border: `1px solid ${C.line}`, borderRadius: 3 }}>
        <Label style={{ marginBottom: 6 }}>redacted curl preview</Label>
        <code style={{ font: `400 10px/1.5 ${MONO}`, color: C.mint, overflowWrap: "anywhere" }}>
          {`curl --fail-with-body --request ${channel.method} --header 'Content-Type: ${channel.content_type}' --header 'Authorization: <redacted>' --data '<rendered alert payload>' '${channel.url || "<encrypted destination>"}'`}
        </code>
      </div>
      <div style={{ display: "flex", gap: 18, marginTop: 11, alignItems: "center" }}>
        <Check checked={channel.enabled} onChange={(v) => cset("enabled", v)}>enabled</Check>
        <Check checked={channel.tls_verify} onChange={(v) => cset("tls_verify", v)}>verify TLS</Check>
        {channelId && channel.custom_ca_configured && <Check checked={channel.clear_custom_ca}
          onChange={(v) => cset("clear_custom_ca", v)}>remove custom CA</Check>}
        <Btn kind="primary" disabled={busy === "channel-save"} onClick={saveChannel}
          style={{ marginLeft: "auto" }}>Save channel</Btn>
      </div>
    </Panel>}

    <div className="sre-layout-two" style={{ display: "grid", gridTemplateColumns: "1.2fr 1fr", gap: 10 }}>
      <Panel title="Alert routes" ds="pg"
        right={<Btn kind="primary" disabled={!channels.length} onClick={() => {
          setRouteId(null); setRoute({ name: "", enabled: true, priority: 100,
            matchers: '[{"name":"severity","value":"page","is_regex":false,"is_equal":true}]',
            channel_ids: channels.length ? [channels[0].id] : [], continue: false });
        }}>Add route</Btn>}>
        {routes.length === 0 && <div style={{ color: C.dim, font: `400 11px ${MONO}` }}>
          No routes. Inbound alerts will be recorded but not delivered.</div>}
        {routes.map((item) => <div key={item.id} style={{ display: "grid",
          gridTemplateColumns: ".5fr 1.2fr 1.8fr auto", gap: 8, padding: "8px 0",
          borderBottom: `1px solid rgba(34,48,71,.5)`, alignItems: "center" }}>
          <span style={{ font: `400 10px ${MONO}`, color: C.dim }}>P{item.priority}</span>
          <span style={{ font: `500 11px ${MONO}` }}>{item.name}</span>
          <span style={{ font: `400 9.5px ${MONO}`, color: C.muted }}>
            {item.matchers.length ? item.matchers.map((m) => `${m.name}${m.is_regex ? "=~" : "="}${m.value}`).join(" · ") : "match all"}
            {" → "}{item.channel_ids.length} channel{item.channel_ids.length === 1 ? "" : "s"}</span>
          <div style={{ display: "flex", gap: 5 }}>
            <Btn onClick={() => { setRouteId(item.id); setRoute({ ...item,
              matchers: JSON.stringify(item.matchers, null, 2) }); }}>Edit</Btn>
            <Btn onClick={() => removeRoute(item)} style={{ color: C.rose }}>Delete</Btn>
          </div>
        </div>)}
      </Panel>
      <Panel title="Inbound Alertmanager webhook" ds="am"
        note="Configure Alertmanager to send an additional webhook here. Native paging routes stay independent, so alerting survives a SREAgent outage.">
        <Label style={{ marginBottom: 6 }}>URL</Label>
        <code style={{ display: "block", padding: 9, background: "#0A1018",
          border: `1px solid ${C.line}`, color: C.ice, font: `400 10px ${MONO}`,
          overflowWrap: "anywhere" }}>
          {`${window.location.origin}/api${alertConfig.webhook_path}`}
        </code>
        <div style={{ font: `400 10.5px/1.6 ${SANS}`, color: C.muted, marginTop: 10 }}>
          The bundled stack generates a bearer token once and mounts it into both
          Alertmanager and the API. The token is never shown in this console. Status:{" "}
          <span style={{ color: alertConfig.webhook_enabled ? C.mint : C.gold }}>
            {alertConfig.webhook_enabled ? "configured" : "token not configured"}
          </span>.
        </div>
      </Panel>
    </div>

    {route && <Panel title={routeId ? "Edit alert route" : "New alert route"}
      right={<Btn onClick={() => { setRoute(null); setRouteId(null); }}>Cancel</Btn>}>
      <div style={{ display: "grid", gridTemplateColumns: "1.5fr .6fr 2fr", gap: 10 }}>
        <Field label="name"><TextInput value={route.name} onChange={(e) => rset("name", e.target.value)} /></Field>
        <Field label="priority"><TextInput type="number" value={route.priority}
          onChange={(e) => rset("priority", e.target.value)} /></Field>
        <Field label="matchers JSON"><TextArea value={route.matchers}
          onChange={(e) => rset("matchers", e.target.value)} /></Field>
      </div>
      <Label style={{ margin: "11px 0 7px" }}>deliver to</Label>
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        {channels.map((item) => <Check key={item.id} checked={route.channel_ids.includes(item.id)}
          onChange={(checked) => rset("channel_ids", checked
            ? [...route.channel_ids, item.id] : route.channel_ids.filter((id) => id !== item.id))}>
          {item.name}</Check>)}
      </div>
      <div style={{ display: "flex", gap: 18, marginTop: 12, alignItems: "center" }}>
        <Check checked={route.enabled} onChange={(v) => rset("enabled", v)}>enabled</Check>
        <Check checked={route.continue} onChange={(v) => rset("continue", v)}>
          continue evaluating lower-priority routes</Check>
        <Btn kind="primary" disabled={!route.channel_ids.length || busy === "route-save"}
          onClick={saveRoute} style={{ marginLeft: "auto" }}>Save route</Btn>
      </div>
    </Panel>}

    <Panel title="Delivery history" ds="pg"
      note="Every attempt records status, latency and retry outcome. Secrets and request headers are never written to history.">
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr .8fr .6fr .8fr 1.5fr",
        gap: 8, paddingBottom: 7, borderBottom: `1px solid ${C.line}` }}>
        {["time","channel","status","try","latency","alert"].map((h) => <Label key={h}>{h}</Label>)}
      </div>
      {deliveries.slice(0, 20).map((item) => <div key={item.id} style={{ display: "grid",
        gridTemplateColumns: "1fr 1fr .8fr .6fr .8fr 1.5fr", gap: 8, padding: "7px 0",
        borderBottom: `1px solid rgba(34,48,71,.5)`, font: `400 10px ${MONO}` }}>
        <span style={{ color: C.dim }}>{new Date(item.created_at).toLocaleString()}</span>
        <span style={{ color: C.text }}>{item.channel}</span>
        <span style={{ color: item.status === "delivered" ? C.mint : item.status === "failed" ? C.rose : C.gold }}>
          {item.status}</span>
        <span style={{ color: C.muted }}>{item.attempt}</span>
        <span style={{ color: C.muted }}>{item.latency_ms != null ? `${item.latency_ms}ms` : "—"}</span>
        <span title={item.error || ""} style={{ color: C.dim, overflow: "hidden",
          textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {item.labels?.alertname || item.labels?.service || item.error || "alert group"}</span>
      </div>)}
    </Panel>
  </div>;
}

const defaultAgentInventory = () => [
  { uid: "node-exporter", name: "Node Exporter", kind: "metrics", version: "1.12.1",
    endpoint: "http://node-exporter:9100/metrics", capabilities: "host metrics" },
  { uid: "cadvisor", name: "cAdvisor", kind: "containers", version: "0.60.5",
    endpoint: "http://cadvisor:8080/healthz", capabilities: "container metrics" },
  { uid: "alloy", name: "Grafana Alloy", kind: "collector", version: "1.18.0",
    endpoint: "http://alloy:12345/-/ready", capabilities: "metrics, logs, traces" },
];

const ONE_SHOT_RANGES = [
  ["15m", "Last 15 minutes", 15 * 60],
  ["1h", "Last 1 hour", 60 * 60],
  ["6h", "Last 6 hours", 6 * 60 * 60],
  ["24h", "Last 24 hours", 24 * 60 * 60],
  ["7d", "Last 7 days", 7 * 24 * 60 * 60],
  ["30d", "Last 30 days", 30 * 24 * 60 * 60],
  ["custom", "Custom range", null],
];
const ONE_SHOT_REFRESH = [
  [0, "Off"],
  [5, "5s"],
  [10, "10s"],
  [30, "30s"],
  [60, "1m"],
  [300, "5m"],
];

function localDateTimeValue(value) {
  const date = new Date(value);
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 16);
}

function oneShotRange(preset, customFrom, customTo) {
  if (preset === "custom") {
    const start = new Date(customFrom);
    const end = new Date(customTo);
    if (!customFrom || !customTo || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
      throw new Error("Choose a valid From and To time.");
    }
    if (end <= start) throw new Error("The To time must be after the From time.");
    return { start, end, label: `${start.toLocaleString()} → ${end.toLocaleString()}` };
  }
  const selected = ONE_SHOT_RANGES.find(([key]) => key === preset) || ONE_SHOT_RANGES[1];
  const end = new Date();
  const start = new Date(end.getTime() - selected[2] * 1000);
  return { start, end, label: selected[1] };
}

function FleetHistoryStrip({ series, fromTime, toTime }) {
  const slots = 48;
  const start = new Date(fromTime).getTime();
  const end = new Date(toTime).getTime();
  const width = Math.max(1, end - start);
  const buckets = Array(slots).fill(null);
  for (const point of series?.points || []) {
    const at = new Date(point.at).getTime();
    const position = Math.max(0, Math.min(slots - 1,
      Math.floor(((at - start) / width) * slots)));
    if (!buckets[position] || at >= new Date(buckets[position].at).getTime()) {
      buckets[position] = point;
    }
  }
  const observed = buckets.filter(Boolean);
  const healthy = observed.filter((point) => point.status === "healthy").length;
  const coverage = Math.round((observed.length / slots) * 100);
  const healthyShare = observed.length ? Math.round((healthy / observed.length) * 100) : 0;
  return <div style={{ minWidth: 0 }}>
    <div style={{ display: "flex", gap: 2, height: 10, marginTop: 6 }}>
      {buckets.map((point, index) => <span key={index}
        title={point
          ? `${new Date(point.at).toLocaleString()} · ${point.status}${point.message ? ` · ${point.message}` : ""}`
          : "No heartbeat sample in this interval"}
        style={{ flex: 1, minWidth: 2, borderRadius: 1,
          background: point ? (STATUS_COLOR[point.status] || C.dim) : C.line,
          opacity: point ? 0.9 : 0.45 }} />)}
    </div>
    <div style={{ display: "flex", gap: 9, marginTop: 5,
      color: C.dim, font: `400 8.5px ${MONO}` }}>
      <span>{coverage}% sampled coverage</span>
      <span>{healthyShare}% healthy samples</span>
      <span>{series?.points?.length || 0} points</span>
    </div>
  </div>;
}

function FleetServerCard({ server, onRotate, historyByEntity, historyWindow }) {
  const color = STATUS_COLOR[server.status] || C.dim;
  const serverHistory = historyByEntity?.get(`server:${server.id}`);
  return <div style={{ background: C.panel, border: `1px solid ${color}44`,
    borderRadius: 4, minWidth: 0, overflow: "hidden" }}>
    <div style={{ display: "flex", alignItems: "center", gap: 9, padding: "11px 13px",
      background: `${color}08`, borderBottom: `1px solid ${C.line}` }}>
      <span style={{ font: `500 12px ${MONO}`, color: C.text }}>{server.name}</span>
      <span style={{ font: `400 9.5px ${MONO}`, color: C.dim }}>{server.uid}</span>
      <div style={{ flex: 1 }} />
      <StatusPill status={server.status} />
    </div>
    <div style={{ padding: 13 }}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4,minmax(0,1fr))",
        gap: 9, paddingBottom: 11 }}>
        {[
          ["environment", server.environment],
          ["site", server.site],
          ["host", server.hostname || server.address || "not reported"],
          ["heartbeat", relativeTime(server.last_heartbeat_at)],
        ].map(([key, value]) => <div key={key} style={{ minWidth: 0 }}>
          <Label>{key}</Label>
          <div title={String(value)} style={{ color: C.muted, font: `400 10.5px ${MONO}`,
            marginTop: 5, overflow: "hidden", textOverflow: "ellipsis",
            whiteSpace: "nowrap" }}>{value}</div>
        </div>)}
      </div>
      <div style={{ display: "flex", gap: 14, color: C.dim, font: `400 9.5px ${MONO}`,
        padding: "8px 0", borderTop: `1px solid rgba(34,48,71,.6)` }}>
        <span>{[server.os_name, server.os_version].filter(Boolean).join(" ") || "OS unknown"}</span>
        <span>{server.architecture || "arch unknown"}</span>
        <span>{server.cpu_cores ? `${server.cpu_cores} CPU` : "CPU —"}</span>
        <span>{formatBytes(server.memory_bytes)} RAM</span>
      </div>
      {historyByEntity && <div style={{ padding: "7px 0 10px",
        borderTop: `1px solid rgba(34,48,71,.6)` }}>
        <Label>server history</Label>
        <FleetHistoryStrip series={serverHistory}
          fromTime={historyWindow.from_time} toTime={historyWindow.to_time} />
      </div>}
      <div style={{ marginTop: 4 }}>
        <div style={{ display: "grid", gridTemplateColumns: "1.25fr .8fr .7fr 1.2fr",
          gap: 8, padding: "6px 0", borderBottom: `1px solid ${C.line}` }}>
          {["agent", "type", "version", "status"].map((label) => <Label key={label}>{label}</Label>)}
        </div>
        {server.agents.length ? server.agents.map((agent) => <React.Fragment key={agent.id}>
          <div style={{ display: "grid", gridTemplateColumns: "1.25fr .8fr .7fr 1.2fr",
              gap: 8, alignItems: "center", padding: "7px 0",
              borderBottom: historyByEntity ? "none" : `1px solid rgba(34,48,71,.45)` }}>
            <div style={{ minWidth: 0 }}>
              <div style={{ font: `500 10.5px ${MONO}`, color: C.text,
                overflow: "hidden", textOverflow: "ellipsis" }}>{agent.name}</div>
              <div style={{ font: `400 9px ${MONO}`, color: C.dim }}>{agent.uid}</div>
            </div>
            <span style={{ font: `400 9.5px ${MONO}`, color: C.muted }}>{agent.kind}</span>
            <span style={{ font: `400 9.5px ${MONO}`, color: C.dim }}>{agent.version || "—"}</span>
            <div style={{ display: "flex", alignItems: "center", gap: 7, minWidth: 0 }}>
              <StatusPill status={agent.status} />
              <span title={agent.message || ""} style={{ color: C.dim, font: `400 8.5px ${MONO}`,
                overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {relativeTime(agent.last_seen_at)}
              </span>
            </div>
          </div>
          {historyByEntity && <div style={{ padding: "0 0 8px",
            borderBottom: `1px solid rgba(34,48,71,.45)` }}>
            <FleetHistoryStrip series={historyByEntity.get(`agent:${agent.id}`)}
              fromTime={historyWindow.from_time} toTime={historyWindow.to_time} />
          </div>}
        </React.Fragment>) : <div style={{ color: C.dim, font: `400 10px ${MONO}`, padding: "12px 0" }}>
          No agents registered on this server.
        </div>}
      </div>
      {(server.message || onRotate) && <div style={{ display: "flex", alignItems: "center",
        gap: 10, marginTop: 10 }}>
        <span style={{ color: server.status === "healthy" ? C.dim : color,
          font: `400 9.5px/1.45 ${MONO}`, flex: 1 }}>{server.message || "Awaiting heartbeat."}</span>
        {onRotate && <Btn onClick={() => onRotate(server)}>Rotate token</Btn>}
      </div>}
    </div>
  </div>;
}

function OneShot() {
  const [snapshot, setSnapshot] = useState(null);
  const [history, setHistory] = useState(null);
  const [feedback, setFeedback] = useState("");
  const [loading, setLoading] = useState(true);
  const [rangePreset, setRangePreset] = useState("1h");
  const [customFrom, setCustomFrom] = useState(() =>
    localDateTimeValue(Date.now() - 6 * 60 * 60 * 1000));
  const [customTo, setCustomTo] = useState(() => localDateTimeValue(Date.now()));
  const [refreshSeconds, setRefreshSeconds] = useState(() => {
    try {
      const stored = Number(window.localStorage.getItem("sreagent.one-shot.refresh"));
      return ONE_SHOT_REFRESH.some(([seconds]) => seconds === stored) ? stored : 30;
    } catch { return 30; }
  });
  const load = async (showLoading = true) => {
    if (showLoading) setLoading(true);
    try {
      const range = oneShotRange(rangePreset, customFrom, customTo);
      const params = new URLSearchParams({
        from: range.start.toISOString(),
        to: range.end.toISOString(),
        max_points: "240",
      });
      const [nextSnapshot, nextHistory] = await Promise.all([
        apiFetch("/fleet/snapshot"),
        apiFetch(`/fleet/history?${params.toString()}`),
      ]);
      setSnapshot(nextSnapshot);
      setHistory(nextHistory);
      setFeedback("");
    } catch (error) {
      setHistory(null);
      setFeedback(error.message);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    load(true);
    if (!refreshSeconds) return undefined;
    const timer = window.setInterval(() => load(false), refreshSeconds * 1000);
    return () => window.clearInterval(timer);
  }, [rangePreset, customFrom, customTo, refreshSeconds]);
  useEffect(() => {
    try {
      window.localStorage.setItem("sreagent.one-shot.refresh", String(refreshSeconds));
    } catch { /* optional preference */ }
  }, [refreshSeconds]);
  const summary = snapshot?.summary || {};
  const fleetColor = !summary.servers ? C.dim
    : (summary.health_percent || 0) >= 95
      ? C.mint : (summary.health_percent || 0) >= 70 ? C.gold : C.rose;
  const stats = [
    ["Fleet health", `${summary.health_percent || 0}%`, fleetColor,
      `${summary.healthy_servers || 0}/${summary.servers || 0} servers healthy`],
    ["Servers", summary.servers || 0,
      summary.offline_servers ? C.rose : C.ice,
      `${summary.offline_servers || 0} offline · ${summary.attention_servers || 0} attention`],
    ["Agents", summary.agents || 0,
      summary.attention_agents ? C.gold : C.mint,
      `${summary.healthy_agents || 0} healthy · ${summary.attention_agents || 0} attention`],
    ["History", history ? `${history.series.length} series` : "—", C.violet,
      history
        ? `${history.resolution_seconds}s resolution · ${history.retention_days}d retained`
        : "loading selected range"],
  ];
  const ordered = [...(snapshot?.servers || [])].sort((a, b) => {
    const rank = { unhealthy: 0, offline: 1, degraded: 2, unknown: 3, healthy: 4, disabled: 5 };
    return rank[a.status] - rank[b.status] || a.name.localeCompare(b.name);
  });
  const historyByEntity = useMemo(() => new Map((history?.series || [])
    .map((series) => [`${series.entity_type}:${series.entity_id}`, series])), [history]);
  const selectedRange = (() => {
    try { return oneShotRange(rangePreset, customFrom, customTo); }
    catch { return null; }
  })();
  return <div style={{ display: "grid", gap: 10 }}>
    <div style={{ display: "flex", alignItems: "end", gap: 9, flexWrap: "wrap",
      padding: 10, background: C.panel, border: `1px solid ${C.line}`, borderRadius: 4 }}>
      <Field label="time range"><SelectInput value={rangePreset}
        onChange={(event) => setRangePreset(event.target.value)}
        style={{ width: 170, padding: "7px 9px" }}>
        {ONE_SHOT_RANGES.map(([key, label]) =>
          <option key={key} value={key}>{label}</option>)}
      </SelectInput></Field>
      {rangePreset === "custom" && <>
        <Field label="from"><TextInput type="datetime-local" value={customFrom}
          onChange={(event) => setCustomFrom(event.target.value)}
          style={{ width: 205, padding: "7px 9px" }} /></Field>
        <Field label="to"><TextInput type="datetime-local" value={customTo}
          onChange={(event) => setCustomTo(event.target.value)}
          style={{ width: 205, padding: "7px 9px" }} /></Field>
      </>}
      <Field label="auto refresh"><SelectInput value={refreshSeconds}
        onChange={(event) => setRefreshSeconds(Number(event.target.value))}
        style={{ width: 105, padding: "7px 9px" }}>
        {ONE_SHOT_REFRESH.map(([seconds, label]) =>
          <option key={seconds} value={seconds}>{label}</option>)}
      </SelectInput></Field>
      <div style={{ color: C.dim, font: `400 9.5px/1.5 ${MONO}`,
        paddingBottom: 2, minWidth: 180, flex: 1 }}>
        {selectedRange?.label || "Invalid custom range"}
        {snapshot && ` · live offline threshold ${snapshot.stale_after_seconds}s`}
      </div>
      <Btn onClick={() => load(true)} disabled={loading}>
        {loading ? "Refreshing…" : "Refresh now"}
      </Btn>
    </div>
    <Feedback value={feedback} />
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(210px,1fr))", gap: 10 }}>
      {stats.map(([label, value, color, detail]) => <Panel key={label} pad={12}>
        <Label>{label}</Label>
        <div style={{ font: `500 25px ${MONO}`, color, marginTop: 8 }}>{value}</div>
        <div style={{ font: `400 9.5px ${MONO}`, color: C.dim, marginTop: 6 }}>{detail}</div>
      </Panel>)}
    </div>
    {ordered.length ? <div style={{ display: "grid",
      gridTemplateColumns: "repeat(auto-fit,minmax(560px,1fr))", gap: 10 }}>
      {ordered.map((server) => <FleetServerCard key={server.id} server={server}
        historyByEntity={history ? historyByEntity : null} historyWindow={history || {
          from_time: selectedRange?.start, to_time: selectedRange?.end,
        }} />)}
    </div> : <Panel title="No registered servers" ds="pg"
      note="An empty fleet is explicit: telemetry connections alone do not prove that an expected server is alive.">
      <div style={{ color: C.muted, font: `400 11px/1.6 ${MONO}` }}>
        Ask an administrator to open the Servers tab, register the first host, and deploy its enrollment token.
      </div>
    </Panel>}
  </div>;
}

function Servers() {
  const [snapshot, setSnapshot] = useState(null);
  const [feedback, setFeedback] = useState("");
  const [saving, setSaving] = useState(false);
  const [enrollment, setEnrollment] = useState(null);
  const [form, setForm] = useState({
    uid: "", name: "", hostname: "", address: "", environment: "production",
    site: "dc1", os_name: "Linux", os_version: "", architecture: "x86_64",
    cpu_cores: "", memory_gib: "", description: "", labels: "{}",
    agents: defaultAgentInventory(),
  });
  const load = async () => {
    try { setSnapshot(await apiFetch("/fleet/snapshot")); }
    catch (error) { setFeedback(error.message); }
  };
  useEffect(() => { load(); }, []);
  const set = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const updateAgent = (index, key, value) => setForm((current) => ({
    ...current,
    agents: current.agents.map((agent, position) =>
      position === index ? { ...agent, [key]: value } : agent),
  }));
  const removeAgent = (index) => setForm((current) => ({
    ...current, agents: current.agents.filter((_, position) => position !== index),
  }));
  const addAgent = () => setForm((current) => ({
    ...current,
    agents: [...current.agents, { uid: "", name: "", kind: "collector",
      version: "", endpoint: "", capabilities: "" }],
  }));
  const save = async () => {
    setSaving(true); setFeedback("");
    try {
      let labels;
      try { labels = JSON.parse(form.labels || "{}"); }
      catch { throw new Error("Labels must be a valid JSON object."); }
      if (!labels || Array.isArray(labels) || typeof labels !== "object") {
        throw new Error("Labels must be a JSON object.");
      }
      const result = await apiFetch("/admin/servers", {
        method: "POST",
        body: JSON.stringify({
          uid: form.uid, name: form.name, hostname: form.hostname || null,
          address: form.address || null, environment: form.environment, site: form.site,
          os_name: form.os_name || null, os_version: form.os_version || null,
          architecture: form.architecture || null,
          cpu_cores: form.cpu_cores ? Number(form.cpu_cores) : null,
          memory_bytes: form.memory_gib
            ? Math.round(Number(form.memory_gib) * (1024 ** 3)) : null,
          description: form.description, labels,
          agents: form.agents.filter((agent) => agent.uid && agent.name).map((agent) => ({
            uid: agent.uid, name: agent.name, kind: agent.kind,
            version: agent.version || null, endpoint: agent.endpoint || null,
            capabilities: agent.capabilities.split(",").map((item) => item.trim()).filter(Boolean),
          })),
        }),
      });
      setEnrollment(result);
      setFeedback(`Server ${result.server.uid} registered.`);
      setForm((current) => ({ ...current, uid: "", name: "", hostname: "", address: "" }));
      await load();
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setSaving(false);
    }
  };
  const rotate = async (server) => {
    if (!window.confirm(
      `Rotate the enrollment token for ${server.uid}? The current target will stop reporting until its environment is updated.`
    )) return;
    setFeedback("");
    try {
      const result = await apiFetch(`/admin/servers/${server.id}/rotate-token`, { method: "POST" });
      setEnrollment(result);
      setFeedback(`Enrollment token rotated for ${server.uid}.`);
      await load();
    } catch (error) { setFeedback(error.message); }
  };
  const rawHost = window.location.hostname || "sreagent.internal";
  const host = rawHost.includes(":") ? `[${rawHost}]` : rawHost;
  const agentProbes = enrollment ? JSON.stringify(enrollment.server.agents
    .filter((agent) => agent.endpoint)
    .map((agent) => ({
      uid: agent.uid, name: agent.name, kind: agent.kind, endpoint: agent.endpoint,
    }))).replace(/'/g, "\\'") : "";
  const environmentText = enrollment ? `TARGET_ID=${enrollment.server.uid}
TARGET_ENVIRONMENT=${enrollment.server.environment}
TARGET_SITE=${enrollment.server.site}
TARGET_HOSTNAME=${enrollment.server.hostname || ""}
TARGET_ADDRESS=${enrollment.server.address || ""}
SREAGENT_TENANT_ID=${enrollment.tenant_id}
SREAGENT_CONTROL_PLANE_URL=${window.location.origin}/api/v1
SREAGENT_ENROLLMENT_TOKEN=${enrollment.enrollment_token}
SREAGENT_AGENT_PROBES='${agentProbes}'
SREAGENT_PROMETHEUS_REMOTE_WRITE_URL=http://${host}:9090/api/v1/write
SREAGENT_LOKI_PUSH_URL=http://${host}:3100/loki/api/v1/push
SREAGENT_OTLP_HTTP_ENDPOINT=http://${host}:4318` : "";
  const copyEnvironment = async () => {
    try {
      await navigator.clipboard.writeText(environmentText);
      setFeedback("Server environment copied.");
    } catch {
      setFeedback("Clipboard access failed; select and copy the generated values.");
    }
  };
  return <div style={{ display: "grid", gap: 10 }}>
    <Panel title="Register new server" ds="pg"
      right={<span style={{ font: `400 9.5px ${MONO}`, color: C.dim }}>
        inventory + secure heartbeat</span>}>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr 1fr 1fr 1fr 1fr", gap: 9 }}>
        <Field label="server UID"><TextInput value={form.uid} placeholder="prod-app-01"
          onChange={(event) => set("uid", event.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ""))} /></Field>
        <Field label="display name"><TextInput value={form.name} placeholder="Production App 01"
          onChange={(event) => set("name", event.target.value)} /></Field>
        <Field label="hostname"><TextInput value={form.hostname} placeholder="app01"
          onChange={(event) => set("hostname", event.target.value)} /></Field>
        <Field label="address"><TextInput value={form.address} placeholder="10.0.1.20"
          onChange={(event) => set("address", event.target.value)} /></Field>
        <Field label="environment"><TextInput value={form.environment}
          onChange={(event) => set("environment", event.target.value)} /></Field>
        <Field label="site"><TextInput value={form.site}
          onChange={(event) => set("site", event.target.value)} /></Field>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr .8fr .8fr .6fr .7fr 1.5fr", gap: 9,
        marginTop: 10 }}>
        <Field label="operating system"><TextInput value={form.os_name}
          onChange={(event) => set("os_name", event.target.value)} /></Field>
        <Field label="OS version"><TextInput value={form.os_version}
          onChange={(event) => set("os_version", event.target.value)} /></Field>
        <Field label="architecture"><TextInput value={form.architecture}
          onChange={(event) => set("architecture", event.target.value)} /></Field>
        <Field label="CPU cores"><TextInput type="number" value={form.cpu_cores}
          onChange={(event) => set("cpu_cores", event.target.value)} /></Field>
        <Field label="memory GiB"><TextInput type="number" value={form.memory_gib}
          onChange={(event) => set("memory_gib", event.target.value)} /></Field>
        <Field label="labels JSON"><TextInput value={form.labels}
          onChange={(event) => set("labels", event.target.value)} /></Field>
      </div>
      <Field label="description"><TextInput value={form.description}
        placeholder="Purpose, owner, maintenance notes…"
        onChange={(event) => set("description", event.target.value)}
        style={{ marginTop: 5 }} /></Field>
      <div style={{ display: "flex", alignItems: "center", margin: "13px 0 7px" }}>
        <Label>Agents installed on this server</Label>
        <div style={{ flex: 1 }} />
        <Btn onClick={addAgent}>Add agent</Btn>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.3fr .8fr .7fr 1.6fr 1.2fr 28px",
        gap: 7, paddingBottom: 6 }}>
        {["UID","name","type","version","health endpoint","capabilities",""].map((label, index) =>
          <Label key={`${label}-${index}`}>{label}</Label>)}
      </div>
      {form.agents.map((agent, index) => <div key={index}
        style={{ display: "grid", gridTemplateColumns: "1fr 1.3fr .8fr .7fr 1.6fr 1.2fr 28px",
          gap: 7, marginBottom: 7 }}>
        {["uid","name","kind","version","endpoint","capabilities"].map((key) =>
          <TextInput key={key} value={agent[key]}
            onChange={(event) => updateAgent(index, key, key === "uid"
              ? event.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, "")
              : event.target.value)} style={{ padding: "7px 8px", fontSize: 10 }} />)}
        <button title="Remove agent" onClick={() => removeAgent(index)}
          style={{ border: `1px solid ${C.line}`, background: "transparent", color: C.rose,
            borderRadius: 3, cursor: "pointer" }}>×</button>
      </div>)}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 10 }}>
        <span style={{ color: C.dim, font: `400 9.5px/1.5 ${MONO}` }}>
          The enrollment token is stored only as a hash and is shown once.
        </span>
        <Btn kind="primary" disabled={saving || !form.uid || !form.name}
          onClick={save} style={{ marginLeft: "auto" }}>
          {saving ? "Registering…" : "Register server"}
        </Btn>
      </div>
    </Panel>
    <Feedback value={feedback} />
    {enrollment && <Panel title="Enrollment environment" ds="pg"
      right={<span style={{ color: C.gold, font: `500 9px ${MONO}` }}>SHOWN ONCE</span>}
      note="Save this as deploy/target-runtime/.env on the registered server, then run docker compose up -d --build (or docker-compose up -d --build). Replace localhost with a private address reachable from the target.">
      <TextArea readOnly value={environmentText} style={{ minHeight: 225, color: C.mint }} />
      <div style={{ display: "flex", marginTop: 9 }}>
        <Btn onClick={() => setEnrollment(null)}>Dismiss</Btn>
        <Btn kind="primary" onClick={copyEnvironment} style={{ marginLeft: "auto" }}>
          Copy environment
        </Btn>
      </div>
    </Panel>}
    <Panel title="Registered servers" ds="pg"
      right={<span style={{ color: C.muted, font: `400 9.5px ${MONO}` }}>
        {snapshot?.servers?.length || 0} total</span>}>
      {snapshot?.servers?.length ? <div style={{ display: "grid",
        gridTemplateColumns: "repeat(auto-fit,minmax(560px,1fr))", gap: 10 }}>
        {snapshot.servers.map((server) => <FleetServerCard key={server.id}
          server={server} onRotate={rotate} />)}
      </div> : <div style={{ color: C.dim, font: `400 10.5px ${MONO}` }}>
        No servers registered yet.
      </div>}
    </Panel>
  </div>;
}

function SetupPanel({ openSection, openView }) {
  const [status, setStatus] = useState(null);
  const [feedback, setFeedback] = useState("");
  const load = async () => {
    try { setStatus(await apiFetch("/admin/setup")); }
    catch (error) { setFeedback(error.message); }
  };
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 15000);
    return () => window.clearInterval(timer);
  }, []);
  const steps = [
    ["owner", "Owner account", "access", "Created by the first-run wizard"],
    ["model_provider", "LLM provider", "model", "Custom /v1 URL, model, API key, and test"],
    ["prometheus", "Prometheus", "connections", "Metrics and SLO query source"],
    ["loki", "Loki", "connections", "Logs and pattern source"],
    ["tempo", "Tempo", "connections", "Trace source"],
    ["alertmanager", "Alertmanager", "connections", "Live alerts and silences"],
    ["alert_webhook", "Alert ingestion", "alerting", "Bundled token and webhook path"],
    ["notification_channel", "Notification channel", "alerting", "HTTP, Slack-compatible, or another webhook"],
    ["alert_route", "Alert route", "alerting", "Matchers and channel routing"],
    ["server", "Registered server", "servers", "Inventory, agents, and secure heartbeat enrollment"],
  ];
  const complete = steps.filter(([key]) => status?.steps?.[key]).length;

  return <div style={{ display: "grid", gap: 10 }}>
    <Panel title="Configuration checklist" ds="pg"
      right={<span style={{ font: `500 10px ${MONO}`, color: complete === steps.length ? C.mint : C.gold }}>
        {complete}/{steps.length} complete</span>}
      note="The stack starts before optional integrations are configured. Complete these items in any order; saving settings never requires a container restart.">
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(230px,1fr))", gap: 8 }}>
        {steps.map(([key, title, section, detail]) => {
          const done = status?.steps?.[key] === true;
          return <button key={key} onClick={() => section === "servers"
            ? openView("servers") : openSection(section)}
            style={{ textAlign: "left", padding: 11, background: "#0A1018",
              border: `1px solid ${done ? C.mint + "55" : C.line}`, borderRadius: 3,
              color: C.text, cursor: "pointer" }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <span style={{ color: done ? C.mint : C.gold, font: `600 12px ${MONO}` }}>
                {done ? "✓" : "○"}</span>
              <span style={{ font: `500 11px ${MONO}` }}>{title}</span>
            </div>
            <div style={{ color: C.dim, font: `400 10px/1.5 ${SANS}`, margin: "5px 0 0 20px" }}>
              {detail}</div>
          </button>;
        })}
      </div>
    </Panel>
    <Feedback value={feedback} />
    <Panel title="Server enrollment" ds="pg"
      note="Server inventory, installed agents, enrollment tokens, and generated target-runtime settings now have one authoritative workflow.">
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <div style={{ color: C.muted, font: `400 10.5px/1.6 ${SANS}`, flex: 1 }}>
          Register each host in Servers, copy its one-time enrollment environment,
          and deploy the collector bundle. Its heartbeat will then appear in One Shot.
        </div>
        <Btn kind="primary" onClick={() => openView("servers")}>Open Servers</Btn>
      </div>
    </Panel>
  </div>;
}

function AccessPanel({ user }) {
  const blank = {
    login: "", name: "", email: "", password: "", confirm: "", role: "viewer",
  };
  const [users, setUsers] = useState([]);
  const [form, setForm] = useState(blank);
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState("");
  const load = async () => {
    try { setUsers(await apiFetch("/admin/users")); }
    catch (error) { setFeedback(error.message); }
  };
  useEffect(() => { load(); }, []);
  const set = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const create = async () => {
    if (form.password.length < 12) {
      setFeedback("Passwords must contain at least 12 characters.");
      return;
    }
    if (form.password !== form.confirm) {
      setFeedback("The passwords do not match.");
      return;
    }
    setBusy("create"); setFeedback("");
    try {
      const created = await apiFetch("/admin/users", {
        method: "POST",
        body: JSON.stringify({
          login: form.login, name: form.name, email: form.email || null,
          password: form.password, role: form.role,
        }),
      });
      setUsers((current) => [...current, created]);
      setForm(blank);
      setFeedback(`User ${created.login} created with the ${created.role} role.`);
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setBusy("");
    }
  };
  const update = async (item, patch) => {
    setBusy(item.id); setFeedback("");
    try {
      const updated = await apiFetch(`/admin/users/${item.id}`, {
        method: "PATCH", body: JSON.stringify(patch),
      });
      setUsers((current) => current.map((candidate) =>
        candidate.id === updated.id ? updated : candidate));
      setFeedback(`User ${updated.login} updated.`);
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setBusy("");
    }
  };
  const roles = user.role === "Owner"
    ? ["viewer", "editor", "admin", "owner"] : ["viewer", "editor", "admin"];
  return <div style={{ display: "grid", gap: 10 }}>
    <Panel title="Add user" ds="pg"
      note="Passwords are hashed with Argon2id. Only an Owner can create another Owner.">
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.3fr 1.4fr .8fr 1.2fr 1.2fr",
        gap: 9 }}>
        <Field label="login"><TextInput value={form.login} placeholder="sre.operator"
          autoComplete="off" onChange={(event) => set("login", event.target.value)} /></Field>
        <Field label="display name"><TextInput value={form.name} placeholder="SRE Operator"
          onChange={(event) => set("name", event.target.value)} /></Field>
        <Field label="email"><TextInput type="email" value={form.email}
          placeholder="operator@example.com"
          onChange={(event) => set("email", event.target.value)} /></Field>
        <Field label="role"><SelectInput value={form.role}
          onChange={(event) => set("role", event.target.value)}>
          {roles.map((role) => <option key={role} value={role}>{role}</option>)}
        </SelectInput></Field>
        <Field label="initial password"><TextInput type="password" value={form.password}
          autoComplete="new-password"
          onChange={(event) => set("password", event.target.value)} /></Field>
        <Field label="confirm password"><TextInput type="password" value={form.confirm}
          autoComplete="new-password"
          onChange={(event) => set("confirm", event.target.value)}
          onKeyDown={(event) => event.key === "Enter" && create()} /></Field>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 11 }}>
        <span style={{ color: C.dim, font: `400 9.5px ${MONO}` }}>
          The user can sign in immediately after creation.
        </span>
        <Btn kind="primary" onClick={create}
          disabled={busy === "create" || !form.login || !form.name || !form.password}
          style={{ marginLeft: "auto" }}>
          {busy === "create" ? "Creating…" : "Create user"}
        </Btn>
      </div>
    </Panel>
    <Feedback value={feedback} />
    <Panel title="Organisation users" ds="pg"
      right={<span style={{ color: C.muted, font: `400 9.5px ${MONO}` }}>
        {users.filter((item) => !item.disabled).length} active · {users.length} total</span>}
      note="Role and account state are enforced by the API on every request. Disabling a user revokes active sessions.">
      <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1.2fr 1.4fr .8fr .8fr .8fr",
        gap: 9, paddingBottom: 7, borderBottom: `1px solid ${C.line}` }}>
        {["user","login","email","last seen","role","account"].map((label) =>
          <Label key={label}>{label}</Label>)}
      </div>
      {users.map((item) => <div key={item.id} style={{ display: "grid",
        gridTemplateColumns: "1.3fr 1.2fr 1.4fr .8fr .8fr .8fr", gap: 9,
        alignItems: "center", padding: "8px 0",
        borderBottom: `1px solid rgba(34,48,71,.5)` }}>
        <div>
          <div style={{ font: `500 10.5px ${MONO}`, color: item.disabled ? C.dim : C.text }}>
            {item.name}{item.is_self ? " · you" : ""}
          </div>
          <div style={{ font: `400 9px ${MONO}`, color: C.dim }}>
            created {new Date(item.created_at).toLocaleDateString()}
          </div>
        </div>
        <span style={{ font: `400 10px ${MONO}`, color: C.muted }}>{item.login}</span>
        <span style={{ font: `400 10px ${MONO}`, color: C.dim,
          overflow: "hidden", textOverflow: "ellipsis" }}>{item.email || "—"}</span>
        <span style={{ font: `400 9.5px ${MONO}`, color: C.dim }}>
          {relativeTime(item.last_seen_at)}</span>
        <SelectInput value={item.role}
          disabled={item.is_self || (item.role === "owner" && user.role !== "Owner") || busy === item.id}
          onChange={(event) => update(item, { role: event.target.value })}
          style={{ padding: "6px 7px", fontSize: 10 }}>
          {roles.map((role) => <option key={role} value={role}>{role}</option>)}
          {!roles.includes(item.role) && <option value={item.role}>{item.role}</option>}
        </SelectInput>
        <Btn disabled={item.is_self || (item.role === "owner" && user.role !== "Owner") || busy === item.id}
          onClick={() => {
            if (!item.disabled && !window.confirm(
              `Disable ${item.login}? Their active sessions will be revoked immediately.`
            )) return;
            update(item, { disabled: !item.disabled });
          }}
          style={{ color: item.disabled ? C.mint : C.rose }}>
          {busy === item.id ? "Saving…" : item.disabled ? "Enable" : "Disable"}
        </Btn>
      </div>)}
    </Panel>
    <div className="sre-layout-two" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
      <Panel title="Current principal" ds="pg">
        {[["login", user.login], ["organisation", user.org?.slug || "main"],
          ["role", user.role], ["teams", (user.teams || []).join(", ") || "none"]].map(([key, value]) =>
          <div key={key} style={{ display: "flex", justifyContent: "space-between", padding: "8px 0",
            borderBottom: `1px solid rgba(34,48,71,.5)` }}>
            <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>{key}</span>
            <span style={{ font: `500 11px ${MONO}`, color: C.text }}>{value}</span>
          </div>)}
      </Panel>
      <Panel title="Permission boundaries" ds="pg"
        note="The server re-checks these permissions on every request; hiding a button is only a usability aid.">
        <pre style={{ font: `400 10px/1.8 ${MONO}`, color: C.mint, margin: 0 }}>{`viewer  → dashboards · alerts · One Shot read
editor  → acknowledge · silence · incidents write
admin   → users · servers · connections · LLM
owner   → admin rights plus Owner management`}</pre>
      </Panel>
    </div>
  </div>;
}

function Admin({ user, onNavigate }) {
  const [section, setSection] = useState("setup");
  const tabs = [
    ["setup", "Setup"],
    ["connections", "Connections"],
    ["alerting", "Alert management"],
    ["model", "LLM provider"],
    ["access", "Users & access"],
  ];
  return <div style={{ display: "grid", gap: 10 }}>
    <div style={{ display: "flex", gap: 5, padding: 4, background: C.panel,
      border: `1px solid ${C.line}`, borderRadius: 4, width: "fit-content" }}>
      {tabs.map(([id, label]) => <button key={id} onClick={() => setSection(id)}
        style={{ background: section === id ? C.panelHi : "transparent",
          border: `1px solid ${section === id ? C.line : "transparent"}`,
          color: section === id ? C.text : C.muted, borderRadius: 3, padding: "7px 12px",
          font: `500 10.5px ${MONO}`, cursor: "pointer" }}>{label}</button>)}
    </div>
    {section === "setup" && <SetupPanel openSection={setSection} openView={onNavigate} />}
    {section === "connections" && <ConnectionsPanel />}
    {section === "alerting" && <AlertManagementPanel user={user} />}
    {section === "model" && <div className="sre-layout-two"
      style={{ display: "grid", gridTemplateColumns: "1fr 1fr" }}>
      <LLMProviderPanel /></div>}
    {section === "access" && <AccessPanel user={user} />}
  </div>;
}

/* --- shell ---------------------------------------------------------------- */
export default function SREAgentConsole() {
  const [user, setUser] = useState(undefined);
  const [needsBootstrap, setNeedsBootstrap] = useState(false);
  const [role, setRole] = useState("Admin");
  const [view, setView] = useState("command");
  const [svc, setSvc] = useState("checkout");
  const [menu, setMenu] = useState(false);
  const [mobileNav, setMobileNav] = useState(false);
  const [askOpen, setAskOpen] = useState(() => {
    try { return window.localStorage.getItem("sreagent.ask") !== "closed"; }
    catch { return true; }
  });

  const can = (needed) => ROLE_RANK[role] >= ROLE_RANK[needed];
  const closeAsk = () => {
    setAskOpen(false);
    try { window.localStorage.setItem("sreagent.ask", "closed"); } catch { /* optional preference */ }
  };
  const openAsk = () => {
    setAskOpen(true);
    try { window.localStorage.setItem("sreagent.ask", "open"); } catch { /* optional preference */ }
  };

  useEffect(() => {
    apiFetch("/auth/bootstrap").then((bootstrap) => {
      if (bootstrap.required) {
        setNeedsBootstrap(true);
        setUser(null);
        return;
      }
      return apiFetch("/auth/me").then((current) => {
        const resolvedRole = current.role[0].toUpperCase() + current.role.slice(1);
        setUser({ ...current, role: resolvedRole, via: "session" });
        setRole(resolvedRole);
      }).catch(() => setUser(null));
    }).catch(() => setUser(null));
  }, []);
  useEffect(() => {
    if (["admin", "servers"].includes(view) && !can("Admin")) setView("command");
  }, [role, view]);

  const css = (
    <style>{`
      @keyframes sreDrift { 0% { transform: translate3d(0,0,0) scale(1) }
        100% { transform: translate3d(4%, -3%, 0) scale(1.12) } }
    `}</style>
  );

  if (user === undefined) return <div className="sre-loading-screen" style={{ display: "grid",
    placeItems: "center", background: C.bg, color: C.dim, font: `500 10px ${MONO}` }}>
    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
      <span className="sre-status-orb" /> Establishing secure session…
    </div>
  </div>;
  if (needsBootstrap) return <>{css}<FirstRunSetup onComplete={(current) => {
    setNeedsBootstrap(false);
    setUser(current);
    setRole(current.role);
    setView("admin");
  }} /></>;
  if (!user) return <>{css}<Login onIn={(u) => { setUser(u); setRole(u.role); }} /></>;

  const NAV = [
    { id: "command", label: "Overview", sub: "Reliability posture", icon: "overview", group: "operate" },
    { id: "one-shot", label: "One Shot", sub: "Fleet & agent health", icon: "fleet", group: "operate" },
    { id: "watch", label: "Service Watch", sub: "Signals & dependencies", icon: "watch", group: "operate" },
    { id: "alerts", label: "Alerts", sub: "Firing & on-call", icon: "alerts", group: "operate" },
    ...(can("Admin") ? [
      { id: "servers", label: "Servers", sub: "Inventory & enrollment", icon: "servers", group: "manage" },
      { id: "admin", label: "Administration", sub: "Access & integrations", icon: "admin", group: "manage" },
    ] : []),
  ];
  const active = NAV.find((n) => n.id === view) || NAV[0];
  const navigate = (nextView) => {
    setView(nextView);
    setMobileNav(false);
    setMenu(false);
  };
  const pageCount = ALERTS.filter((alert) => alert.sev === "page").length;
  const period = view === "command" ? "30-day posture"
    : view === "alerts" ? "Last 24 hours"
    : view === "one-shot" ? "Live · configurable history"
    : view === "servers" ? "Live inventory"
    : view === "admin" ? "Control plane settings"
    : "Last 6 hours · 30s refresh";

  return (
    <div className="sre-shell" style={{ color: C.text, fontFamily: SANS }}>
      {css}

      {mobileNav && <button className="sre-mobile-backdrop" aria-label="Close navigation"
        onClick={() => setMobileNav(false)} />}

      <aside className={`sre-sidebar ${mobileNav ? "is-open" : ""}`}>
        <div className="sre-brand">
          <span className="sre-brand-mark"><Icon name="logo" size={20} strokeWidth={2} /></span>
          <span>
            <span className="sre-brand-name" style={{ fontFamily: MONO }}>{PRODUCT_WORDMARK}</span>
            <span className="sre-brand-sub">Reliability control plane</span>
          </span>
        </div>
        <nav className="sre-nav-scroll" aria-label="Primary navigation">
          {["operate", "manage"].map((group) => {
            const items = NAV.filter((item) => item.group === group);
            if (!items.length) return null;
            return <div className="sre-nav-group" key={group}>
              <div className="sre-nav-label">{group}</div>
              {items.map((item) => <button key={item.id} type="button"
                className={`sre-nav-item ${view === item.id ? "is-active" : ""}`}
                aria-current={view === item.id ? "page" : undefined}
                onClick={() => navigate(item.id)}>
                <span className="sre-nav-icon"><Icon name={item.icon} size={15} /></span>
                <span className="sre-nav-copy">
                  <span className="sre-nav-name">{item.label}</span>
                  <span className="sre-nav-sub">{item.sub}</span>
                </span>
                <Icon name="chevron" size={12} />
              </button>)}
            </div>;
          })}
        </nav>
        <div className="sre-sidebar-foot">
          <span className="sre-status-orb" />
          <span style={{ minWidth: 0 }}>
            <span style={{ display: "block", color: C.text, font: `650 10px ${MONO}` }}>
              Control plane online
            </span>
            <span style={{ display: "block", color: C.dim, font: `400 9px ${MONO}`,
              marginTop: 3, overflow: "hidden", textOverflow: "ellipsis" }}>
              {user.org?.slug || "main"} · authenticated
            </span>
          </span>
        </div>
      </aside>

      <main className="sre-main">
        <header className="sre-topbar">
          <button className="sre-icon-button sre-mobile-menu" aria-label="Open navigation"
            onClick={() => setMobileNav(true)}><Icon name="menu" size={17} /></button>
          <div className="sre-breadcrumb" style={{ fontFamily: MONO }}>
            <span>{user.org?.slug || "main"}</span>
            <Icon name="chevron" size={11} />
            <span className="sre-breadcrumb-current">{active.label}</span>
          </div>
          <div className="sre-top-spacer" />
          <span className="sre-live-chip" style={{ fontFamily: MONO }}>Live control plane</span>
          {!askOpen && <button className="sre-ask-trigger" onClick={openAsk}>
            <Icon name="spark" size={14} /><span>Ask {PRODUCT_NAME}</span>
          </button>}
          {pageCount > 0 && <button className="sre-alert-chip" onClick={() => navigate("alerts")}>
            <Icon name="alerts" size={14} />
            <span>{pageCount} active {pageCount === 1 ? "page" : "pages"}</span>
          </button>}
          <div style={{ position: "relative" }}>
            <button className="sre-account-button" onClick={() => setMenu(!menu)}
              aria-expanded={menu} aria-haspopup="menu">
              <span className="sre-avatar" style={{ fontFamily: MONO }}>{initials(user.name)}</span>
              <span className="sre-account-name" style={{ font: `550 10.5px ${MONO}` }}>
                {user.name.split(" ")[0]}
              </span>
              <span className="sre-role-chip" style={{ fontFamily: MONO }}>{role}</span>
            </button>
            {menu && <div className="sre-account-menu" role="menu">
              <div style={{ font: `600 11px ${MONO}`, color: C.text }}>{user.name}</div>
              <div style={{ font: `400 9.5px/1.55 ${MONO}`, color: C.dim, marginTop: 4 }}>
                {user.login} · via {user.via}<br />
                teams: {(user.teams || []).join(", ") || "none"}
              </div>
              <div style={{ height: 1, background: C.line, margin: "13px 0" }} />
              <Label style={{ marginBottom: 8 }}>Preview permissions</Label>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                {["Viewer", "Editor", "Admin", "Owner"]
                  .filter((candidate) => ROLE_RANK[candidate] <= ROLE_RANK[user.role])
                  .map((candidate) => <button className={`sre-button ${role === candidate
                    ? "is-primary" : "is-ghost"}`} key={candidate}
                    onClick={() => setRole(candidate)} style={{ fontFamily: MONO }}>
                    {candidate}
                  </button>)}
              </div>
              <div style={{ font: `400 9.5px/1.55 ${SANS}`, color: C.dim, marginTop: 9 }}>
                UI preview only. Server-side permissions remain authoritative.
              </div>
              <div style={{ height: 1, background: C.line, margin: "13px 0" }} />
              <button onClick={async () => {
                try { await apiFetch("/auth/logout", { method: "POST" }); } catch { /* local sign-out still applies */ }
                setUser(null); setMenu(false);
              }} style={{ color: C.rose, background: "none", border: 0,
                font: `600 10.5px ${MONO}`, cursor: "pointer", padding: 0 }}>Sign out</button>
            </div>}
          </div>
        </header>

        {askOpen && <GlobalAsk can={can} context={{
          label: active.label,
          view,
          ...(view === "watch" ? { service: svc } : {}),
        }} onClose={closeAsk} onConfigure={() => navigate("admin")} />}

        <div className="sre-view-head">
          <div>
            <div className="sre-view-eyebrow">{view === "admin" ? "Control plane" : "Operations"}</div>
            <h1 className="sre-view-title">{active.label}</h1>
            <p className="sre-view-subtitle">{active.sub}</p>
          </div>
          <span className="sre-context-chip" style={{ fontFamily: MONO }}>{period}</span>
        </div>

        <div className="sre-content">
          <div className="sre-content-inner" key={view} style={{ animation: "sreIn .2s ease both" }}>
            {view === "command" && <Command />}
            {view === "one-shot" && <OneShot />}
            {view === "watch" && <Watch svcName={svc} setSvc={setSvc} can={can} />}
            {view === "alerts" && <Alerts can={can} />}
            {view === "servers" && <Servers />}
            {view === "admin" && <Admin user={user} onNavigate={navigate} />}
          </div>
        </div>
      </main>
    </div>
  );
}
