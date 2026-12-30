/* ==========================================================================
   AXIOM — SciGraph app screens S01–S12 (in-app product UI)
   Consumes /api/v1/* only; designed absences per epistemic transparency.
   Marketing surfaces S13+ are out of scope (see docs/adr/015).
   ========================================================================== */
(function () {
  "use strict";

  var SG = window.SG;
  var esc = SG.esc, api = SG.api;
  var main = function () { return document.getElementById("sg-main"); };

  /* ---------- accession indexes (deterministic per corpus) ---------- */
  function claimIndex(claims) {
    var sorted = (claims || []).slice().sort(function (a, b) {
      return String(a.claim_id).localeCompare(String(b.claim_id));
    });
    var map = {};
    sorted.forEach(function (c, i) { map[c.claim_id] = i + 1; });
    return map;
  }
  function paperIndex(papers) {
    var sorted = (papers || []).slice().sort(function (a, b) {
      return String(a.paper_id).localeCompare(String(b.paper_id));
    });
    var map = {};
    sorted.forEach(function (p, i) { map[p.paper_id] = i + 1; });
    return map;
  }
  function accText(prefix, serial) {
    return prefix + "-" + String(serial).padStart(4, "0");
  }
  function clmAcc(map, claim) {
    var s = map[claim.claim_id];
    return s ? accText("CLM", s) : String(claim.claim_id);
  }
  function pprAcc(map, paperId) {
    var s = map[paperId];
    return s ? accText("PPR", s) : String(paperId);
  }

  function loadJSON(path) {
    return api(path).then(function (d) { return d; });
  }

  function renderError(el, err) {
    el.innerHTML = SG.errorBanner(err);
  }

  /* ======================================================================
     S01 — RESEARCH STUDIO
     ====================================================================== */
  async function screenStudio(el) {
    el.innerHTML = SG.working("composing studio");
    try {
      var results = await Promise.all([
        api("/api/v1/claims"),
        api("/api/v1/papers"),
        api("/api/v1/contradictions"),
      ]);
      var claims = results[0].claims || [];
      var papers = results[1].papers || [];
      var contra = results[2];
      var contradictions = contra.contradictions || [];
      var experiments = contra.experiments || [];
      var cmap = claimIndex(claims);
      var pmap = paperIndex(papers);
      var contestedIds = {};
      contradictions.forEach(function (p) {
        contestedIds[p.claim_a.claim_id] = true;
        contestedIds[p.claim_b.claim_id] = true;
      });

      var rows = claims.map(function (c) {
        var sel = c.claim_id === claims[0].claim_id ? ' aria-selected="true"' : "";
        var dir = SG.directionArrow(c.claim_tuple && c.claim_tuple.direction);
        var p = c.statistics && c.statistics.p_value_raw ? c.statistics.p_value_raw : SG.absence("not reported");
        return "<tr class=\"clickable\" data-claim=\"" + esc(c.claim_id) + "\"" + sel + ">"
          + "<td>" + esc(clmAcc(cmap, c)) + "</td>"
          + "<td>" + esc(dir) + "</td>"
          + "<td>" + esc(p) + "</td>"
          + "<td>" + (contestedIds[c.claim_id] ? SG.lozenge("contested") + " <span class='sg-mono-tag'>CONTESTED</span>" : SG.lozenge("verified") + " <span class='sg-mono-tag'>VERIFIED</span>") + "</td>"
          + "<td>" + esc((c.claim_tuple && c.claim_tuple.outcome) || "") + "</td>"
          + "<td>" + esc((c.claim_tuple && c.claim_tuple.intervention) || "") + "</td>"
          + "</tr>";
      }).join("");

      var detail = claims.length
        ? SG.claimCard(claims[0], { contested: !!contestedIds[claims[0].claim_id] })
          + '<div style="padding:12px 16px">'
          + '<a class="sg-btn small" href="#/evidence">OPEN IN EVIDENCE INSPECTOR →</a> '
          + '<a class="sg-btn small" href="#/graph">LOCATE IN GRAPH →</a></div>'
        : SG.unmapped("no verified claims", "corpus is empty — ingest papers via CLI, watch, or POST /api/v1/verify?persist=true");

      var onboarding = papers.length === 0
        ? '<section class="sg-panel" aria-label="First run onboarding">'
          + '<div class="sg-panel-head"><span>FIRST RUN — EMPTY WORKSPACE</span>'
          + '<span class="sg-mono-tag">ONBOARDING</span></div>'
          + '<div class="sg-panel-body">'
          + '<ol class="sg-onboard-steps">'
          + '<li><span class="sg-mono-tag">1 · INGEST</span> Load papers into this '
          + 'workspace — <code class="mono">scigraph demo --workspace &lt;path&gt;</code> '
          + 'for the showcase corpus, <code class="mono">scigraph ingest &lt;dir&gt;</code> '
          + 'for your own, or watch a directory with <code class="mono">scigraph watch &lt;dir&gt;</code>.</li>'
          + '<li><span class="sg-mono-tag">2 · VERIFY</span> Claims are gate-checked '
          + 'verbatim against source text — review staged items in the '
          + '<a href="#/verify">VERIFY QUEUE</a>.</li>'
          + '<li><span class="sg-mono-tag">3 · EXPLORE</span> Browse the '
          + '<a href="#/graph">CLAIM GRAPH</a>, '
          + '<a href="#/contradictions">CONTRADICTIONS</a>, and '
          + '<a href="#/benchmarks">BENCHMARKS</a>.</li>'
          + '</ol>'
          + '<p class="sg-caption sg-muted">Every admitted claim keeps its verbatim '
          + 'span and DOI provenance — rejected claims are retained, never hidden.</p>'
          + '</div></section>'
        : "";

      el.innerHTML = onboarding
        + '<div class="sg-kpi-row">'
        + '<div class="sg-kpi"><div class="v">' + papers.length + '</div><div class="l">PAPERS INGESTED</div></div>'
        + '<div class="sg-kpi"><div class="v">' + claims.length + '</div><div class="l">VERIFIED CLAIMS</div></div>'
        + '<div class="sg-kpi"><div class="v">' + contradictions.length + '</div><div class="l">CONTRADICTIONS</div></div>'
        + '<div class="sg-kpi"><div class="v">' + experiments.length + '</div><div class="l">PROPOSED EXPERIMENTS</div></div>'
        + '<div class="sg-kpi"><div class="v">' + Object.keys(contestedIds).length + '</div><div class="l">CONTESTED CLAIMS</div></div>'
        + "</div>"
        + '<p class="sg-scope-note">STUDIO = COMPOSED VIEW. CLAIMS ARE VERIFIED VERBATIM AGAINST '
        + 'SOURCE TEXT — ADMITTED MEANS GATE-PASS, NOT TRUTH. '
        + '<a href="#/verify">VERIFY QUEUE →</a> · <a href="#/graph">CLAIM GRAPH →</a></p>'
        + '<div class="sg-grid cols-2">'
        + '<section class="sg-panel" aria-label="Claim index">'
        + '<div class="sg-panel-head"><span>CLAIM INDEX</span><span>' + claims.length + " ADMITTED</span></div>"
        + '<div class="sg-table-wrap" style="border:none"><table class="sg-table"><thead><tr>'
        + "<th>ACC</th><th>DIR</th><th>P</th><th>STATE</th><th>OUTCOME</th><th>INTERVENTION</th>"
        + "</tr></thead><tbody>" + (rows || "") + "</tbody></table></div>"
        + (claims.length ? "" : SG.emptyState("No claims yet."))
        + "</section>"
        + '<section aria-label="Claim inspector" id="sg-studio-detail">' + detail + "</section>"
        + "</div>" + SG.honestyLine();

      el.querySelectorAll("tr.clickable").forEach(function (tr) {
        tr.addEventListener("click", function () {
          var id = tr.getAttribute("data-claim");
          var claim = claims.filter(function (c) { return c.claim_id === id; })[0];
          if (!claim) return;
          var panel = document.getElementById("sg-studio-detail");
          panel.innerHTML = SG.claimCard(claim, { contested: !!contestedIds[id] })
            + '<div style="padding:12px 16px">'
            + '<a class="sg-btn small" href="#/evidence">OPEN IN EVIDENCE INSPECTOR →</a> '
            + '<a class="sg-btn small" href="#/graph">LOCATE IN GRAPH →</a></div>'
            + SG.honestyLine();
          el.querySelectorAll("tr.clickable").forEach(function (r) {
            r.setAttribute("aria-selected", String(r === tr));
          });
          SG.announce("Claim " + id + " loaded in inspector");
        });
      });
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S02 — PAPER LIBRARY
     ====================================================================== */
  async function screenLibrary(el) {
    el.innerHTML = SG.working("loading library");
    try {
      var data = await api("/api/v1/claims");
      var claims = data.claims || [];
      var papersResp = await api("/api/v1/papers");
      var papers = papersResp.papers || [];
      var pmap = paperIndex(papers);
      var claimsByPaper = {};
      claims.forEach(function (c) {
        claimsByPaper[c.paper_id] = (claimsByPaper[c.paper_id] || 0) + 1;
      });
      var rows = papers.map(function (p) {
        var prov = p.doi_provenance || "record_declared";
        var provTag = prov === "parsed" || prov === "connector_metadata"
          ? SG.tag(prov.replace(/_/g, "-"), { strong: true })
          : SG.tag(prov.replace(/_/g, "-"), { dashed: true });
        return "<tr>"
          + "<td>" + esc(pprAcc(pmap, p.paper_id)) + "</td>"
          + "<td>" + esc(p.title || "") + "</td>"
          + "<td class='mono'>" + esc(p.doi || SG.absence("SOURCE-MISSING")) + "</td>"
          + "<td>" + provTag + "</td>"
          + "<td class='num'>" + (p.publication_year || SG.absence("not reported")) + "</td>"
          + "<td>" + esc(p.venue || SG.absence("not reported")) + "</td>"
          + "<td class='num'>" + (p.sections ? p.sections.length : SG.absence("not reported")) + "</td>"
          + "<td class='num'>" + (claimsByPaper[p.paper_id] || 0) + "</td>"
          + "<td class='mono'>" + esc((p.pub_types || []).join(", ") || SG.absence("not reported")) + "</td>"
          + "</tr>";
      }).join("");
      el.innerHTML =
        '<div class="sg-crumbs">RESEARCH / <b>PAPER LIBRARY</b></div>'
        + '<h1 class="sg-h1">PAPER LIBRARY — ARCHIVE ACCESSIONS</h1>'
        + '<p class="sg-scope-note">INGEST HAPPENS OUTSIDE THIS VIEW: '
        + '<code class="mono">scigraph watch</code>, directory ingest, or '
        + '<code class="mono">POST /api/v1/verify?persist=true</code>. '
        + 'DOI PROVENANCE IS EVIDENCE-DERIVED — <code>record_declared</code> means the DOI '
        + 'exists only as a record field, not attested verbatim.</p>'
        + '<div class="sg-table-wrap"><table class="sg-table"><thead><tr>'
        + "<th>PPR</th><th>TITLE</th><th>DOI</th><th>PROVENANCE</th><th>YEAR</th>"
        + "<th>VENUE</th><th>SECTIONS</th><th>CLAIMS</th><th>PUB TYPES</th>"
        + "</tr></thead><tbody>" + (rows || "") + "</tbody></table></div>"
        + (papers.length ? "" : SG.unmapped("no papers ingested", "drop files into a watched directory or ingest via the CLI"))
        + SG.honestyLine();
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S03 — EVIDENCE INSPECTOR (claim ⇄ verbatim source)
     ====================================================================== */
  async function screenEvidence(el) {
    el.innerHTML = SG.working("loading evidence");
    try {
      var data = await api("/api/v1/claims");
      var claims = data.claims || [];
      var cmap = claimIndex(claims);
      if (!claims.length) {
        el.innerHTML = '<div class="sg-crumbs">EVIDENCE / <b>INSPECTOR</b></div>'
          + '<h1 class="sg-h1">EVIDENCE INSPECTOR</h1>'
          + SG.unmapped("no verified claims", "nothing to inspect yet");
        return;
      }
      var selected = claims[0];
      function sourcePane(claim) {
        var span = claim.evidence_span || {};
        var needle = span.verbatim_text || "";
        return '<section class="sg-panel" aria-label="Verbatim source">'
          + '<div class="sg-panel-head"><span>SOURCE — VERBATIM SPAN</span>'
          + '<span>' + SG.tag(claim.paper_id, {}) + "</span></div>"
          + '<div class="sg-panel-body">'
          + SG.evidenceQuote(claim)
          + '<span class="sg-span-address">[' + esc(String(span.section || "section"))
          + " " + (span.start_char != null ? span.start_char : "?") + ":"
          + (span.end_char != null ? span.end_char : "?") + "] · doi "
          + esc(claim.doi || SG.absence("SOURCE-MISSING")) + "</span>"
          + '<p class="sg-caption sg-muted" style="margin-top:10px">'
          + "Span addresses are character offsets into the extracted text — "
          + "not fabricated page numbers. Full source: "
          + '<a href="#" data-paper="' + esc(claim.paper_id) + '" class="sg-mono-tag">LOAD PAPER TEXT →</a></p>'
          + '<div id="sg-source-full"></div>'
          + "</div></section>";
      }
      function renderSelected(claim) {
        var wrap = document.getElementById("sg-evidence-detail");
        if (!wrap) return;
        wrap.innerHTML =
          '<div class="sg-grid cols-2">'
          + '<div>' + SG.claimCard(claim, { contested: false }) + "</div>"
          + '<div>' + sourcePane(claim) + "</div>"
          + "</div>" + SG.honestyLine();
        var link = wrap.querySelector("[data-paper]");
        if (link) {
          link.addEventListener("click", function (ev) {
            ev.preventDefault();
            loadPaperText(claim);
          });
        }
      }
      function loadPaperText(claim) {
        var host = document.getElementById("sg-source-full");
        if (!host) return;
        host.innerHTML = SG.working("loading paper text");
        api("/api/v1/papers?paper_id=" + encodeURIComponent(claim.paper_id) + "&include_full_text=true")
          .then(function (resp) {
            var paper = (resp.papers || [])[0];
            if (!paper || !paper.full_text) {
              host.innerHTML = SG.absence("SOURCE-MISSING — paper text not available");
              return;
            }
            var span = claim.evidence_span || {};
            var excerpt = paper.full_text;
            var idx = excerpt.indexOf(span.verbatim_text || "\u0000");
            var html;
            if (idx >= 0 && span.verbatim_text) {
              html = esc(excerpt.slice(Math.max(0, idx - 220), idx))
                + "<mark>" + esc(span.verbatim_text) + "</mark>"
                + esc(excerpt.slice(idx + span.verbatim_text.length, idx + span.verbatim_text.length + 220));
            } else {
              html = esc(excerpt.slice(0, 1200)) + (excerpt.length > 1200 ? " …" : "");
            }
            host.innerHTML = '<div class="sg-panel" style="margin-top:12px">'
              + '<div class="sg-panel-head"><span>EXTRACTED TEXT — CONTEXT AROUND SPAN</span></div>'
              + '<div class="sg-panel-body"><p class="sg-small" style="white-space:pre-wrap">'
              + html + "</p></div></div>";
          })
          .catch(function (err) { host.innerHTML = SG.errorBanner(err); });
      }

      el.innerHTML =
        '<div class="sg-crumbs">EVIDENCE / <b>INSPECTOR</b></div>'
        + '<h1 class="sg-h1">EVIDENCE INSPECTOR · CLAIM ⇄ VERBATIM SOURCE</h1>'
        + '<div class="sg-toolbar">'
        + '<label class="sg-label" for="sg-ev-search" style="margin:0">CLAIM</label>'
        + '<select class="sg-select" id="sg-ev-search" style="max-width:520px">'
        + claims.map(function (c) {
          return "<option value=\"" + esc(c.claim_id) + "\">"
            + esc(clmAcc(cmap, c)) + " · "
            + esc((c.claim_tuple && c.claim_tuple.outcome) || c.claim_id) + "</option>";
        }).join("")
        + "</select>"
        + '<span class="spacer"></span>' + SG.tag(claims.length + " VERIFIED CLAIMS", { strong: true })
        + "</div>"
        + '<div id="sg-evidence-detail"></div>';
      renderSelected(selected);
      document.getElementById("sg-ev-search").addEventListener("change", function (ev) {
        var claim = claims.filter(function (c) { return c.claim_id === ev.target.value; })[0];
        if (claim) { renderSelected(claim); SG.announce("Inspecting " + claim.claim_id); }
      });
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S04 — VERIFY QUEUE (gate results; candidates → admitted / rejected)
     ====================================================================== */
  async function screenVerify(el) {
    el.innerHTML =
      '<div class="sg-crumbs">EVIDENCE / <b>VERIFY QUEUE</b></div>'
      + '<h1 class="sg-h1">VERIFY QUEUE · GATE-PASS, NEVER BULK</h1>'
      + '<p class="sg-scope-note">VERIFICATION IS PER-CLAIM AND VERBATIM: DOI ∈ source, '
      + 'span text exact, p/n/effect values attested in the source text. '
      + 'REJECTED CANDIDATES ARE RETAINED WITH REASONS — NEVER SILENTLY DROPPED.</p>'
      + '<div class="sg-panel"><div class="sg-panel-body">'
      + '<div class="sg-field"><label class="sg-label" for="sg-vf-persist">PERSIST ADMITTED CLAIMS</label>'
      + '<label style="display:flex;gap:8px;align-items:center;font-family:var(--sg-font-mono);font-size:11px">'
      + '<input type="checkbox" id="sg-vf-persist"> write verified claims into the workspace graph '
      + '(requires workspace-bound server)</label></div>'
      + '<button class="sg-btn solid" id="sg-vf-run">RUN VERIFICATION →</button> '
      + '<span id="sg-vf-status" class="sg-mono-tag" style="margin-left:10px"></span>'
      + '<div id="sg-vf-out" style="margin-top:16px"></div>'
      + "</div></div>"
      + '<section class="sg-panel" style="margin-top:16px" aria-label="Staged review queue">'
      + '<div class="sg-panel-head"><span>STAGED FOR REVIEW — needs_review.jsonl</span>'
      + '<span id="sg-vf-staged-count"></span></div>'
      + '<div class="sg-panel-body" id="sg-vf-staged">'
      + SG.working("loading staged items") + "</div></section>"
      + SG.honestyLine();
    // Persistent review queue: proposals the deterministic layer could not
    // place (absent/ambiguous verbatim span) staged by workspace ingest.
    // Operators triage items via POST /api/v1/needs-review/resolve
    // (adjudicator role when auth is enabled); accepted items still require
    // an extraction fix + re-ingest before they enter the graph.
    var stagedHost = document.getElementById("sg-vf-staged");
    function renderStaged() {
      return api("/api/v1/needs-review").then(function (resp) {
        var items = resp.items || [];
        document.getElementById("sg-vf-staged-count").textContent = items.length + " STAGED";
        if (!items.length) {
          stagedHost.innerHTML = SG.emptyState(
            "No pending staged proposals — needs_review.jsonl is empty, absent, "
            + "or fully resolved for this workspace."
          );
          return;
        }
        stagedHost.innerHTML = "<ul class='sg-list'>" + items.map(function (it, i) {
          var paper = esc(it.paper_id || "");
          var claim = esc(it.claim_id || "");
          return "<li><div class='sg-mono-data' style='margin-bottom:4px'>"
            + SG.accessionCompact("REV", i + 1, "candidate", "staged")
            + " " + SG.tag(String(it.reason || "?").replace(/_/g, " "), { dashed: true })
            + " · " + paper + " · " + claim
            + "</div>"
            + '<div class="sg-verbatim" style="font-size:11px">' + esc(it.verbatim_text || "") + "</div>"
            + (it.detail ? '<div class="sg-caption sg-muted" style="margin-top:4px">' + esc(it.detail) + "</div>" : "")
            + '<div style="margin-top:8px;display:flex;gap:8px">'
            + '<button class="sg-btn" data-staged-resolve="accepted" data-paper="' + paper
            + '" data-claim="' + claim + '">ACCEPT</button> '
            + '<button class="sg-btn" data-staged-resolve="dismissed" data-paper="' + paper
            + '" data-claim="' + claim + '">DISMISS</button></div>'
            + "</li>";
        }).join("") + "</ul>"
          + '<p class="sg-caption sg-muted" style="margin-top:10px">ACCEPT records human '
          + "review — the claim still enters the graph only after an extraction fix and "
          + "re-ingest. DISMISS clears the item from the pending queue.</p>";
      }).catch(function (err) {
        stagedHost.innerHTML = SG.emptyState(
          "Staged queue unavailable — workspace not bound or endpoint error (HTTP "
          + (err && err.status ? err.status : "?") + ")."
        );
      });
    }
    stagedHost.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest
        ? ev.target.closest("button[data-staged-resolve]")
        : null;
      if (!btn || btn.disabled) return;
      btn.disabled = true;
      api("/api/v1/needs-review/resolve", {
        method: "POST",
        body: JSON.stringify({
          paper_id: btn.getAttribute("data-paper"),
          claim_id: btn.getAttribute("data-claim"),
          status: btn.getAttribute("data-staged-resolve"),
        }),
      }).then(function () { return renderStaged(); })
        .catch(function (err) {
          btn.disabled = false;
          var statusEl = document.getElementById("sg-vf-status");
          if (statusEl) {
            statusEl.textContent = "resolve failed: " + (err && err.message ? err.message : "error");
          }
        });
    });
    renderStaged();
    var btn = document.getElementById("sg-vf-run");
    var out = document.getElementById("sg-vf-out");
    var status = document.getElementById("sg-vf-status");
    btn.addEventListener("click", async function () {
      btn.disabled = true;
      status.textContent = "[WORKING] fetching papers";
      out.innerHTML = "";
      try {
        var persist = document.getElementById("sg-vf-persist").checked;
        var presp = await api("/api/v1/papers?include_full_text=true");
        var papers = presp.papers || [];
        if (!papers.length) {
          out.innerHTML = SG.unmapped("no papers to verify", "ingest a corpus first");
          status.textContent = "";
          btn.disabled = false;
          return;
        }
        status.textContent = "[WORKING] verifying " + papers.length + " papers";
        var resp = await api("/api/v1/verify" + (persist ? "?persist=true" : ""), {
          method: "POST",
          body: JSON.stringify({ papers: papers }),
        });
        var reports = resp.reports || [];
        status.textContent = "";
        var totalClaims = 0, admitted = 0, rejected = 0, review = 0;
        var blocks = reports.map(function (r) {
          totalClaims += (r.claim_results || []).length;
          admitted += (r.verified_claims || []).length;
          rejected += (r.rejected_claim_ids || []).length;
          review += (r.review_items || []).length;
          var prov = r.provenance_verified
            ? SG.tag("PROVENANCE VERIFIED", { signal: true })
            : SG.tag("PROVENANCE UNVERIFIED", { dashed: true });
          var checks = (r.claim_results || []).map(function (cr) {
            var ok = cr.verified;
            var fails = (cr.failures || []).map(function (f) {
              return '<li><span class="res fail">[FAIL]</span><span class="detail">'
                + esc(String(f).replace(/_/g, " ")) + "</span></li>";
            }).join("");
            return '<li><span class="res ' + (ok ? "pass" : "fail") + '">'
              + (ok ? "[PASS]" : "[FAIL]") + "</span><span class=\"detail\">"
              + esc(cr.claim_id) + (ok ? " — all gates passed" : "") + "</span></li>"
              + (fails ? '<ul class="sg-gate" style="margin-left:62px">' + fails + "</ul>" : "");
          }).join("");
          var reviewHtml = (r.review_items || []).length
            ? '<div class="sg-banner proposed" style="margin-top:10px"><span class="sg-mono-tag">REVIEW</span> '
              + (r.review_items || []).length + " proposal(s) staged for human review — "
              + "not admitted to the graph.</div>"
            : "";
          return '<article class="sg-panel" style="margin-bottom:14px"><div class="sg-panel-head">'
            + '<span>' + SG.tag("PPR") + " " + esc(r.paper_id) + " · " + esc(r.doi || "") + "</span>"
            + prov + "</div><div class=\"sg-panel-body\">"
            + '<ul class="sg-gate">' + checks + "</ul>"
            + '<div class="sg-stat-row" style="padding:10px 0 0">'
            + "<span>elapsed " + esc(String(Math.round((r.elapsed_ms || 0) * 10) / 10)) + " ms</span>"
            + "<span>admitted " + (r.verified_claims || []).length + "</span>"
            + "<span>rejected " + (r.rejected_claim_ids || []).length + "</span>"
            + "</div>" + reviewHtml + "</div></article>";
        }).join("");
        out.innerHTML =
          '<div class="sg-kpi-row">'
          + '<div class="sg-kpi"><div class="v pass">' + admitted + '</div><div class="l">ADMITTED CLAIMS</div></div>'
          + '<div class="sg-kpi"><div class="v">' + rejected + '</div><div class="l">REJECTED — RETAINED W/ REASON</div></div>'
          + '<div class="sg-kpi"><div class="v">' + review + '</div><div class="l">STAGED FOR REVIEW</div></div>'
          + '<div class="sg-kpi"><div class="v">' + totalClaims + '</div><div class="l">CANDIDATES GATED</div></div>'
          + "</div>" + blocks;
        SG.announce("Verification complete: " + admitted + " admitted, " + rejected + " rejected");
      } catch (err) {
        out.innerHTML = SG.errorBanner(err);
        status.textContent = "";
      }
      btn.disabled = false;
    });
  }

  /* ======================================================================
     S05 — CLAIM GRAPH (achromatic edges, glyph corners, printed legend)
     ====================================================================== */
  async function screenGraph(el) {
    el.innerHTML = SG.working("laying out claim graph");
    try {
      var results = await Promise.all([
        api("/api/v1/claims"),
        api("/api/v1/edges"),
        api("/api/v1/contradictions"),
      ]);
      var claims = results[0].claims || [];
      var edges = results[1].edges || [];
      var contradictions = (results[2].contradictions || []);
      if (!claims.length) {
        el.innerHTML = '<div class="sg-crumbs">REASONING / <b>CLAIM GRAPH</b></div>'
          + '<h1 class="sg-h1">CLAIM GRAPH</h1>'
          + SG.unmapped("no verified claims in graph", "UNMAPPED — ingest and verify a corpus first")
          + SG.edgeLegend();
        return;
      }
      var contested = {};
      contradictions.forEach(function (p) {
        contested[p.claim_a.claim_id] = true;
        contested[p.claim_b.claim_id] = true;
      });
      var cmap = claimIndex(claims);
      var byId = {};
      claims.forEach(function (c) { byId[c.claim_id] = c; });

      // Deterministic layout: one column band per outcome, claims stacked by id.
      var groups = {};
      claims.forEach(function (c) {
        var key = String((c.claim_tuple && c.claim_tuple.outcome) || "UNSPECIFIED");
        (groups[key] = groups[key] || []).push(c);
      });
      var groupKeys = Object.keys(groups).sort();
      var COL_W = 300, ROW_H = 96, TOP = 90, LEFT = 40;
      var pos = {};
      var maxRows = 0;
      groupKeys.forEach(function (k, gi) {
        var list = groups[k].slice().sort(function (a, b) {
          return String(a.claim_id).localeCompare(String(b.claim_id));
        });
        maxRows = Math.max(maxRows, list.length);
        list.forEach(function (c, ri) {
          pos[c.claim_id] = {
            x: LEFT + gi * COL_W + COL_W / 2,
            y: TOP + ri * ROW_H + 20,
          };
        });
      });
      var W = LEFT * 2 + groupKeys.length * COL_W;
      var H = TOP + maxRows * ROW_H + 140;

      // Edges as SVG per relation grammar (achromatic — never color-coded).
      function edgeSvg(e) {
        var a = pos[e.source_claim_id], b = pos[e.target_claim_id];
        if (!a || !b) return "";
        var rel = e.relation || "unclassified";
        var x1 = a.x, y1 = a.y, x2 = b.x, y2 = b.y;
        var dx = x2 - x1, dy = y2 - y1;
        var len = Math.sqrt(dx * dx + dy * dy) || 1;
        var nx = -dy / len * 4, ny = dx / len * 4;
        var mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
        switch (rel) {
          case "supports":
            return '<line x1="' + x1 + '" y1="' + y1 + '" x2="' + x2 + '" y2="' + y2 + '" stroke="#0E0E0D" stroke-width="1.5"/>';
          case "replicates":
            return '<line x1="' + (x1 + nx) + '" y1="' + (y1 + ny) + '" x2="' + (x2 + nx) + '" y2="' + (y2 + ny) + '" stroke="#0E0E0D" stroke-width="1.5"/>'
              + '<line x1="' + (x1 - nx) + '" y1="' + (y1 - ny) + '" x2="' + (x2 - nx) + '" y2="' + (y2 - ny) + '" stroke="#0E0E0D" stroke-width="1.5"/>';
          case "contradicts": {
            var c = 7;
            return '<line x1="' + x1 + '" y1="' + y1 + '" x2="' + x2 + '" y2="' + y2 + '" stroke="#0E0E0D" stroke-width="1.5"/>'
              + '<line x1="' + (mx - c) + '" y1="' + (my - c) + '" x2="' + (mx + c) + '" y2="' + (my + c) + '" stroke="#0E0E0D" stroke-width="2.2"/>'
              + '<line x1="' + (mx - c) + '" y1="' + (my + c) + '" x2="' + (mx + c) + '" y2="' + (my - c) + '" stroke="#0E0E0D" stroke-width="2.2"/>';
          }
          case "qualifies":
            return '<line x1="' + x1 + '" y1="' + y1 + '" x2="' + x2 + '" y2="' + y2 + '" stroke="#0E0E0D" stroke-width="1.5" stroke-dasharray="6 5"/>';
          default:
            return '<line x1="' + x1 + '" y1="' + y1 + '" x2="' + x2 + '" y2="' + y2 + '" stroke="#0E0E0D" stroke-width="1" stroke-dasharray="2 4"/>';
        }
      }
      // Wrap each edge in an addressable group so node selection can reveal
      // the edge neighborhood (traverse motion, SCIGRAPH_MOTION_SYSTEM).
      var edgeSvgs = edges.map(function (e) {
        return '<g class="sg-edge-g" data-src="' + esc(e.source_claim_id) + '"'
          + ' data-tgt="' + esc(e.target_claim_id) + '">'
          + edgeSvg(e) + "</g>";
      }).join("");

      var nodes = claims.map(function (c) {
        var p = pos[c.claim_id];
        var isContested = !!contested[c.claim_id];
        var dir = SG.directionArrow(c.claim_tuple && c.claim_tuple.direction);
        return '<button type="button" class="sg-graph-node' + (isContested ? " contested" : "") + '"'
          + ' data-claim="' + esc(c.claim_id) + '"'
          + ' style="left:' + p.x + "px;top:" + p.y + "px" + '"'
          + ' aria-label="' + esc(clmAcc(cmap, c)) + " " + esc(dir) + " "
          + esc((c.claim_tuple && c.claim_tuple.outcome) || "") + '">'
          + SG.lozenge(isContested ? "contested" : "verified")
          + "<span>" + esc(clmAcc(cmap, c)) + "</span>"
          + '<span class="dir">' + esc(dir) + "</span></button>";
      }).join("");

      var bands = groupKeys.map(function (k, gi) {
        return '<div class="sg-graph-band" style="left:' + (LEFT + gi * COL_W) + "px;top:24px;width:"
          + (COL_W - 16) + 'px">OUTCOME: ' + esc(k.toUpperCase()) + " · " + groups[k].length + " CLAIMS</div>";
      }).join("");

      var edgeRows = edges.map(function (e) {
        var a = cmap[e.source_claim_id], b = cmap[e.target_claim_id];
        return "<tr><td>" + esc(e.edge_id || "") + "</td><td>" + SG.tag(e.relation || "unclassified", {}) + "</td>"
          + "<td class='mono'>" + esc(a ? "CLM-" + String(a).padStart(4, "0") : e.source_claim_id) + " → "
          + esc(b ? "CLM-" + String(b).padStart(4, "0") : e.target_claim_id) + "</td>"
          + "<td>" + esc(e.shared_intervention || "") + " / " + esc(e.shared_outcome || "") + "</td>"
          + "<td>" + esc(e.rationale || "") + "</td></tr>";
      }).join("");

      el.innerHTML =
        '<div class="sg-crumbs">REASONING / <b>CLAIM GRAPH</b></div>'
        + '<h1 class="sg-h1">CLAIM GRAPH</h1>'
        + '<div class="sg-toolbar">'
        + SG.tag(claims.length + " NODES", { strong: true })
        + SG.tag(edges.length + " EDGES", {})
        + SG.tag(contradictions.length + " UNSAT", {})
        + '<span class="spacer"></span>'
        + '<a class="sg-btn small" href="#/contradictions">CONTRADICTIONS →</a>'
        + '<a class="sg-btn small" href="#/evidence">EVIDENCE →</a>'
        + "</div>"
        + '<div class="sg-graph-wrap"><div class="sg-graph-field" id="sg-field" '
        + 'style="width:' + W + "px;height:" + H + "px;min-height:420px\">"
        + '<div class="sg-graph-hud">ACHROMATIC EDGES · GLYPH = sha256<br>'
        + "CLICK NODE → INSPECTOR · EDGES NEVER COLOR-CODED</div>"
        + bands
        + '<svg class="edges" viewBox="0 0 ' + W + " " + H + '" aria-hidden="true"><g fill="none">'
        + edgeSvgs + "</g></svg>"
        + nodes
        + '<div id="sg-graph-insp" class="sg-graph-inspector" hidden></div>'
        + '<div style="position:absolute;left:16px;bottom:16px;z-index:4">' + SG.edgeLegend() + "</div>"
        + "</div></div>"
        + '<section class="sg-panel" style="margin-top:16px"><div class="sg-panel-head">'
        + "<span>EDGE TABLE — ACCESSIBLE ALTERNATIVE (SAME DATA, SAME ORDER)</span></div>"
        + '<div class="sg-table-wrap" style="border:none"><table class="sg-table"><thead><tr>'
        + "<th>EDGE</th><th>RELATION</th><th>CLAIMS</th><th>I / O</th><th>RATIONALE</th>"
        + "</tr></thead><tbody>" + (edgeRows || "") + "</tbody></table></div>"
        + (edges.length ? "" : SG.emptyState("No evidence edges in graph."))
        + "</section>" + SG.honestyLine();

      var field = document.getElementById("sg-field");
      function clearTraverse() {
        if (field) field.classList.remove("traversing");
        el.querySelectorAll(".sg-edge-g.traverse").forEach(function (g) {
          g.classList.remove("traverse");
        });
      }
      var insp = document.getElementById("sg-graph-insp");
      el.querySelectorAll(".sg-graph-node").forEach(function (node) {
        node.addEventListener("click", function () {
          var claim = byId[node.getAttribute("data-claim")];
          if (!claim) return;
          el.querySelectorAll(".sg-graph-node").forEach(function (n) {
            n.setAttribute("aria-selected", String(n === node));
          });
          // Traverse: reveal this node's edge neighborhood over 240ms
          // (CSS-only; prefers-reduced-motion collapses it to instant).
          clearTraverse();
          if (field) field.classList.add("traversing");
          var cid = claim.claim_id;
          el.querySelectorAll(".sg-edge-g").forEach(function (g) {
            if (g.getAttribute("data-src") === cid || g.getAttribute("data-tgt") === cid) {
              g.classList.add("traverse");
            }
          });
          insp.hidden = false;
          // Slide-in commit; exit stays instant (hidden) per motion spec.
          requestAnimationFrame(function () { insp.classList.add("sg-in"); });
          insp.innerHTML = '<div class="sg-panel-head"><span>INSPECTOR</span>'
            + '<button type="button" class="sg-btn small" id="sg-insp-close">CLOSE</button></div>'
            + '<div style="padding:12px">' + SG.claimCard(claim, { contested: !!contested[claim.claim_id] })
            + '<div style="padding:8px 4px 0"><a class="sg-btn small" href="#/evidence">EVIDENCE →</a> '
            + '<a class="sg-btn small" href="#/contradictions">CONTRADICTIONS →</a></div></div>';
          document.getElementById("sg-insp-close").addEventListener("click", function () {
            insp.classList.remove("sg-in");
            insp.hidden = true;
            clearTraverse();
          });
          SG.announce("Inspecting " + claim.claim_id);
        });
      });
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S06 — CONTRADICTION SPECIMEN
     ====================================================================== */
  async function screenContradictions(el) {
    el.innerHTML = SG.working("resolving contradictions");
    try {
      var data = await api("/api/v1/contradictions");
      var pairs = data.contradictions || [];
      var cmap = claimIndex((await api("/api/v1/claims")).claims || []);
      if (!pairs.length) {
        el.innerHTML = '<div class="sg-crumbs">REASONING / <b>CONTRADICTIONS</b></div>'
          + '<h1 class="sg-h1">CONTRADICTION SPECIMENS</h1>'
          + SG.unmapped("no contradictions detected", "corpus consistent — or too small to conflict (n<3 topics degenerate to lists)");
        return;
      }
      function matrixRows(a, b) {
        function cell(x, y, differs) {
          return "<td" + (differs ? ' class="differs" aria-label="differs"' : "") + ">"
            + esc(x == null || x === "" ? "—" : x) + "</td><td"
            + (differs ? ' class="differs" aria-label="differs"' : "") + ">"
            + esc(y == null || y === "" ? "—" : y) + "</td>";
        }
        var ta = a.claim_tuple || {}, tb = b.claim_tuple || {};
        var sa = a.statistics || {}, sb = b.statistics || {};
        function row(label, va, vb) {
          var d = String(va) !== String(vb);
          return "<tr><th scope='row'>" + esc(label) + "</th>" + cell(va, vb, d) + "</tr>";
        }
        return "<table class='sg-matrix'><thead><tr><th></th><th>CLAIM A</th><th>CLAIM B</th></tr></thead><tbody>"
          + row("intervention", ta.intervention, tb.intervention)
          + row("condition", ta.condition, tb.condition)
          + row("outcome", ta.outcome, tb.outcome)
          + row("direction", ta.direction, tb.direction)
          + row("comparator", ta.comparator, tb.comparator)
          + row("p " + (sa.p_operator || "?"), sa.p_value_raw, sb.p_value_raw)
          + row("n", sa.sample_size_raw, sb.sample_size_raw)
          + row("effect", sa.effect_size_raw, sb.effect_size_raw)
          + "</tbody></table>";
      }
      function specimen(pair, idx) {
        var adj = pair.adjudication_status || "none";
        var adjTag = adj === "none" ? SG.tag("UNADJUDICATED", { dashed: true })
          : adj === "dismissed" ? SG.tag("ADJUDICATED: DISMISSED", { fail: true })
          : adj === "upheld" ? SG.tag("ADJUDICATED: UPHELD", { strong: true })
          : SG.tag("ADJUDICATED: SPLIT", { dashed: true });
        var unsat = (pair.unsat_constraints || []).map(function (u) {
          return "<code>" + esc(u) + "</code>";
        }).join("");
        return '<section class="sg-panel" style="margin-bottom:20px" aria-label="Contradiction specimen">'
          + '<div class="sg-panel-head"><span>'
          + SG.accession("CONTRA", idx + 1, pair.kind) + " · " + esc(pair.kind || "")
          + "</span>" + adjTag + "</div>"
          + '<div class="sg-panel-body">'
          + '<p class="sg-small" style="margin-bottom:10px"><strong>DISCRIMINATING FACTOR:</strong> '
          + esc(pair.discriminating_factor || SG.absence("not reported")) + "</p>"
          + '<div class="sg-specimen">'
          + '<div class="light-side" style="padding:14px">' + claimMini(pair.claim_a, cmap, "A") + "</div>"
          + '<div class="seam dark-side" style="padding:14px">' + claimMini(pair.claim_b, cmap, "B") + "</div>"
          + "</div>"
          + '<div style="margin-top:14px"><span class="sg-label">CONDITION MATRIX — DIFFERING CELLS FRAMED</span>'
          + matrixRows(pair.claim_a, pair.claim_b) + "</div>"
          + '<div style="margin-top:12px"><span class="sg-label">UNSAT CORE — SOLVER OUTPUT, VERBATIM</span>'
          + '<div class="sg-unsat-core" role="group" aria-label="UNSAT constraints">' + unsat + "</div></div>"
          + (pair.signature ? '<div style="margin-top:10px"><span class="sg-label">SIGNATURE</span>'
            + '<code class="sg-mono-data" style="overflow-wrap:anywhere">' + esc(pair.signature) + "</code></div>" : "")
          + adjudicateForm(pair)
          + "</div></section>";
      }
      function claimMini(claim, cmap, side) {
        var t = claim.claim_tuple || {};
        var s = claim.statistics || {};
        return '<div class="sg-mono-data" style="font-size:11px">'
          + '<div style="margin-bottom:8px">' + SG.lozenge("verified")
          + " <span class='sg-mono-tag'>" + side + " · "
          + esc(clmAcc(cmap, claim)) + "</span></div>"
          + "<div>" + esc(t.intervention || "") + " × " + esc(t.condition || "") + " → "
          + esc(t.outcome || "") + "</div>"
          + "<div>dir: " + esc(t.direction || "—") + " · p " + esc(s.p_operator || "?") + " "
          + esc(s.p_value_raw || "—") + " · n " + esc(s.sample_size_raw || "—") + "</div>"
          + '<blockquote class="sg-evidence-quote" style="font-size:12px;margin-top:8px">'
          + esc((claim.evidence_span && claim.evidence_span.verbatim_text) || "") + "</blockquote>"
          + "</div>";
      }
      function adjudicateForm(pair) {
        if (!pair.signature) return "";
        return '<div style="margin-top:14px;border-top:1px solid var(--sg-ink-10);padding-top:12px">'
          + '<span class="sg-label">ADJUDICATION — REQUIRES ADJUDICATOR ROLE</span>'
          + '<div class="sg-toolbar">'
          + '<input class="sg-input" data-adj-note placeholder="note (optional)" style="max-width:280px">'
          + '<button class="sg-btn small" data-adj="uphold" data-sig="' + esc(pair.signature) + '">UPHOLD</button>'
          + '<button class="sg-btn small danger" data-adj="dismiss" data-sig="' + esc(pair.signature) + '">DISMISS</button>'
          + "</div><div class='sg-caption sg-muted' data-adj-status></div></div>";
      }
      el.innerHTML =
        '<div class="sg-crumbs">REASONING / <b>CONTRADICTIONS</b></div>'
        + '<h1 class="sg-h1">CONTRADICTION SPECIMENS · ' + pairs.length + "</h1>"
        + '<p class="sg-scope-note">UNSAT = UNSATISFIABLE CONSTRAINT SET. THE PHOSPHOR SEAM MARKS THE '
        + 'RIFT BETWEEN TWO VERIFIED CLAIMS — IT IS THE ONLY SIGNAL-COLORED ELEMENT ON THIS SURFACE '
        + 'AND IT MARKS THE CONTRADICTION ITSELF.</p>'
        + pairs.map(specimen).join("")
        + SG.honestyLine();

      el.querySelectorAll("[data-adj]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var sig = btn.getAttribute("data-sig");
          var verdict = btn.getAttribute("data-adj");
          var form = btn.closest(".sg-panel-body");
          var noteInput = form ? form.querySelector("[data-adj-note]") : null;
          var statusEl = btn.parentElement && btn.parentElement.parentElement
            .querySelector("[data-adj-status]");
          api("/api/v1/adjudications", {
            method: "POST",
            body: JSON.stringify({ signature: sig, verdict: verdict, note: noteInput ? noteInput.value : "" }),
          }).then(function () {
            SG.announce("Adjudication recorded: " + verdict);
            location.reload();
          }).catch(function (err) {
            if (statusEl) statusEl.innerHTML = SG.errorBanner(err);
          });
        });
      });
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S07 — REASONING INSPECTOR (solver constraints, UNSAT, consensus, scores)
     ====================================================================== */
  async function screenReasoning(el) {
    el.innerHTML = SG.working("reading solver state");
    try {
      var results = await Promise.all([
        api("/api/v1/contradictions"),
        api("/api/v1/consensus"),
      ]);
      var pairs = results[0].contradictions || [];
      var consensus = (results[1].consensus || []);
      var scores = results[1].claim_scores || {};
      var unsatRows = pairs.map(function (p, i) {
        return "<tr><td>" + SG.accessionCompact("CONTRA", i + 1, "contested") + "</td>"
          + "<td class='mono'>" + esc(p.kind || "") + "</td>"
          + "<td>" + (p.unsat_constraints || []).map(function (u) {
            return "<code>" + esc(u) + "</code> ";
          }).join("") + "</td></tr>";
      }).join("");
      var consRows = consensus.map(function (t) {
        var dir = t.consensus_direction || "none";
        var dirBadge = dir === "none"
          ? SG.tag("NO CONSENSUS", { dashed: true })
          : SG.tag(dir.replace(/_/g, " "), { strong: true });
        return "<tr>" + "<td>" + dirBadge + "</td>"
          + "<td class='num'>" + esc(t.consensus_score != null ? t.consensus_score.toFixed(3) : SG.absence("not reported")) + "</td>"
          + "<td>" + (t.contested ? SG.tag("CONTESTED", { dashed: true }) : SG.tag("UNCONTESTED", {})) + "</td>"
          + "<td>+" + (t.supporting_claims || 0) + " / −" + (t.contradicting_claims || 0) + " / ·" + (t.neutral_claims || 0) + "</td>"
          + "<td>" + esc(t.intervention || "") + "</td><td>" + esc(t.outcome || "") + "</td></tr>";
      }).join("");
      var scoreRows = Object.keys(scores).sort().map(function (id) {
        var s = scores[id] || {};
        return "<tr><td class='mono'>" + esc(id) + "</td>"
          + "<td>" + SG.tag(s.tier || "PRELIMINARY", {}) + "</td>"
          + "<td class='num'>" + esc(s.evidence_strength != null ? s.evidence_strength.toFixed(3) : SG.absence("not reported")) + "</td>"
          + "<td class='num'>" + esc(s.replication_count != null ? s.replication_count : SG.absence("not reported")) + "</td>"
          + "<td class='num'>" + esc(s.contradiction_count != null ? s.contradiction_count : SG.absence("not reported")) + "</td>"
          + "<td>" + esc(s.study_design || SG.absence("not reported")) + "</td>"
          + "<td class='num'>" + esc(s.quality_multiplier != null ? s.quality_multiplier.toFixed(2) : SG.absence("not reported")) + "</td>"
          + "<td class='num'>" + esc(s.citation_bonus != null ? "+" + s.citation_bonus.toFixed(3) : SG.absence("not reported")) + "</td></tr>";
      }).join("");
      el.innerHTML =
        '<div class="sg-crumbs">REASONING / <b>INSPECTOR</b></div>'
        + '<h1 class="sg-h1">REASONING INSPECTOR · THE SOLVER, LEGIBLE</h1>'
        + '<p class="sg-scope-note">SOLVER OUTPUT RENDERS VERBATIM IN MONO — NO EDITORIAL LAYER '
        + 'BETWEEN ENGINE AND USER. SCORES CARRY THEIR QUALIFIERS: evidence_strength blends '
        + 'statistics, replication, contradiction exposure, study-design tier, recency, and citation bonus.</p>'
        + '<section class="sg-panel" style="margin-bottom:16px"><div class="sg-panel-head">'
        + "<span>UNSAT CORES — " + pairs.length + "</span></div>"
        + '<div class="sg-table-wrap" style="border:none"><table class="sg-table"><thead><tr>'
        + "<th>PAIR</th><th>KIND</th><th>CONSTRAINTS (VERBATIM)</th></tr></thead><tbody>"
        + (unsatRows || "") + "</tbody></table></div>"
        + (pairs.length ? "" : SG.emptyState("No UNSAT cores — corpus consistent or too small."))
        + "</section>"
        + '<section class="sg-panel" style="margin-bottom:16px"><div class="sg-panel-head">'
        + "<span>TOPIC CONSENSUS — PER (INTERVENTION, OUTCOME)</span></div>"
        + '<div class="sg-table-wrap" style="border:none"><table class="sg-table"><thead><tr>'
        + "<th>DIRECTION</th><th>SCORE</th><th>STATUS</th><th>CLAIMS +/−/·</th><th>INTERVENTION</th><th>OUTCOME</th></tr></thead><tbody>"
        + (consRows || "") + "</tbody></table></div>"
        + (consensus.length ? "" : SG.emptyState("No consensus rows."))
        + "</section>"
        + '<section class="sg-panel"><div class="sg-panel-head">'
        + "<span>CLAIM EVIDENCE SCORES — " + Object.keys(scores).length + "</span></div>"
        + '<div class="sg-table-wrap" style="border:none"><table class="sg-table"><thead><tr>'
        + "<th>CLAIM</th><th>TIER</th><th>STRENGTH</th><th>REPLICATIONS</th><th>CONTRADICTIONS</th>"
        + "<th>DESIGN</th><th>Q-MULT</th><th>CITE BONUS</th></tr></thead><tbody>"
        + (scoreRows || "") + "</tbody></table></div>"
        + (scoreRows ? "" : SG.emptyState("No claim scores."))
        + "</section>" + SG.honestyLine();
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S08 — EXPERIMENT DETAIL (DISCOVERY)
     ====================================================================== */
  async function screenExperiments(el) {
    el.innerHTML = SG.working("loading proposals");
    try {
      var results = await Promise.all([
        api("/api/v1/contradictions"),
        api("/api/v1/prioritize"),
      ]);
      var experiments = results[0].experiments || [];
      var prioritized = (results[1].prioritized || []);
      var prioByExp = {};
      prioritized.forEach(function (p) { prioByExp[p.experiment_id] = p; });
      if (!experiments.length) {
        el.innerHTML = '<div class="sg-crumbs">DISCOVERY / <b>EXPERIMENTS</b></div>'
          + '<h1 class="sg-h1">EXPERIMENT PROPOSALS</h1>'
          + SG.unmapped("no proposed experiments", "proposals derive from contradictions — none detected");
        return;
      }
      var cards = experiments.map(function (exp, i) {
        var prio = prioByExp[exp.experiment_id];
        return '<article class="sg-panel" style="margin-bottom:20px">'
          + '<div class="sg-banner proposed"><span class="sg-mono-tag">PROPOSED</span> '
          + "EXPERT REVIEW REQUIRED — cannot be exported as a result</div>"
          + '<div class="sg-panel-head"><span>' + SG.accession("EXP", i + 1, "proposed")
          + " · " + esc(exp.experiment_id) + "</span>"
          + (prio ? SG.tag("PRIORITY " + prio.rank, { strong: true })
            + SG.tag(prio.cost_tier + " COST", {}) : "") + "</div>"
          + '<div class="sg-panel-body">'
          + "<h2 class='sg-h2'>" + esc(exp.hypothesis || "") + "</h2>"
          + SG.kv("intervention", esc(exp.intervention || "—"))
          + SG.kv("stratified conditions", esc((exp.stratified_conditions || []).join(" · ") || "—"))
          + SG.kv("primary outcome", esc(exp.primary_outcome || "—"))
          + SG.kv("recommended n", esc(exp.recommended_sample_size != null ? exp.recommended_sample_size : "—")
            + " <span class='sg-caption sg-muted'>(recommended — not a power calculation)</span>")
          + SG.kv("alpha threshold", esc(exp.alpha_threshold != null ? exp.alpha_threshold : "—"))
          + SG.kv("falsification criterion", esc(exp.falsification_criterion || "—"))
          + SG.kv("origin contradiction", '<a href="#/contradictions" class="mono">'
            + esc(exp.contradiction_id || "—") + "</a>")
          + SG.kv("replication", esc((function () {
            var rep = exp.replication;
            if (!rep) { return "UNTESTED — no recorded runs"; }
            var counts = rep.supported + " supported · " + rep.refuted + " refuted · "
              + rep.inconclusive + " inconclusive";
            return rep.status.toUpperCase() + " — " + rep.runs + " recorded run"
              + (rep.runs === 1 ? "" : "s") + " (" + counts + ")";
          })()))
          + (prio ? SG.kv("priority score", esc(prio.priority_score != null ? prio.priority_score.toFixed(3) : "—")
            + " <span class='sg-caption sg-muted'>(deterministic ROI)</span>")
            + SG.kv("rank reason", esc(prio.reason || "—")) : "")
          + "</div></article>";
      }).join("");
      el.innerHTML =
        '<div class="sg-crumbs">DISCOVERY / <b>EXPERIMENTS</b></div>'
        + '<h1 class="sg-h1">EXPERIMENT PROPOSALS · ' + experiments.length + "</h1>"
        + '<p class="sg-scope-note">EVERY PROPOSAL IS DASHED-LOZENGE TREATMENT: '
        + 'PROPOSED BY THE SOLVER, AWAITING HUMAN REVIEW. SAMPLE SIZES ARE RECOMMENDATIONS, '
        + 'NOT POWER CALCULATIONS.</p>'
        + cards + SG.honestyLine();
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S09 — BENCHMARK DASHBOARD
     ====================================================================== */
  async function screenBenchmarks(el) {
    el.innerHTML = SG.working("loading benchmark");
    try {
      var results = await Promise.allSettled([
        api("/api/v1/benchmark"),
        api("/api/v1/benchmark/audit"),
        api("/health"),
      ]);
      var bm = results[0].status === "fulfilled" ? results[0].value : null;
      var audit = results[1].status === "fulfilled" ? results[1].value : null;
      var health = results[2].status === "fulfilled" ? results[2].value : null;
      if (results[0].status === "rejected") { renderError(el, results[0].reason); return; }
      var m = bm || {};
      function metric(v, label, qualifier) {
        return '<div class="sg-kpi"><div class="v">' + esc(v != null ? v : SG.absence("not reported")) + "</div>"
          + '<div class="l">' + esc(label) + "<br>" + esc(qualifier || "") + "</div></div>";
      }
      // Audit bundle: per-paper outcomes + retained decoy failure cases.
      // Both benchmark endpoints share one cached deterministic run server-side.
      var papers = (audit && audit.papers) || [];
      var decoys = (audit && audit.decoys) || [];
      function ratio(num, den) {
        return den > 0 ? (num / den).toFixed(4) : SG.absence("no denominator");
      }
      // Per-extraction-path breakdown (pdf_bytes corpus round-trip vs direct
      // layout-block ingest) — the honest "per-layout" cut the audit exposes.
      var byPath = {};
      papers.forEach(function (p) {
        var k = p.extraction_path || "unknown";
        var g = byPath[k] || (byPath[k] = { tp: 0, fp: 0, fn: 0, n: 0, rejected: 0, review: 0 });
        g.tp += p.true_positives || 0; g.fp += p.false_positives || 0; g.fn += p.false_negatives || 0;
        g.n += 1; g.rejected += p.rejected_claims || 0; g.review += p.review_items || 0;
      });
      var pathKeys = Object.keys(byPath).sort();
      var pathRows = pathKeys.map(function (k) {
        var g = byPath[k];
        return "<tr><td>" + esc(k) + "</td><td>" + g.n + "</td>"
          + "<td>" + g.tp + "</td><td>" + g.fp + "</td><td>" + g.fn + "</td>"
          + "<td>" + ratio(g.tp, g.tp + g.fp) + "</td>"
          + "<td>" + ratio(g.tp, g.tp + g.fn) + "</td>"
          + "<td>" + g.rejected + " / " + g.review + "</td></tr>";
      }).join("");
      var paperRows = papers.map(function (p) {
        var bad = (p.false_positives > 0) || (p.false_negatives > 0) || !p.admitted;
        return "<tr" + (bad ? ' class="clickable" style="box-shadow:inset 2px 0 0 var(--sg-ink)"' : "") + ">"
          + "<td class='sg-mono-data'>" + esc(p.paper_id) + "</td>"
          + "<td>" + esc(p.extraction_path || SG.absence("not reported")) + "</td>"
          + "<td>" + (p.true_positives || 0) + "</td><td>" + (p.false_positives || 0) + "</td><td>" + (p.false_negatives || 0) + "</td>"
          + "<td>" + (p.verified_claims || 0) + " / " + (p.rejected_claims || 0) + " / " + (p.review_items || 0) + "</td>"
          + "<td>" + (p.admitted ? SG.tag("admitted", { signal: true }) : SG.tag("not admitted", { dashed: true })) + "</td></tr>";
      }).join("");
      // Retained failure cases: extraction misses plus decoys that PASSED the
      // verbatim gate (a fabricated statistic admitted = gate failure).
      var missed = papers.filter(function (p) {
        return (p.false_positives > 0) || (p.false_negatives > 0) || !p.admitted;
      });
      var decoyLeaks = decoys.filter(function (d) { return d.verified === true; });
      var failureHtml = "";
      if (!audit) {
        failureHtml = SG.emptyState("Audit bundle unavailable — endpoint error; aggregate metrics above are unaffected.");
      } else {
        failureHtml =
          '<section class="sg-panel" style="margin-top:16px"><div class="sg-panel-head">'
          + "<span>PER-EXTRACTION-PATH BREAKDOWN</span></div><div class='sg-panel-body'>"
          + '<div class="sg-table-wrap"><table class="sg-table"><thead><tr>'
          + "<th>PATH</th><th>PAPERS</th><th>TP</th><th>FP</th><th>FN</th>"
          + "<th>PRECISION</th><th>RECALL</th><th>REJ / REVIEW</th></tr></thead><tbody>"
          + (pathRows || "<tr><td colspan='8'>" + SG.absence("no papers in audit") + "</td></tr>")
          + "</tbody></table></div>"
          + '<p class="sg-caption sg-muted" style="margin-top:8px">Path = ingestion route: '
          + "<code class='mono'>pdf_bytes</code> (rendered-PDF round-trip, first 5 corpus papers) "
          + "vs <code class='mono'>layout_blocks</code> (direct block ingest). Counts are verbatim-gate "
          + "admissions against each paper's gold tuples; REJ/REVIEW = rejected claims / staged review items.</p>"
          + "</div></section>"
          + '<section class="sg-panel" style="margin-top:16px"><div class="sg-panel-head">'
          + "<span>PER-PAPER OUTCOMES</span><span class='sg-mono-tag'>" + papers.length + " ROWS</span></div>"
          + '<div class="sg-panel-body"><div class="sg-table-wrap"><table class="sg-table"><thead><tr>'
          + "<th>PAPER</th><th>PATH</th><th>TP</th><th>FP</th><th>FN</th>"
          + "<th>VER / REJ / REV</th><th>STATUS</th></tr></thead><tbody>"
          + paperRows
          + "</tbody></table></div></div></section>"
          + '<section class="sg-panel" style="margin-top:16px"><div class="sg-panel-head">'
          + "<span>FAILURE CASES — RETAINED, NEVER SILENT</span></div><div class='sg-panel-body'>"
          + (missed.length
            ? "<p class='sg-small'>Papers with extraction misses or a non-admitted report "
              + "(inset bar marks the row above):</p><ul class='sg-list'>"
              + missed.map(function (p) {
                  return "<li><span class='sg-mono-data'>" + esc(p.paper_id) + "</span> "
                    + SG.tag(p.extraction_path || "?", {})
                    + " <span class='sg-caption sg-muted'>FP " + (p.false_positives || 0)
                    + " · FN " + (p.false_negatives || 0)
                    + (p.admitted ? "" : " · REPORT NOT ADMITTED") + "</span></li>";
                }).join("") + "</ul>"
            : SG.emptyState("No extraction misses — every paper admitted with zero FP/FN."))
          + (decoyLeaks.length
            ? "<p class='sg-small' style='margin-top:12px'><strong>GATE FAILURES — fabricated statistics "
              + "admitted past the verbatim gate:</strong></p><ul class='sg-list'>"
              + decoyLeaks.map(function (d) {
                  return "<li><span class='sg-mono-data'>" + esc(d.claim_id || "?") + "</span> "
                    + "<span class='sg-caption sg-muted'>paper " + esc(d.paper_id || "?") + "</span></li>";
                }).join("") + "</ul>"
            : "<p class='sg-small sg-muted' style='margin-top:12px'>"
              + decoys.length + " planted decoy claim(s); all rejected by the verbatim gate.</p>")
          + '<p class="sg-caption sg-muted" style="margin-top:10px">Full bundle (reports, contradictions, '
          + "experiments) via <code class='mono'>scigraph benchmark --json</code> / "
          + "<code class='mono'>run_benchmark_audit</code>; REST serves this additive JSON shape only.</p>"
          + "</div></section>";
      }
      el.innerHTML =
        '<div class="sg-crumbs">EVALUATION / <b>BENCHMARKS</b></div>'
        + '<h1 class="sg-h1">BENCHMARK DASHBOARD</h1>'
        + '<p class="sg-scope-note"><strong>ON BENCHMARK CORPUS</strong> — '
        + esc(m.total_papers != null ? m.total_papers : "—") + " PAPERS across two ingestion paths "
        + "(pdf_bytes round-trip, layout_blocks). "
        + "THESE NUMBERS DESCRIBE THIS CORPUS — NOT ACCURACY CLAIMS ABOUT SCIENCE, "
        + "NOT A PROMISE ABOUT YOUR PAPERS. REPRODUCE WITH <code class='mono'>scigraph benchmark</code>.</p>"
        + '<div class="sg-kpi-row">'
        + metric(m.precision != null ? m.precision.toFixed(4) : null, "PRECISION", "claim extraction")
        + metric(m.recall != null ? m.recall.toFixed(4) : null, "RECALL", "claim extraction")
        + metric(m.f1_score != null ? m.f1_score.toFixed(4) : null, "F1", "claim extraction")
        + metric(m.adversarial_decoys_rejected != null ? m.adversarial_decoys_rejected + "/" + (m.adversarial_decoys_rejected + m.fabricated_dois_accepted + m.fabricated_p_values_accepted || "—") : null, "DECOY REJECTION", "planted false stats")
        + metric(m.elapsed_ms != null ? (m.elapsed_ms / 1000).toFixed(1) + "s" : null, "ELAPSED", "full benchmark run")
        + "</div>"
        + '<div class="sg-grid cols-2">'
        + '<section class="sg-panel"><div class="sg-panel-head"><span>ADVERSARIAL RESULTS</span></div><div class="sg-panel-body">'
        + SG.kv("fabricated DOIs accepted", esc(m.fabricated_dois_accepted != null ? m.fabricated_dois_accepted : "—"))
        + SG.kv("fabricated p-values accepted", esc(m.fabricated_p_values_accepted != null ? m.fabricated_p_values_accepted : "—"))
        + SG.kv("contradictions detected", esc(m.contradictions_detected != null ? m.contradictions_detected : "—"))
        + SG.kv("experiments proposed", esc(m.experiments_proposed != null ? m.experiments_proposed : "—"))
        + "</div></section>"
        + '<section class="sg-panel"><div class="sg-panel-head"><span>WORKSPACE CORPUS (LIVE)</span></div><div class="sg-panel-body">'
        + (health ? SG.kv("papers", esc(health.papers)) + SG.kv("claims", esc(health.claims)) + SG.kv("api version", esc(health.version)) : SG.emptyState("health endpoint unavailable"))
        + "</div></section>"
        + "</div>"
        + failureHtml
        + SG.honestyLine();
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S10 — RESEARCH GAPS (UNMAPPED territory, derived view)
     ====================================================================== */
  async function screenGaps(el) {
    el.innerHTML = SG.working("surveying unmapped territory");
    try {
      var data = await api("/api/v1/claims");
      var claims = data.claims || [];
      // Derived view: group claims by outcome; thin regions = UNMAPPED.
      var byOutcome = {};
      claims.forEach(function (c) {
        var k = String((c.claim_tuple && c.claim_tuple.outcome) || "UNSPECIFIED");
        (byOutcome[k] = byOutcome[k] || []).push(c);
      });
      var keys = Object.keys(byOutcome).sort();
      var singletonTopics = [];
      var topicCounts = {};
      claims.forEach(function (c) {
        var t = c.claim_tuple || {};
        var key = [t.intervention, t.outcome].map(function (s) {
          return String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
        }).join(" × ");
        topicCounts[key] = (topicCounts[key] || 0) + 1;
      });
      Object.keys(topicCounts).forEach(function (k) {
        if (topicCounts[k] === 1) singletonTopics.push(k);
      });
      var cells = keys.map(function (k) {
        var n = byOutcome[k].length;
        var inner = n < 2
          ? '<span class="sg-mono-tag">UNMAPPED</span><span>' + esc(k) + '</span><span class="sg-caption">' + n + " claim — below replication threshold</span>"
          : "<div class='sg-panel-head'><span>" + esc(k) + "</span><span>" + n + " CLAIMS</span></div><div class='sg-panel-body sg-mono-data'>"
            + byOutcome[k].slice(0, 4).map(function (c) {
              return "<div>" + SG.directionLabel(c.claim_tuple && c.claim_tuple.direction) + " · "
                + esc(c.claim_id) + "</div>";
            }).join("") + (n > 4 ? "<div class='sg-muted'>… " + (n - 4) + " more</div>" : "") + "</div>";
        return '<div class="' + (n < 2 ? "sg-unmapped" : "sg-panel") + '" style="min-height:110px">'
          + inner + "</div>";
      }).join("");
      el.innerHTML =
        '<div class="sg-crumbs">DISCOVERY / <b>RESEARCH GAPS</b></div>'
        + '<h1 class="sg-h1">RESEARCH GAPS · UNMAPPED TERRITORY</h1>'
        + '<p class="sg-scope-note">DERIVED VIEW — REGIONS WITH FEWER THAN 2 VERIFIED CLAIMS '
        + 'ARE UNMAPPED, NOT EMPTY. GAPS DESCRIBE THE CORPUS, NOT THE STATE OF NATURE.</p>'
        + '<div class="sg-grid cols-3">' + (cells || SG.unmapped("no claims", "nothing mapped yet")) + "</div>"
        + '<section class="sg-panel" style="margin-top:16px"><div class="sg-panel-head">'
        + "<span>SINGLETON TOPICS — ONE CLAIM, NO REPLICATION</span></div><div class='sg-panel-body'>"
        + (singletonTopics.length
          ? "<ul class='sg-list'>" + singletonTopics.map(function (k) {
              return "<li class='sg-mono-data'>" + esc(k) + "</li>";
            }).join("") + "</ul>"
          : SG.emptyState("No singleton topics — every (intervention, outcome) has ≥2 claims."))
        + "</div></section>" + SG.honestyLine();
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S11 — OUTPUTS / REPORTS
     ====================================================================== */
  async function screenOutputs(el) {
    el.innerHTML =
      '<div class="sg-crumbs">OUTPUTS / <b>REPORTS</b></div>'
      + '<h1 class="sg-h1">OUTPUTS · EXPORT CENTER</h1>'
      + '<p class="sg-scope-note">EXPORTED ARTIFACTS INHERIT THE RECEIPT: accession, workspace, '
      + 'revision context, and the honesty line travel with the export. '
      + 'AN ARTIFACT THAT CAN\'T BE TRACED BACK IS A DEFECT.</p>'
      + '<div class="sg-grid cols-2">'
      + exportCard("REPORT — HTML", "Rendered claim-graph report (product surface, AXIOM tokens)", "/api/v1/report?format=html")
      + exportCard("REPORT — MARKDOWN", "Plain-text report for review pipelines", "/api/v1/report?format=markdown")
      + exportCard("REPORT — JSON", "Full export bundle: papers, claims, edges, contradictions, experiments", "/api/v1/report?format=json")
      + exportCard("SARIF 2.1.0", "Contradictions as static-analysis results", "/api/v1/report?format=sarif")
      + exportCard("CLASSIC EXPLORER", "Pre-AXIOM single-file explorer (preserved)", "/classic")
      + exportCard("OPENAPI SPEC", "Machine-readable API contract", "/openapi.json")
      + "</div>"
      + '<section class="sg-panel" style="margin-top:16px"><div class="sg-panel-head">'
      + "<span>REPORT RECEIPT</span></div><div class='sg-panel-body sg-mono-data'>"
      + SG.kv("workspace", esc(SG.CTX.workspace_id || "— not workspace-bound"))
      + SG.kv("org", esc(SG.CTX.org_id || "—"))
      + SG.kv("api version", esc(SG.CTX.api_version || "—"))
      + SG.kv("context", esc(SG.CTX.mode || "—"))
      + "</div></section>" + SG.honestyLine();
    function exportCard(title, desc, href) {
      var isApi = href.indexOf("/api/") === 0;
      return '<section class="sg-panel"><div class="sg-panel-head"><span>' + esc(title) + "</span></div>"
        + '<div class="sg-panel-body"><p class="sg-small" style="margin-bottom:12px">' + esc(desc) + "</p>"
        + (isApi
          ? '<button class="sg-btn small" data-fetch="' + esc(href) + '">FETCH →</button> '
            + '<a class="sg-btn small" href="' + esc(href) + '" target="_blank" rel="noopener">OPEN ↗</a>'
          : '<a class="sg-btn small" href="' + esc(href) + '">OPEN →</a>')
        + '<div class="sg-caption sg-muted" data-out style="margin-top:8px"></div></div></section>';
    }
    el.querySelectorAll("[data-fetch]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var out = btn.parentElement.querySelector("[data-out]");
        out.textContent = "[WORKING] fetching…";
        fetch(btn.getAttribute("data-fetch"), {
          headers: SG.token() ? { "Authorization": "Bearer " + SG.token() } : {},
        }).then(function (r) {
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.text();
        }).then(function (text) {
          out.textContent = "OK — " + text.length + " bytes. Use OPEN ↗ to view/download.";
        }).catch(function (err) { out.innerHTML = SG.errorBanner(err); });
      });
    });
  }

  /* ======================================================================
     S12 — WORKSPACE SETTINGS
     ====================================================================== */
  async function screenSettings(el) {
    el.innerHTML = SG.working("loading workspace context");
    try {
      var results = await Promise.allSettled([
        api("/health"),
        api("/api/v1/audit?limit=20"),
        api("/api/v1/watches"),
        api("/api/v1/adjudications"),
        SG.accountsEnabled() ? api("/api/v1/auth/me") : Promise.resolve(null),
        SG.accountsEnabled() ? api("/api/v1/auth/sessions") : Promise.resolve(null),
        SG.accountsEnabled() ? api("/api/v1/auth/accounts") : Promise.resolve(null),
      ]);
      var health = results[0].status === "fulfilled" ? results[0].value : null;
      var audit = results[1].status === "fulfilled" ? (results[1].value.events || []) : null;
      var watches = results[2].status === "fulfilled" ? (results[2].value.watches || []) : null;
      var adjs = results[3].status === "fulfilled" ? (results[3].value.adjudications || []) : null;
      var me = results[4].status === "fulfilled" ? results[4].value : null;
      var sessionsResp = results[5].status === "fulfilled" ? results[5].value : null;
      var sessions = sessionsResp && sessionsResp.sessions ? sessionsResp.sessions : null;
      var accountsResp = results[6].status === "fulfilled" ? results[6].value : null;
      var accounts = accountsResp && accountsResp.accounts ? accountsResp.accounts : null;
      var hasToken = !!SG.token();
      el.innerHTML =
        '<div class="sg-crumbs">OUTPUTS / <b>WORKSPACE SETTINGS</b></div>'
        + '<h1 class="sg-h1">WORKSPACE SETTINGS</h1>'
        + '<div class="sg-grid cols-2">'
        + '<section class="sg-panel"><div class="sg-panel-head"><span>CONTEXT</span></div><div class="sg-panel-body sg-mono-data">'
        + SG.kv("workspace", esc(SG.CTX.workspace_id || "— not workspace-bound (standalone store)"))
        + SG.kv("org", esc(SG.CTX.org_id || "—"))
        + SG.kv("mode", esc(SG.CTX.mode || "—"))
        + SG.kv("api version", esc((health && health.version) || SG.CTX.api_version || "—"))
        + SG.kv("papers / claims", esc(health ? health.papers + " / " + health.claims : "—"))
        + "</div></section>"
        + (SG.accountsEnabled()
          ? '<section class="sg-panel"><div class="sg-panel-head"><span>ACCOUNT</span></div><div class="sg-panel-body">'
            + (me
              ? SG.kv("signed in as", esc(me.email || "—"))
                + SG.kv("account kind", esc(me.kind || "—"))
                + SG.kv("role", esc(me.role || "—"))
                + SG.kv("session expires", esc(me.expires_at || "—"))
                + '<div class="sg-toolbar" style="margin-top:10px">'
                + '<button class="sg-btn small danger" id="sg-signout">SIGN OUT</button></div>'
              : '<p class="sg-small sg-muted">Not signed in. '
                + 'Accounts are operator-provisioned under eval license — '
                + 'see the sign-in screen.</p>'
                + '<div class="sg-toolbar"><a class="sg-btn small" href="#/">SIGN IN →</a></div>')
            + "</div></section>"
          : "")
        + (me && me.role === "admin" && sessions !== null
          ? '<section class="sg-panel"><div class="sg-panel-head"><span>ACTIVE SESSIONS</span><span>'
            + sessions.length + "</span></div><div class='sg-panel-body'>"
            + (sessions.length
              ? "<ul class='sg-list'>" + sessions.map(function (s) {
                  return "<li class='sg-mono-data'>" + esc(s.email || "?")
                    + " · " + esc(s.created_at || "")
                    + " → " + esc(s.expires_at || "")
                    + " <button class='sg-btn small danger' data-sg-revoke='"
                    + esc(s.session_id) + "'>REVOKE</button></li>";
                }).join("") + "</ul>"
              : SG.emptyState("No active sessions."))
            + '<div id="sg-sess-msg" class="sg-caption sg-muted"></div>'
            + "</div></section>"
          : "")
        + (me && me.role === "admin" && accounts !== null
          ? '<section class="sg-panel"><div class="sg-panel-head"><span>MEMBERS</span><span>'
            + accounts.length + "</span></div><div class='sg-panel-body'>"
            + (accounts.length
              ? "<ul class='sg-list'>" + accounts.map(function (a) {
                  var roleOpts = ["reader", "ingestor", "adjudicator", "admin"].map(function (r) {
                    return "<option value='" + r + "'" + (a.role === r ? " selected" : "") + ">"
                      + r.toUpperCase() + "</option>";
                  }).join("");
                  return "<li class='sg-mono-data'>" + esc(a.email || "?")
                    + " · org " + esc(a.org_id || "—")
                    + " · ws " + esc(a.workspace_id || "—")
                    + (a.orcid_id ? " · orcid " + esc(a.orcid_id) : "")
                    + (a.disabled ? " · DISABLED" : "")
                    + " <select class='sg-input' style='width:auto;display:inline-block' "
                    + "data-sg-role-for='" + esc(a.email) + "' aria-label='Role for "
                    + esc(a.email) + "'>" + roleOpts + "</select>"
                    + " <button class='sg-btn small' data-sg-role-save='"
                    + esc(a.email) + "'>SAVE</button></li>";
                }).join("") + "</ul>"
              : SG.emptyState("No accounts."))
            + '<div id="sg-acct-msg" class="sg-caption sg-muted"></div>'
            + '<p class="sg-small sg-muted" style="margin-top:8px">Role changes apply '
            + 'to live sessions on the next request. Org/workspace scope and '
            + 'provisioning use <code class="mono">scigraph account</code>.</p>'
            + "</div></section>"
          : "")
        + '<section class="sg-panel"><div class="sg-panel-head"><span>AUTH — BEARER TOKEN</span></div><div class="sg-panel-body">'
        + '<p class="sg-small sg-muted" style="margin-bottom:10px">The API uses the same '
        + 'Bearer-token RBAC as the CLI (<code class="mono">--tokens</code>). The token is '
        + 'stored in this browser\'s localStorage and sent as <code class="mono">Authorization: Bearer</code>. '
        + 'It is never displayed back.</p>'
        + '<div class="sg-field"><label class="sg-label" for="sg-token">TOKEN</label>'
        + '<input class="sg-input" id="sg-token" type="password" autocomplete="off" '
        + 'placeholder="' + (hasToken ? "•••••••• (set — enter new to replace)" : "paste bearer token") + '"></div>'
        + '<div class="sg-toolbar"><button class="sg-btn small solid" id="sg-token-set">SET TOKEN</button>'
        + (hasToken ? '<button class="sg-btn small danger" id="sg-token-clear">CLEAR</button>' : "")
        + '<span class="sg-mono-tag" id="sg-token-state">' + (hasToken ? "TOKEN SET" : "OPEN MODE") + "</span></div>"
        + '<div id="sg-token-msg" class="sg-caption sg-muted"></div>'
        + "</div></section>"
        + '<section class="sg-panel"><div class="sg-panel-head"><span>WORKSPACE WATCHES</span><span>'
        + (watches ? watches.length : "—") + "</span></div><div class='sg-panel-body'>"
        + (watches === null ? SG.emptyState("unavailable — workspace not bound or insufficient role")
          : watches.length ? "<ul class='sg-list'>" + watches.map(function (w) {
              return "<li class='sg-mono-data'>" + esc(w.intervention || "?") + " × " + esc(w.outcome || "?")
                + " → " + esc(w.webhook_url || "") + " <span class='sg-muted'>[" + esc(w.watch_id || "") + "]</span></li>";
            }).join("") + "</ul>"
          : SG.emptyState("No watches registered."))
        + "</div></section>"
        + '<section class="sg-panel"><div class="sg-panel-head"><span>ADJUDICATION RECORDS</span><span>'
        + (adjs ? adjs.length : "—") + "</span></div><div class='sg-panel-body'>"
        + (adjs === null ? SG.emptyState("unavailable — workspace not bound")
          : adjs.length ? "<ul class='sg-list'>" + adjs.slice(0, 10).map(function (v) {
              var r = v.record || {};
              return "<li class='sg-mono-data'>" + esc(r.verdict || "?") + " · "
                + esc(String(r.signature || "").slice(0, 40)) + "… · " + esc(r.actor || "?")
                + " <span class='sg-muted'>[" + esc(r.created_at_utc || "") + "]</span></li>";
            }).join("") + "</ul>"
          : SG.emptyState("No adjudication records."))
        + "</div></section>"
        + '<section class="sg-panel"><div class="sg-panel-head"><span>AUDIT LOG — LAST 20</span></div><div class="sg-panel-body">'
        + (audit === null ? SG.emptyState("unavailable — workspace not bound")
          : audit.length ? "<ul class='sg-list'>" + audit.map(function (ev) {
              return "<li class='sg-mono-data'>" + esc(ev.timestamp_utc || "") + " · "
                + SG.tag(ev.action || "?", {}) + " · " + esc(ev.status || "?")
                + " <span class='sg-muted'>" + esc(ev.detail || "") + "</span></li>";
            }).join("") + "</ul>"
          : SG.emptyState("No audit events."))
        + "</div></section>"
        + "</div>";
      var setBtn = document.getElementById("sg-token-set");
      var clearBtn = document.getElementById("sg-token-clear");
      var msg = document.getElementById("sg-token-msg");
      var input = document.getElementById("sg-token");
      setBtn.addEventListener("click", function () {
        var v = input.value.trim();
        if (!v) { msg.textContent = "enter a token first"; return; }
        SG.setToken(v);
        msg.textContent = "token stored — reload or retry a screen to apply";
        SG.announce("Bearer token updated");
      });
      if (clearBtn) clearBtn.addEventListener("click", function () {
        SG.setToken("");
        msg.textContent = "token cleared — open mode";
        location.reload();
      });
      var signoutBtn = document.getElementById("sg-signout");
      if (signoutBtn) signoutBtn.addEventListener("click", function () {
        SG.logout().then(function () { location.reload(); });
      });
      var sessMsg = document.getElementById("sg-sess-msg");
      document.querySelectorAll("[data-sg-revoke]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          api("/api/v1/auth/sessions/revoke", {
            method: "POST",
            body: JSON.stringify({ session_id: btn.getAttribute("data-sg-revoke") }),
          }).then(function () {
            if (sessMsg) sessMsg.textContent = "session revoked";
            SG.announce("Session revoked");
            setTimeout(function () { location.reload(); }, 600);
          }).catch(function (err) {
            if (sessMsg) sessMsg.textContent = "revoke failed: " + (err.message || err);
          });
        });
      });
      var acctMsg = document.getElementById("sg-acct-msg");
      document.querySelectorAll("[data-sg-role-save]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var email = btn.getAttribute("data-sg-role-save");
          var select = document.querySelector(
            "[data-sg-role-for='" + email + "']");
          var role = select ? select.value : null;
          if (!role) { if (acctMsg) acctMsg.textContent = "no role selected"; return; }
          api("/api/v1/auth/accounts/update", {
            method: "POST",
            body: JSON.stringify({ email: email, role: role }),
          }).then(function () {
            if (acctMsg) acctMsg.textContent = "role updated for " + email;
            SG.announce("Role updated");
            setTimeout(function () { location.reload(); }, 600);
          }).catch(function (err) {
            if (acctMsg) acctMsg.textContent = "update failed: " + (err.message || err);
          });
        });
      });
    } catch (err) { renderError(el, err); }
  }

  /* ======================================================================
     S26 — SIGN IN (account sessions; operator-provisioned, sales-led)
     ====================================================================== */
  function renderSignIn(el) {
    el.innerHTML =
      '<div class="sg-auth-card" role="form" aria-label="Sign in">'
      + '<div class="sg-mono-tag" style="color:var(--sg-ink-45)">'
      + "S26 · SIGN IN · HOSTED WORKSPACE</div>"
      + '<h2 class="sg-h2" style="margin:10px 0 4px">Sign in</h2>'
      + '<p class="sg-caption sg-muted" style="margin-bottom:16px">'
      + "Accounts are provisioned under eval license — there is no self-serve signup.</p>"
      + '<form id="sg-login-form">'
      + '<div class="sg-field"><label class="sg-label" for="sg-login-email">EMAIL</label>'
      + '<input class="sg-input" id="sg-login-email" type="email" required '
      + 'autocomplete="username" placeholder="name@institution.edu"></div>'
      + '<div class="sg-field"><label class="sg-label" for="sg-login-pass">PASSWORD</label>'
      + '<input class="sg-input" id="sg-login-pass" type="password" required '
      + 'autocomplete="current-password"></div>'
      + '<button class="sg-btn solid" type="submit" style="width:100%;justify-content:center">'
      + "SIGN IN →</button></form>"
      + '<div class="sg-toolbar" style="margin-top:12px">'
      + '<button class="sg-btn small" type="button" id="sg-login-token" '
      + 'aria-expanded="false">USE API TOKEN INSTEAD</button></div>'
      + '<div id="sg-login-token-pane" hidden style="margin-top:12px">'
      + '<div class="sg-field"><label class="sg-label" for="sg-login-raw">BEARER TOKEN</label>'
      + '<input class="sg-input" id="sg-login-raw" type="password" '
      + 'autocomplete="off" placeholder="paste bearer token"></div>'
      + '<button class="sg-btn small solid" type="button" id="sg-login-raw-set">SET TOKEN</button>'
      + '<div id="sg-login-raw-msg" class="sg-caption sg-muted"></div></div>'
      + (SG.CTX.password_reset_enabled
        ? '<div class="sg-toolbar" style="margin-top:12px">'
          + '<button class="sg-btn small" type="button" id="sg-reset-request-btn" '
          + 'aria-expanded="false">FORGOT PASSWORD?</button></div>'
          + '<div id="sg-reset-request-pane" hidden style="margin-top:12px">'
          + '<form id="sg-reset-request-form">'
          + '<div class="sg-field"><label class="sg-label" for="sg-reset-email">ACCOUNT EMAIL</label>'
          + '<input class="sg-input" id="sg-reset-email" type="email" required '
          + 'autocomplete="username"></div>'
          + '<button class="sg-btn small solid" type="submit">SEND RESET LINK</button></form>'
          + '<div id="sg-reset-request-msg" class="sg-caption sg-muted" '
          + 'style="margin-top:8px"></div></div>'
        : "")
      + '<div id="sg-reset-confirm-pane" hidden style="margin-top:12px">'
          + '<p class="sg-caption sg-muted">Enter the reset token from your '
          + 'operator-delivered link, then choose a new password.</p>'
          + '<form id="sg-reset-confirm-form">'
          + '<div class="sg-field"><label class="sg-label" for="sg-reset-token">RESET TOKEN</label>'
          + '<input class="sg-input" id="sg-reset-token" type="password" required '
          + 'autocomplete="off"></div>'
          + '<div class="sg-field"><label class="sg-label" for="sg-reset-newpass">NEW PASSWORD</label>'
          + '<input class="sg-input" id="sg-reset-newpass" type="password" required '
          + 'autocomplete="new-password" minlength="12"></div>'
          + '<button class="sg-btn small solid" type="submit">RESET PASSWORD</button></form>'
          + '<div id="sg-reset-confirm-msg" class="sg-caption sg-muted" '
          + 'style="margin-top:8px"></div></div>'
      + (SG.CTX.orcid_enabled
        ? '<div style="margin-top:16px"><a class="sg-btn small" '
          + 'href="/api/v1/auth/orcid/start">CONTINUE WITH ORCID</a></div>'
        : '<p class="sg-caption sg-muted" style="margin-top:16px">'
          + "CONTINUE WITH ORCID — available on hosted deployments issued under "
          + "eval license. Eval licenses are issued via sales, not self-serve.</p>")
      + '<div id="sg-login-msg" class="sg-caption" role="alert" '
      + 'style="margin-top:8px;color:var(--sg-fail,#b3261e)"></div>'
      + "</div>";

    var form = document.getElementById("sg-login-form");
    var msg = document.getElementById("sg-login-msg");
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var email = document.getElementById("sg-login-email").value.trim();
      var password = document.getElementById("sg-login-pass").value;
      msg.textContent = "";
      SG.login(email, password).then(function (res) {
        SG.setToken(res.token);
        SG.announce("Signed in as " + (res.email || email));
        location.reload();
      }).catch(function (err) {
        msg.textContent = (err && err.status === 401)
          ? "invalid credentials"
          : "sign-in failed: " + (err && err.message ? err.message : err);
      });
    });
    var tokBtn = document.getElementById("sg-login-token");
    var tokPane = document.getElementById("sg-login-token-pane");
    tokBtn.addEventListener("click", function () {
      var open = tokPane.hasAttribute("hidden");
      if (open) tokPane.removeAttribute("hidden"); else tokPane.setAttribute("hidden", "");
      tokBtn.setAttribute("aria-expanded", String(open));
    });
    document.getElementById("sg-login-raw-set").addEventListener("click", function () {
      var v = document.getElementById("sg-login-raw").value.trim();
      var m = document.getElementById("sg-login-raw-msg");
      if (!v) { m.textContent = "enter a token first"; return; }
      SG.setToken(v);
      location.reload();
    });

    var resetBtn = document.getElementById("sg-reset-request-btn");
    if (resetBtn) {
      var resetPane = document.getElementById("sg-reset-request-pane");
      resetBtn.addEventListener("click", function () {
        var open = resetPane.hasAttribute("hidden");
        if (open) resetPane.removeAttribute("hidden"); else resetPane.setAttribute("hidden", "");
        resetBtn.setAttribute("aria-expanded", String(open));
      });
      document.getElementById("sg-reset-request-form")
        .addEventListener("submit", function (ev) {
          ev.preventDefault();
          var email = document.getElementById("sg-reset-email").value.trim();
          var m = document.getElementById("sg-reset-request-msg");
          m.textContent = "";
          SG.requestPasswordReset(email).then(function () {
            m.textContent = "If an account exists for that email, a reset "
              + "link is on its way. It expires in one hour.";
          }).catch(function (err) {
            m.textContent = "reset request failed: "
              + (err && err.message ? err.message : err);
          });
        });
    }

    // A webhook-delivered link can deep-link here as ?reset_token=…; the
    // pane also accepts a pasted token. The confirm endpoint is available
    // whenever accounts are enabled — it does not need the webhook.
    var confirmPane = document.getElementById("sg-reset-confirm-pane");
    if (confirmPane) {
      var urlToken = "";
      try {
        urlToken = new URLSearchParams(window.location.search).get("reset_token") || "";
      } catch (e) { urlToken = ""; }
      if (urlToken) {
        confirmPane.removeAttribute("hidden");
        document.getElementById("sg-reset-token").value = urlToken;
      }
      document.getElementById("sg-reset-confirm-form")
        .addEventListener("submit", function (ev) {
          ev.preventDefault();
          var token = document.getElementById("sg-reset-token").value.trim();
          var password = document.getElementById("sg-reset-newpass").value;
          var m = document.getElementById("sg-reset-confirm-msg");
          m.textContent = "";
          SG.confirmPasswordReset(token, password).then(function () {
            m.style.color = "var(--sg-pass,#1a7f37)";
            m.textContent = "Password updated — sign in with the new password.";
            document.getElementById("sg-reset-newpass").value = "";
          }).catch(function (err) {
            m.style.color = "var(--sg-fail,#b3261e)";
            m.textContent = "reset failed: "
              + (err && err.message ? err.message : err);
          });
        });
    }
  }

  function needsSignIn() {
    return !!(SG.CTX.auth_required && SG.CTX.accounts_enabled && !SG.token());
  }

  /* ======================================================================
     Router + chrome
     ====================================================================== */
  var SCREENS = [
    { hash: "#/studio", label: "Research Studio", domain: "RESEARCH", id: "S01", render: screenStudio },
    { hash: "#/library", label: "Paper Library", domain: "RESEARCH", id: "S02", render: screenLibrary },
    { hash: "#/evidence", label: "Evidence Inspector", domain: "EVIDENCE", id: "S03", render: screenEvidence },
    { hash: "#/verify", label: "Verify Queue", domain: "EVIDENCE", id: "S04", render: screenVerify },
    { hash: "#/graph", label: "Claim Graph", domain: "REASONING", id: "S05", render: screenGraph },
    { hash: "#/contradictions", label: "Contradictions", domain: "REASONING", id: "S06", render: screenContradictions },
    { hash: "#/reasoning", label: "Reasoning Inspector", domain: "REASONING", id: "S07", render: screenReasoning },
    { hash: "#/experiments", label: "Experiments", domain: "DISCOVERY", id: "S08", render: screenExperiments },
    { hash: "#/gaps", label: "Research Gaps", domain: "DISCOVERY", id: "S10", render: screenGaps },
    { hash: "#/benchmarks", label: "Benchmarks", domain: "EVALUATION", id: "S09", render: screenBenchmarks },
    { hash: "#/outputs", label: "Outputs / Reports", domain: "OUTPUTS", id: "S11", render: screenOutputs },
    { hash: "#/settings", label: "Workspace Settings", domain: "OUTPUTS", id: "S12", render: screenSettings },
  ];
  var DEFAULT = SCREENS[0];

  function ctxLabel() {
    if (SG.CTX.workspace_id) return "SG-WS-" + String(SG.CTX.workspace_id).toUpperCase();
    if (SG.CTX.org_id) return "SG-" + String(SG.CTX.org_id).toUpperCase();
    return "SG-LOCAL";
  }

  function renderChrome(active) {
    var top = document.getElementById("sg-topbar");
    var hasToken = !!SG.token();
    top.innerHTML =
      '<div class="brand"><img src="/ui/brand/wordmark.svg" alt="scigraph" '
      + 'onerror="this.style.display=\'none\'">'
      + '<span class="mono" style="font-size:11px;letter-spacing:.14em">[I×C×O]</span></div>'
      + '<span class="ctx"><b>' + esc(ctxLabel()) + "</b> · " + esc(active.id) + " "
      + esc(active.label.toUpperCase()) + " · API " + esc(SG.CTX.api_version || "—") + "</span>"
      + '<div class="actions"><span class="sg-auth ' + (hasToken ? "ok" : "need") + '">'
      + (hasToken ? "TOKEN SET" : "OPEN MODE") + "</span>"
      + '<a class="sg-btn small" href="/classic" style="text-decoration:none">CLASSIC ↗</a></div>';
    var nav = document.getElementById("sg-nav");
    var html = "", lastDomain = null;
    SCREENS.forEach(function (s) {
      if (s.domain !== lastDomain) {
        html += '<div class="domain">' + esc(s.domain) + "</div>";
        lastDomain = s.domain;
      }
      html += '<a href="' + s.hash + '"' + (s === active ? ' aria-current="page"' : "") + ">"
        + "<span>" + esc(s.label) + "</span><span class=\"n\">" + s.id + "</span></a>";
    });
    nav.innerHTML = html;
    document.getElementById("sg-footbar").innerHTML =
      '<span>AXIOM · SCIGRAPH ' + esc(SG.CTX.api_version || "") + " · " + esc(ctxLabel()) + "</span>"
      + '<span>VERIFIED SOURCE ≠ SCIENTIFIC TRUTH · ' + esc(active.id) + "</span>";
  }

  function route() {
    var hash = window.location.hash || "";
    var screen = SCREENS.filter(function (s) { return s.hash === hash; })[0] || DEFAULT;
    renderChrome(screen);
    var el = main();
    if (needsSignIn()) {
      el.innerHTML = "";
      renderSignIn(el);
      return;
    }
    el.innerHTML = SG.working(screen.label.toLowerCase());
    screen.render(el).catch(function (err) { renderError(el, err); });
    document.title = "SciGraph — " + screen.label;
  }

  window.addEventListener("hashchange", route);
  route();
})();
