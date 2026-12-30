/* ==========================================================================
   AXIOM — SciGraph shared client library (zero-dep, no framework)
   Component names follow SCIGRAPH_COMPONENT_REGISTRY.md (sg-* / ax-*).
   ========================================================================== */
"use strict";

window.SG = (function () {
  const CTX = window.SG_CTX || {};

  /* ---------- escaping ---------- */
  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /* ---------- API client (mirrors server AuthGate: Bearer token) ---------- */
  const TOKEN_KEY = "scigraph.bearer_token";

  function token() {
    try { return window.localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; }
  }
  function setToken(value) {
    try {
      if (value) window.localStorage.setItem(TOKEN_KEY, value);
      else window.localStorage.removeItem(TOKEN_KEY);
    } catch (e) { /* storage unavailable — token stays in-memory only */ }
  }
  function authState() {
    // 'token' when a token is stored; 'open' when none (server may still allow).
    return token() ? "token" : "open";
  }
  function accountsEnabled() {
    return !!CTX.accounts_enabled;
  }

  async function login(email, password) {
    return api("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: email, password: password }),
    });
  }
  async function logout() {
    try {
      await api("/api/v1/auth/logout", { method: "POST" });
    } catch (e) { /* session may already be gone — still clear locally */ }
    setToken("");
  }
  async function me() {
    return api("/api/v1/auth/me");
  }
  async function requestPasswordReset(email) {
    return api("/api/v1/auth/password-reset/request", {
      method: "POST",
      body: JSON.stringify({ email: email }),
    });
  }
  async function confirmPasswordReset(token, password) {
    return api("/api/v1/auth/password-reset/confirm", {
      method: "POST",
      body: JSON.stringify({ token: token, password: password }),
    });
  }

  async function api(path, options) {
    const opts = options || {};
    const headers = Object.assign({}, opts.headers || {});
    const t = token();
    if (t) headers["Authorization"] = "Bearer " + t;
    if (opts.body !== undefined && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(path, Object.assign({}, opts, { headers: headers }));
    let data = null;
    const ctype = resp.headers.get("Content-Type") || "";
    if (ctype.includes("application/json")) {
      try { data = await resp.json(); } catch (e) { data = null; }
    } else {
      try { data = await resp.text(); } catch (e) { data = ""; }
    }
    if (!resp.ok) {
      const err = new Error(
        (data && data.error) ? data.error : ("HTTP " + resp.status)
      );
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  /* ---------- designed-absence helpers ---------- */
  function absence(reason) {
    // reason examples: "not reported", "SOURCE-MISSING", "UNMAPPED"
    return '<span class="sg-absence">— ' + esc(reason) + "</span>";
  }
  function unmapped(reason, extra) {
    return '<div class="sg-unmapped" role="note">'
      + '<span class="sg-mono-tag">UNMAPPED</span>'
      + '<span>' + esc(reason) + "</span>"
      + (extra ? '<span class="sg-caption">' + esc(extra) + "</span>" : "")
      + "</div>";
  }
  function working(label) {
    return '<span class="sg-skeleton-tag" role="status">[WORKING] '
      + esc(label || "loading") + "</span>";
  }
  function errorBanner(err) {
    const msg = err && err.message ? err.message : String(err);
    const hint = err && err.status === 401
      ? " — set a Bearer token in Settings (or run the server without --tokens)"
      : "";
    return '<div class="sg-banner error" role="alert">'
      + '<span class="sg-mono-tag">!</span> ' + esc(msg + hint) + "</div>";
  }

  /* ---------- live region announcements ---------- */
  function announce(message) {
    const el = document.getElementById("sg-live");
    if (el) el.textContent = message;
  }

  /* ---------- accession system (GRAPHIC_LANGUAGE §3) ----------
     Serial is a deterministic per-corpus ordinal: claims/papers are sorted
     by their stable id and numbered from 1. Prefixes: CLM PPR CONTRA EXP SPAN. */
  function accession(prefix, serial, state) {
    const serialText = String(serial).padStart(4, "0");
    return '<span class="sg-acc" title="' + esc(prefix) + "-" + esc(serialText)
      + (state ? " · " + esc(state) : "") + '">'
      + '<span class="serial">' + esc(prefix) + "-" + esc(serialText) + "</span>"
      + (state ? '<span class="state">· ' + esc(state) + "</span>" : "")
      + "</span>";
  }
  function accessionCompact(prefix, serial, lozengeState, stateLabel) {
    return '<span class="sg-acc compact">'
      + lozenge(lozengeState)
      + '<span class="serial">' + esc(prefix) + "-" + esc(String(serial).padStart(4, "0")) + "</span>"
      + (stateLabel ? '<span class="state">' + esc(stateLabel) + "</span>" : "")
      + "</span>";
  }

  /* ---------- state lozenge — shape IS the channel ----------
     filled=verified · outline=candidate · hatched=contested ·
     dashed=proposed/insufficient · diamond=imported result */
  function lozenge(state) {
    const cls = {
      verified: "filled verified",
      candidate: "outline",
      contested: "hatched",
      insufficient: "dashed",
      proposed: "dashed",
      reviewed: "filled",
      rejected: "hatched",
      imported: "diamond",
      missing: "dashed",
    }[state] || "outline";
    return '<span class="sg-lozenge ' + cls + '" aria-hidden="true"></span>';
  }

  function stateLabel(state) {
    return {
      verified: "VERIFIED", candidate: "CANDIDATE", contested: "CONTESTED",
      insufficient: "INSUFFICIENT", proposed: "PROPOSED",
      reviewed: "REVIEWED", rejected: "REJECTED", imported: "RESULT-IMPORTED",
      missing: "SOURCE-MISSING",
    }[state] || String(state || "").toUpperCase();
  }

  function tag(text, opts) {
    const o = opts || {};
    const cls = ["sg-tag"];
    if (o.strong) cls.push("strong");
    if (o.dashed) cls.push("dashed");
    if (o.signal) cls.push("signal");       // PASS only
    if (o.fail) cls.push("fail");
    if (o.inkfield) cls.push("inkfield");
    return '<span class="' + cls.join(" ") + '">' + esc(text) + "</span>";
  }

  /* ---------- honesty line — mandatory wherever citations render ---------- */
  function honestyLine() {
    return '<p class="sg-honesty"><b>Verified source ≠ scientific truth.</b>'
      + " Quotation, DOI, and statistics confirmed verbatim against the source"
      + " text — not study quality, novelty, or truth.</p>";
  }

  /* ---------- direction display: symbol + word, never symbol alone ---------- */
  function directionLabel(direction) {
    const d = String(direction || "");
    if (d === "increases") return "↑ increases";
    if (d === "decreases") return "↓ decreases";
    if (d === "no_effect") return "· no effect";
    return absence("direction not reported");
  }
  function directionArrow(direction) {
    if (direction === "increases") return "↑";
    if (direction === "decreases") return "↓";
    if (direction === "no_effect") return "·";
    return "—";
  }

  /* ---------- claim field helpers ---------- */
  function claimTupleText(claim) {
    const t = claim.claim_tuple || {};
    return "intervention: " + (t.intervention || absence("not reported")) + "\n"
      + "condition:     " + (t.condition || absence("not reported")) + "\n"
      + "outcome:       " + (t.outcome || absence("not reported")) + "\n"
      + "direction:     " + (t.direction || absence("not reported"))
      + (t.comparator && t.comparator !== "control"
          ? "\ncomparator:    " + t.comparator : "");
  }

  function claimStats(claim) {
    const s = claim.statistics || {};
    const bits = [];
    if (s.p_operator != null && s.p_value_raw) {
      bits.push("p " + s.p_operator + " " + s.p_value_raw);
    } else {
      bits.push("p " + absence("not reported"));
    }
    bits.push("n " + (s.sample_size_raw || absence("not reported")));
    if (s.effect_size_raw) bits.push(s.effect_size_raw);
    else bits.push("effect " + absence("not reported"));
    return bits;
  }

  /* ---------- claim glyph (GRAPHIC_LANGUAGE §2 — deterministic) ----------
     seed = sha256(paper_id + "|" + normalized_tuple + "|" + span_start)
     cells = 9 nibbles → primitives 0..8 via nibble % 9. */
  const GLYPH_PRIMITIVES = ["□", "▨", "▩", "╳", "╱", "○", "●", "─", "┼"];

  function _normalizeEntity(raw) {
    return String(raw == null ? "" : raw)
      .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim().replace(/\s+/g, " ");
  }

  function glyphSeed(claim) {
    const t = claim.claim_tuple || {};
    const tuple = [_normalizeEntity(t.intervention), _normalizeEntity(t.condition),
      _normalizeEntity(t.outcome)].join("×");
    const spanStart = claim.evidence_span ? claim.evidence_span.start_char : 0;
    return String(claim.paper_id || "") + "|" + tuple + "|" + spanStart;
  }

  function mintGlyph(claim) {
    const hex = sha256Hex(glyphSeed(claim));
    const cells = [];
    for (let i = 0; i < 9; i++) {
      const nibble = parseInt(hex[i], 16);
      cells.push(GLYPH_PRIMITIVES[nibble % GLYPH_PRIMITIVES.length]);
    }
    return cells;
  }

  function glyphHtml(claim, opts) {
    const o = opts || {};
    const cells = mintGlyph(claim).map(function (c) {
      return "<span>" + esc(c) + "</span>";
    }).join("");
    return '<span class="sg-glyph' + (o.contested ? " contested" : "")
      + '" role="img" aria-label="claim glyph, deterministic sha256 mint">'
      + cells + "</span>";
  }

  /* Minimal synchronous SHA-256 over UTF-8 bytes (the glyph mint spec is
     synchronous and offline-safe; claim tuples may contain non-ASCII). */
  function sha256Hex(input) {
    function utf8Bytes(str) {
      const bytes = [];
      for (let i = 0; i < str.length; i++) {
        let c = str.charCodeAt(i);
        if (c < 0x80) {
          bytes.push(c);
        } else if (c < 0x800) {
          bytes.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
        } else if (c >= 0xd800 && c <= 0xdbff && i + 1 < str.length) {
          const c2 = str.charCodeAt(i + 1);
          if (c2 >= 0xdc00 && c2 <= 0xdfff) {
            c = 0x10000 + ((c - 0xd800) << 10) + (c2 - 0xdc00);
            i++;
            bytes.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 0x3f),
              0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
          } else {
            bytes.push(0xef, 0xbf, 0xbd);
          }
        } else {
          bytes.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f),
            0x80 | (c & 0x3f));
        }
      }
      return bytes;
    }
    let ascii = "";
    const raw = utf8Bytes(String(input));
    for (let i = 0; i < raw.length; i++) ascii += String.fromCharCode(raw[i]);
    function rr(v, a) { return (v >>> a) | (v << (32 - a)); }
    const maxWord = Math.pow(2, 32);
    let result = "";
    const words = [];
    const asciiBitLength = ascii.length * 8;
    let hash = sha256Hex.h = sha256Hex.h || [];
    const k = sha256Hex.k = sha256Hex.k || [];
    let primeCounter = k.length;
    const isComposite = {};
    for (let candidate = 2; primeCounter < 64; candidate++) {
      if (!isComposite[candidate]) {
        for (let i = 0; i < 313; i += candidate) isComposite[i] = candidate;
        hash[primeCounter] = (Math.pow(candidate, 0.5) * maxWord) | 0;
        k[primeCounter++] = (Math.pow(candidate, 1 / 3) * maxWord) | 0;
      }
    }
    ascii += "\x80";
    while ((ascii.length % 64) - 56) ascii += "\x00";
    for (let i = 0; i < ascii.length; i++) {
      const j = ascii.charCodeAt(i);
      if (j >> 8) return ""; // ASCII only
      words[i >> 2] |= j << (((3 - i) % 4) * 8);
    }
    words[words.length] = (asciiBitLength / maxWord) | 0;
    words[words.length] = asciiBitLength;
    for (let j = 0; j < words.length;) {
      const w = words.slice(j, j += 16);
      const oldHash = hash.slice(0, 8);
      hash = hash.slice(0, 8);
      for (let i = 0; i < 64; i++) {
        const w15 = w[i - 15], w2 = w[i - 2];
        const a = hash[0], e = hash[4];
        const temp1 = hash[7]
          + (rr(e, 6) ^ rr(e, 11) ^ rr(e, 25))
          + ((e & hash[5]) ^ (~e & hash[6]))
          + k[i]
          + (w[i] = (i < 16) ? w[i] : (
            w[i - 16]
            + (rr(w15, 7) ^ rr(w15, 18) ^ (w15 >>> 3))
            + w[i - 7]
            + (rr(w2, 17) ^ rr(w2, 19) ^ (w2 >>> 10))
          ) | 0);
        const temp2 = (rr(a, 2) ^ rr(a, 13) ^ rr(a, 22))
          + ((a & hash[1]) ^ (a & hash[2]) ^ (hash[1] & hash[2]));
        hash = [(temp1 + temp2) | 0].concat(hash);
        hash[4] = (hash[4] + temp1) | 0;
      }
      for (let i = 0; i < 8; i++) hash[i] = (hash[i] + oldHash[i]) | 0;
    }
    for (let i = 0; i < 8; i++) {
      for (let j = 3; j + 1; j--) {
        const b = (hash[i] >> (j * 8)) & 255;
        result += ((b < 16) ? 0 : "") + b.toString(16);
      }
    }
    return result;
  }

  /* ---------- claim card (sg-claim-card) ---------- */
  function claimCard(claim, opts) {
    const o = opts || {};
    const span = claim.evidence_span || {};
    const stats = claimStats(claim).map(function (s) { return "<span>" + s + "</span>"; }).join("");
    const cls = ["sg-claim-card"];
    if (o.contested) cls.push("contested");
    if (o.rejected) cls.push("rejected");
    const headState = o.state || "verified";
    return '<article class="' + cls.join(" ") + '" data-claim-id="' + esc(claim.claim_id) + '">'
      + '<header class="sg-claim-card-head">'
      + '<span class="sg-mono-tag">' + esc(claim.claim_id) + "</span>"
      + '<span>' + lozenge(headState)
      + '<span class="sg-mono-tag" style="margin-left:6px">'
      + esc(stateLabel(headState)) + "</span></span>"
      + "</header>"
      + '<p class="sg-claim-direction">' + directionLabel(claim.claim_tuple && claim.claim_tuple.direction) + "</p>"
      + '<p class="sg-small" style="padding:0 16px;color:var(--sg-ink-70)">'
      + esc((claim.claim_tuple && claim.claim_tuple.outcome) || "") + "</p>"
      + '<div class="sg-stat-row">' + stats + "</div>"
      + '<div class="sg-tuple"><span class="k">' + claimTupleText(claim)
        .split("\n").map(function (l) {
          const idx = l.indexOf(":");
          return idx > 0 ? '<span class="k">' + esc(l.slice(0, idx + 1)) + "</span>" + esc(l.slice(idx + 1)) : esc(l);
        }).join("\n") + "</div>"
      + '<div style="padding:0 16px 14px;display:flex;align-items:center;gap:12px">'
      + glyphHtml(claim, { contested: o.contested })
      + '<span class="sg-caption sg-muted">glyph · sha256 · deterministic</span>'
      + "</div>"
      + '<div style="padding:0 16px 14px">'
      + '<span class="sg-label">doi</span><span class="sg-mono-data">'
      + esc(claim.doi || absence("SOURCE-MISSING")) + "</span></div>"
      + '<div style="padding:0 16px 14px">'
      + '<span class="sg-label">evidence span</span>'
      + evidenceQuote(claim)
      + '<span class="sg-span-address">[' + esc(String(span.section || "section"))
      + " " + esc(span.start_char != null ? span.start_char : "?") + ":"
      + esc(span.end_char != null ? span.end_char : "?") + "] · "
      + esc(claim.paper_id || "") + "</span></div>"
      + "</article>";
  }

  function evidenceQuote(claim) {
    const span = claim.evidence_span || {};
    const text = span.verbatim_text;
    if (!text) return absence("SOURCE-MISSING — no verbatim span recorded");
    return '<blockquote class="sg-evidence-quote">' + esc(text) + "</blockquote>";
  }

  function emptyState(message) {
    return '<div class="sg-empty" role="note">' + esc(message || "No data in this workspace yet.") + "</div>";
  }

  /* ---------- edge legend (always printed in graph views) ---------- */
  function edgeLegend() {
    return '<div class="sg-edge-legend" aria-label="Edge legend">'
      + '<div class="t">EDGE LEGEND — ALWAYS ON</div>'
      + '<div class="row"><span class="sg-edge-swatch"></span>SUPPORTS</div>'
      + '<div class="row"><span class="sg-edge-swatch replicates"></span>REPLICATES</div>'
      + '<div class="row"><span class="sg-edge-swatch contradicts"></span>CONTRADICTS</div>'
      + '<div class="row"><span class="sg-edge-swatch qualifies"></span>QUALIFIES</div>'
      + '<div class="t" style="margin-top:6px">NODE STATES</div>'
      + '<div class="row"><span class="sg-node-sq verified-pass"></span>■ VERIFIED</div>'
      + '<div class="row"><span class="sg-node-sq candidate"></span>□ CANDIDATE</div>'
      + '<div class="row"><span class="sg-node-sq contested"></span>▨ CONTESTED</div>'
      + '<div class="row"><span class="sg-node-sq insufficient"></span>▢ INSUFFICIENT</div>'
      + "</div>";
  }

  /* ---------- small formatters ---------- */
  function fmtCount(n) {
    return n == null ? absence("not reported") : String(n);
  }
  function shortHash(text, head, tail) {
    const s = String(text || "");
    if (s.length <= (head || 6) + (tail || 4)) return s;
    return s.slice(0, head || 6) + "…" + s.slice(-(tail || 4));
  }
  function kv(label, valueHtml) {
    return '<div style="display:flex;justify-content:space-between;gap:12px;padding:4px 0">'
      + '<span class="sg-mono-tag" style="color:var(--sg-ink-45)">' + esc(label) + "</span>"
      + '<span class="sg-mono-data" style="text-align:right">' + (valueHtml || absence("not reported")) + "</span></div>";
  }

  return {
    CTX: CTX,
    esc: esc,
    api: api,
    token: token,
    setToken: setToken,
    authState: authState,
    accountsEnabled: accountsEnabled,
    login: login,
    logout: logout,
    me: me,
    requestPasswordReset: requestPasswordReset,
    confirmPasswordReset: confirmPasswordReset,
    absence: absence,
    unmapped: unmapped,
    working: working,
    errorBanner: errorBanner,
    announce: announce,
    accession: accession,
    accessionCompact: accessionCompact,
    lozenge: lozenge,
    stateLabel: stateLabel,
    tag: tag,
    honestyLine: honestyLine,
    directionLabel: directionLabel,
    directionArrow: directionArrow,
    claimTupleText: claimTupleText,
    claimStats: claimStats,
    mintGlyph: mintGlyph,
    glyphHtml: glyphHtml,
    glyphSeed: glyphSeed,
    sha256Hex: sha256Hex,
    claimCard: claimCard,
    evidenceQuote: evidenceQuote,
    emptyState: emptyState,
    edgeLegend: edgeLegend,
    fmtCount: fmtCount,
    shortHash: shortHash,
    kv: kv,
  };
})();
