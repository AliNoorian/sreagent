import React, { useState, useEffect, useMemo } from "react";

/* ===========================================================================
   SREAgent console
   Sign in (try any password, or use SSO), then switch between the three
   dashboards. The role picker in the user menu really does gate the UI —
   drop to Viewer and the silence, acknowledge and admin controls go away.
   =========================================================================== */

const MONO = '"SFMono-Regular", "JetBrains Mono", Menlo, Consolas, monospace';
const SANS = 'ui-sans-serif, -apple-system, "Segoe UI", Roboto, sans-serif';

const C = {
  bg: "#080C14", panel: "#101724", panelHi: "#16202F", line: "#223047",
  text: "#E8EDF5", muted: "#8397AE", dim: "#566A82",
  ice: "#62B6FF", mint: "#4ED4A9", gold: "#F0B34A", rose: "#FF6183", violet: "#9B8CF0",
};

const PRODUCT_NAME = "SREAgent";
const PRODUCT_WORDMARK = "SREAGENT";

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

const ROLE_RANK = { Viewer: 0, Editor: 1, Admin: 2 };

/* --- primitives ----------------------------------------------------------- */
const Label = ({ children, style }) => (
  <div style={{ font: `500 9.5px ${MONO}`, letterSpacing: "0.15em", textTransform: "uppercase",
    color: C.dim, ...style }}>{children}</div>
);

const DsBadge = ({ ds }) => (
  <span style={{ font: `500 8px ${MONO}`, letterSpacing: "0.1em", color: DS[ds].color,
    border: `1px solid ${DS[ds].color}44`, background: `${DS[ds].color}12`,
    padding: "1.5px 5px", borderRadius: 2 }}>{DS[ds].label}</span>
);

function Panel({ title, ds, right, children, pad = 14, note, style }) {
  return (
    <div style={{ background: C.panel, border: `1px solid ${C.line}`, borderRadius: 4,
      display: "flex", flexDirection: "column", minWidth: 0, ...style }}>
      {title && (
        <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "9px 13px",
          borderBottom: `1px solid ${C.line}` }}>
          <Label>{title}</Label>
          {ds && <DsBadge ds={ds} />}
          <div style={{ flex: 1 }} />
          {right}
        </div>
      )}
      <div style={{ padding: pad, flex: 1, minWidth: 0 }}>{children}</div>
      {note && (
        <div style={{ padding: "0 13px 10px", font: `400 10.5px/1.5 ${SANS}`, color: C.dim }}>{note}</div>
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
  const base = { font: `500 11px ${MONO}`, padding: "6px 12px", borderRadius: 3,
    cursor: disabled ? "not-allowed" : "pointer", opacity: disabled ? 0.35 : 1,
    transition: "opacity .15s", ...style };
  const kinds = {
    primary: { background: C.ice, border: "none", color: "#06101C" },
    warn: { background: C.gold, border: "none", color: "#141008" },
    ghost: { background: "transparent", border: `1px solid ${C.line}`, color: C.muted },
  };
  return (
    <button disabled={disabled} title={title} onClick={onClick} style={{ ...kinds[kind], ...base }}>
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

/* --- login ---------------------------------------------------------------- */
function Login({ onIn }) {
  const [mode, setMode] = useState("form");
  const [email, setEmail] = useState("m.okafor@acme.io");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = () => {
    if (pw.length < 1) { setErr("Enter your password to continue."); return; }
    setBusy(true);
    setTimeout(() => onIn({ name: "Maya Okafor", login: email, role: "Admin", via: "password" }), 550);
  };
  const sso = () => { setMode("sso"); setTimeout(() =>
    onIn({ name: "Maya Okafor", login: email, role: "Admin", via: "Okta" }), 900); };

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
              <button onClick={sso} style={{ width: "100%", background: C.panelHi,
                border: `1px solid ${C.line}`, color: C.text, font: `500 12.5px ${SANS}`,
                padding: "11px 14px", borderRadius: 3, cursor: "pointer", display: "flex",
                alignItems: "center", justifyContent: "center", gap: 9 }}>
                <span style={{ width: 7, height: 7, borderRadius: 2, background: C.ice }} />
                Continue with Okta
              </button>
              <div style={{ display: "flex", alignItems: "center", gap: 11, margin: "18px 0" }}>
                <div style={{ flex: 1, height: 1, background: C.line }} />
                <span style={{ font: `400 9.5px ${MONO}`, color: C.dim, letterSpacing: "0.12em" }}>OR</span>
                <div style={{ flex: 1, height: 1, background: C.line }} />
              </div>

              <Label style={{ marginBottom: 6 }}>Email</Label>
              <input value={email} onChange={(e) => setEmail(e.target.value)}
                style={inputStyle} />
              <Label style={{ margin: "14px 0 6px" }}>Password</Label>
              <input type="password" value={pw} placeholder="anything works in the demo"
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
                Admins are required to confirm a second factor. Sessions last 12 hours
                and end after 2 hours idle.
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const inputStyle = {
  width: "100%", boxSizing: "border-box", background: "#0A1018",
  border: `1px solid ${C.line}`, borderRadius: 3, color: C.text,
  font: `400 12.5px ${MONO}`, padding: "10px 12px", outline: "none",
};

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

      <div style={{ display: "grid", gridTemplateColumns: "1.35fr 1fr", gap: 10 }}>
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

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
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
        <select value={svcName} onChange={(e) => setSvc(e.target.value)}
          style={{ ...inputStyle, width: "auto", padding: "6px 10px", fontSize: 11.5 }}>
          {SERVICES.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
        </select>
        <Label style={{ marginLeft: 8 }}>env</Label>
        <select style={{ ...inputStyle, width: "auto", padding: "6px 10px", fontSize: 11.5 }}>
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

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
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

      <Panel title={`Ask ${PRODUCT_NAME}`} right={<DsBadge ds="prom" />}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <input placeholder="What changed in the last hour?" style={{ ...inputStyle, flex: 1, minWidth: 200 }} />
          <Btn kind="primary" disabled={!can("Editor")}
            title={can("Editor") ? "" : "Viewers cannot start investigations"}>Investigate</Btn>
        </div>
        <div style={{ font: `400 10.5px/1.6 ${SANS}`, color: C.dim, marginTop: 10 }}>
          Runs on your model, reads through the same query gateway you do, and can propose a
          rollback but never execute one.
        </div>
      </Panel>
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
    <div style={{ display: "grid", gridTemplateColumns: "1.7fr 1fr", gap: 10, alignItems: "start" }}>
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
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [adminToken, setAdminToken] = useState("");
  const [testResult, setTestResult] = useState("");
  const [testing, setTesting] = useState(false);

  const loadStatus = async () => {
    setLoading(true);
    try {
      const response = await fetch("/copilot-api/v1/llm/status", {
        headers: { Accept: "application/json" },
      });
      const body = await response.json();
      setStatus({ ...body, ok: response.ok });
    } catch {
      setStatus({
        ok: false,
        configured: false,
        reason: "copilot runtime is not reachable from this preview",
      });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { loadStatus(); }, []);

  const testConnection = async () => {
    if (!adminToken) {
      setTestResult("Enter the SREAgent admin token first.");
      return;
    }
    setTesting(true);
    setTestResult("");
    try {
      const response = await fetch("/copilot-api/v1/llm/test", {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${adminToken}`,
        },
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      const modelState = body.model_available === false ? "model not listed" : "model available";
      setTestResult(`Connected in ${body.latency_ms}ms · ${modelState}`);
      await loadStatus();
    } catch (error) {
      setTestResult(`Connection failed · ${error.message}`);
    } finally {
      setTesting(false);
    }
  };

  const configured = status?.configured === true;
  const statusColor = configured ? C.mint : status?.ok === false ? C.rose : C.dim;
  const field = (label, value) => (
    <label key={label}>
      <Label style={{ marginBottom: 6 }}>{label}</Label>
      <input value={value} readOnly style={{ ...inputStyle, color: C.muted }} />
    </label>
  );

  return (
    <Panel title="LLM provider" style={{ gridColumn: "span 2" }}
      right={
        <span style={{ font: `500 9.5px ${MONO}`, color: statusColor }}>
          {loading ? "checking…" : configured ? "configured" : "needs configuration"}
        </span>
      }
      note="Runtime values come from LLM_BASE_URL, LLM_MODEL and LLM_API_KEY or LLM_API_KEY_FILE. The provider key never reaches the browser.">
      <div style={{ display: "grid", gridTemplateColumns: ".8fr 1.5fr 1.2fr", gap: 10 }}>
        {field("provider", status?.provider || "openai_compatible")}
        {field("custom /v1 base URL", status?.base_url || "https://llm.example.com/v1")}
        {field("model", status?.model || "your-tool-capable-model")}
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: 10,
        alignItems: "end", marginTop: 11 }}>
        {field("provider API key", status?.api_key_configured ? "Configured ••••••••••••" : "Not configured")}
        <label>
          <Label style={{ marginBottom: 6 }}>SREAgent admin token</Label>
          <input type="password" value={adminToken}
            onChange={(event) => setAdminToken(event.target.value)}
            autoComplete="off" placeholder="Required only for connection test"
            style={inputStyle} />
        </label>
        <Btn kind="primary" disabled={testing || !configured} onClick={testConnection}
          style={{ minWidth: 142, height: 37 }}>
          {testing ? "Testing…" : "Test connection"}
        </Btn>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 10,
        minHeight: 18, font: `400 10.5px ${MONO}`, color: testResult.startsWith("Connected") ? C.mint : C.gold }}>
        <span>{testResult || status?.reason || "Bearer authentication · TLS verification · bounded retries"}</span>
        <button onClick={loadStatus} style={{ marginLeft: "auto", background: "none",
          border: "none", color: C.ice, font: `500 10px ${MONO}`, cursor: "pointer" }}>
          refresh status
        </button>
      </div>
    </Panel>
  );
}

function Admin() {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, alignItems: "start" }}>
      <Panel title="Datasources" ds="pg"
        note="Credentials are encrypted with SREAGENT_SECRET_KEY and never sent to the browser.">
        {[["prometheus", "http://prometheus:9090", "healthy", C.mint],
          ["loki", "http://loki:3100", "healthy", C.mint],
          ["tempo", "http://tempo:3200", "healthy", C.mint],
          ["alertmanager", "http://alertmanager:9093", "healthy", C.mint],
          ["clickhouse", "http://clickhouse:8123", "not configured", C.dim]].map(([n, u, s, c]) => (
          <div key={n} style={{ display: "flex", alignItems: "center", gap: 10, padding: "8px 0",
            borderBottom: `1px solid rgba(34,48,71,.5)` }}>
            <span style={{ width: 6, height: 6, borderRadius: "50%", background: c }} />
            <span style={{ font: `500 11.5px ${MONO}`, color: C.text, width: 96 }}>{n}</span>
            <span style={{ font: `400 10.5px ${MONO}`, color: C.dim, flex: 1 }}>{u}</span>
            <span style={{ font: `400 10px ${MONO}`, color: c }}>{s}</span>
          </div>
        ))}
      </Panel>

      <Panel title="Sign-in methods" ds="pg"
        note="Group claims are re-applied on every sign-in, so removing someone in Okta cuts their session immediately.">
        {[["Okta (OIDC)", "enabled · 41 users", C.mint],
          ["Password", "enabled · 3 users", C.gold],
          ["GitHub OAuth", "disabled", C.dim],
          ["SAML", "disabled", C.dim],
          ["Anonymous read-only", "disabled", C.dim]].map(([n, s, c]) => (
          <div key={n} style={{ display: "flex", justifyContent: "space-between", padding: "8px 0",
            borderBottom: `1px solid rgba(34,48,71,.5)` }}>
            <span style={{ font: `400 11.5px ${MONO}`, color: C.text }}>{n}</span>
            <span style={{ font: `400 10.5px ${MONO}`, color: c }}>{s}</span>
          </div>
        ))}
        <div style={{ marginTop: 12, padding: 10, background: "#0A1018",
          border: `1px solid ${C.line}`, borderRadius: 3 }}>
          <Label style={{ marginBottom: 6 }}>group mappings</Label>
          <pre style={{ font: `400 10px/1.6 ${MONO}`, color: C.mint, margin: 0, whiteSpace: "pre-wrap" }}>
{`sre-*   → main / admin  / team sre
eng-*   → main / editor
*       → main / viewer`}</pre>
        </div>
      </Panel>

      <LLMProviderPanel />

      <Panel title="Teams and permissions" ds="pg" style={{ gridColumn: "span 2" }}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 2fr .8fr", gap: 8,
          paddingBottom: 7, borderBottom: `1px solid ${C.line}` }}>
          {["team", "members", "grants", "on-call"].map((h) => <Label key={h}>{h}</Label>)}
        </div>
        {[["sre", 6, "folders:* write · alerts:* silence · admin:datasources admin", "yes"],
          ["payments", 11, "folders:watch write · alerts:* ack", "yes"],
          ["risk", 4, "folders:watch read · alerts:* ack", "yes"],
          ["growth", 9, "folders:watch read", "no"]].map(([t, m, g, o]) => (
          <div key={t} style={{ display: "grid", gridTemplateColumns: "1fr 1fr 2fr .8fr", gap: 8,
            padding: "8px 0", borderBottom: `1px solid rgba(34,48,71,.5)` }}>
            <span style={{ font: `500 11.5px ${MONO}`, color: C.text }}>{t}</span>
            <span style={{ font: `400 11px ${MONO}`, color: C.muted }}>{m}</span>
            <span style={{ font: `400 10px ${MONO}`, color: C.dim }}>{g}</span>
            <span style={{ font: `400 10.5px ${MONO}`, color: o === "yes" ? C.mint : C.dim }}>{o}</span>
          </div>
        ))}
      </Panel>

      <Panel title="Audit log" ds="pg" style={{ gridColumn: "span 2" }}
        note="Append-only. The API role has INSERT and SELECT, no UPDATE, no DELETE.">
        {[["09:41:02", "m.okafor", "auth.login.sso", "allow", "provider=Okta"],
          ["09:41:19", "m.okafor", "alert.ack", "allow", "checkout/availability"],
          ["09:38:44", "ci-deploy-bot", "query.run", "allow", "token hd_sa_7f2… prometheus"],
          ["09:31:07", "t.nguyen", "admin.users.read", "deny", "missing admin:users#admin"],
          ["09:12:55", "a.reyes", "alert.silence", "allow", "media-resize, 3h"]].map((r) => (
          <div key={r[0]} style={{ display: "grid",
            gridTemplateColumns: ".7fr 1fr 1.2fr .6fr 2fr", gap: 8, padding: "6px 0",
            borderBottom: `1px solid rgba(34,48,71,.5)`, font: `400 10.5px ${MONO}` }}>
            <span style={{ color: C.dim }}>{r[0]}</span>
            <span style={{ color: C.text }}>{r[1]}</span>
            <span style={{ color: C.muted }}>{r[2]}</span>
            <span style={{ color: r[3] === "deny" ? C.rose : C.mint }}>{r[3]}</span>
            <span style={{ color: C.dim }}>{r[4]}</span>
          </div>
        ))}
      </Panel>
    </div>
  );
}

/* --- shell ---------------------------------------------------------------- */
export default function SREAgentConsole() {
  const [user, setUser] = useState(null);
  const [role, setRole] = useState("Admin");
  const [view, setView] = useState("command");
  const [svc, setSvc] = useState("checkout");
  const [menu, setMenu] = useState(false);

  const can = (needed) => ROLE_RANK[role] >= ROLE_RANK[needed];

  useEffect(() => { if (view === "admin" && role !== "Admin") setView("command"); }, [role, view]);

  const css = (
    <style>{`
      @keyframes sreDrift { 0% { transform: translate3d(0,0,0) scale(1) }
        100% { transform: translate3d(4%, -3%, 0) scale(1.12) } }
      @keyframes srePulse { 0%,100% { opacity:.35 } 50% { opacity:1 } }
      @keyframes sreIn { from { opacity:0; transform: translateY(4px) } to { opacity:1; transform:none } }
      @media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important } }
      ::-webkit-scrollbar { width: 9px; height: 9px }
      ::-webkit-scrollbar-thumb { background: #24344B; border-radius: 5px }
      ::-webkit-scrollbar-track { background: transparent }
      select, input, button { font-family: inherit }
      select option { background: #101724 }
    `}</style>
  );

  if (!user) return <>{css}<Login onIn={(u) => { setUser(u); setRole(u.role); }} /></>;

  const NAV = [
    { id: "command", label: "Command", sub: "fleet & budgets" },
    { id: "watch", label: "Watch", sub: "service signals" },
    { id: "alerts", label: "Alerts", sub: "firing & on-call" },
    ...(can("Admin") ? [{ id: "admin", label: "Admin", sub: "access & sources" }] : []),
  ];
  const active = NAV.find((n) => n.id === view) || NAV[0];

  return (
    <div style={{ background: C.bg, color: C.text, height: 780, display: "flex",
      flexDirection: "column", fontFamily: SANS, borderRadius: 5, overflow: "hidden",
      border: `1px solid ${C.line}` }}>
      {css}

      {/* top bar */}
      <div style={{ display: "flex", alignItems: "center", gap: 16, padding: "0 15px", height: 48,
        borderBottom: `1px solid ${C.line}`, background: C.panelHi, flexShrink: 0 }}>
        <span style={{ font: `500 12px ${MONO}`, letterSpacing: "0.26em", color: C.ice }}>
          {PRODUCT_WORDMARK}
        </span>
        <span style={{ font: `400 10.5px ${MONO}`, color: C.dim,
          border: `1px solid ${C.line}`, padding: "3px 8px", borderRadius: 2 }}>
          acme · main
        </span>
        <div style={{ display: "flex", gap: 2, marginLeft: 8 }}>
          {NAV.map((n) => (
            <button key={n.id} onClick={() => setView(n.id)}
              style={{ background: view === n.id ? C.panel : "transparent",
                border: `1px solid ${view === n.id ? C.line : "transparent"}`,
                borderBottom: view === n.id ? `1px solid ${C.ice}` : "1px solid transparent",
                color: view === n.id ? C.text : C.muted, font: `500 11.5px ${MONO}`,
                padding: "6px 13px", borderRadius: 3, cursor: "pointer" }}>
              {n.label}
            </button>
          ))}
        </div>
        <div style={{ flex: 1 }} />
        {ALERTS.filter((a) => a.sev === "page").length > 0 && (
          <span onClick={() => setView("alerts")} style={{ display: "flex", alignItems: "center", gap: 6,
            font: `500 10.5px ${MONO}`, color: C.rose, cursor: "pointer",
            border: `1px solid ${C.rose}44`, background: `${C.rose}12`,
            padding: "4px 9px", borderRadius: 2 }}>
            <span style={{ width: 5, height: 5, borderRadius: "50%", background: C.rose,
              animation: "srePulse 1.4s ease-in-out infinite" }} />
            2 pages
          </span>
        )}
        <div style={{ position: "relative" }}>
          <button onClick={() => setMenu(!menu)} style={{ display: "flex", alignItems: "center", gap: 8,
            background: "transparent", border: `1px solid ${C.line}`, borderRadius: 3,
            padding: "5px 10px", cursor: "pointer", color: C.text }}>
            <span style={{ width: 20, height: 20, borderRadius: 3, background: C.violet,
              font: `500 9.5px ${MONO}`, color: "#0A0D18", display: "flex",
              alignItems: "center", justifyContent: "center" }}>MO</span>
            <span style={{ font: `400 11px ${MONO}` }}>{user.name.split(" ")[0]}</span>
            <span style={{ font: `500 8.5px ${MONO}`, letterSpacing: "0.1em", color: C.ice,
              border: `1px solid ${C.ice}44`, padding: "1px 5px", borderRadius: 2,
              textTransform: "uppercase" }}>{role}</span>
          </button>
          {menu && (
            <div style={{ position: "absolute", right: 0, top: 38, width: 232, background: C.panel,
              border: `1px solid ${C.line}`, borderRadius: 4, padding: 12, zIndex: 20,
              boxShadow: "0 12px 32px rgba(0,0,0,.5)", animation: "sreIn .15s ease both" }}>
              <div style={{ font: `400 11px ${MONO}`, color: C.text }}>{user.login}</div>
              <div style={{ font: `400 10px ${MONO}`, color: C.dim, marginTop: 4 }}>
                signed in via {user.via} · teams: sre, payments
              </div>
              <div style={{ height: 1, background: C.line, margin: "11px 0" }} />
              <Label style={{ marginBottom: 7 }}>view as role</Label>
              <div style={{ display: "flex", gap: 5 }}>
                {["Viewer", "Editor", "Admin"].map((r) => (
                  <button key={r} onClick={() => setRole(r)}
                    style={{ flex: 1, background: role === r ? C.ice : "transparent",
                      border: `1px solid ${role === r ? C.ice : C.line}`,
                      color: role === r ? "#06101C" : C.muted, font: `500 10px ${MONO}`,
                      padding: "5px 0", borderRadius: 2, cursor: "pointer" }}>{r}</button>
                ))}
              </div>
              <div style={{ font: `400 10px/1.55 ${SANS}`, color: C.dim, marginTop: 9 }}>
                Really gates the UI — Viewer loses ack, silence and admin.
              </div>
              <div style={{ height: 1, background: C.line, margin: "11px 0" }} />
              <button onClick={() => { setUser(null); setMenu(false); }}
                style={{ background: "none", border: "none", color: C.muted,
                  font: `400 11px ${MONO}`, cursor: "pointer", padding: 0 }}>Sign out</button>
            </div>
          )}
        </div>
      </div>

      {/* view header */}
      <div style={{ display: "flex", alignItems: "baseline", gap: 12, padding: "13px 16px 0" }}>
        <span style={{ font: `500 17px ${MONO}`, letterSpacing: "-0.01em" }}>{active.label}</span>
        <span style={{ font: `400 11px ${MONO}`, color: C.dim }}>{active.sub}</span>
        <div style={{ flex: 1 }} />
        <span style={{ font: `400 10.5px ${MONO}`, color: C.dim }}>
          {view === "command" ? "last 30d" : view === "alerts" ? "last 24h" : "last 6h · 30s refresh"}
        </span>
      </div>

      <div style={{ flex: 1, overflowY: "auto", padding: 16, minHeight: 0 }}>
        <div key={view} style={{ animation: "sreIn .22s ease both" }}>
          {view === "command" && <Command />}
          {view === "watch" && <Watch svcName={svc} setSvc={setSvc} can={can} />}
          {view === "alerts" && <Alerts can={can} />}
          {view === "admin" && <Admin />}
        </div>
      </div>
    </div>
  );
}
