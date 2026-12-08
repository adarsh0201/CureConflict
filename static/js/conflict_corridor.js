/**
 * CureConflict — Conflict Corridor Analytical Intelligence Controller (Phase 1 + Historical Context)
 * Strictly read-only, country & territory actors only, raw + URL-deduplicated counts,
 * lazy-loaded tabs, race-condition guards, XSS escaping, and Retry controls.
 */
document.addEventListener("DOMContentLoaded", () => {
    const esc = (v) =>
        String(v ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");

    const state = {
        activeTab: "overview",
        seriesMode: "published",
        overviewData: null,
        eventsPage: 1,
        eventsLoaded: false,
        relationshipsLoaded: false,
        historyLoaded: false,
        qualityLoaded: false,
        reqIds: { overview: 0, events: 0, relationships: 0, history: 0, quality: 0 },
    };

    const getFilterParams = () => {
        const p = new URLSearchParams();
        const add = (key, id) => {
            const val = document.getElementById(id)?.value?.trim();
            if (val) p.set(key, val);
        };
        add("q", "cc-filter-q");
        add("territory", "cc-filter-territory");
        add("pair", "cc-filter-pair");
        add("category", "cc-filter-category");
        add("source", "cc-filter-source");
        add("start_date", "cc-filter-start");
        add("end_date", "cc-filter-end");
        return p;
    };

    function renderDailyChart(series) {
        const el = document.getElementById("cc-daily-chart");
        if (!el) return;
        if (!Array.isArray(series) || series.length === 0) {
            el.innerHTML = `<span class="cc-muted">No daily observations match the current filters.</span>`;
            return;
        }
        const maxVal = Math.max(1, ...series.map((s) => s.raw_count || 0));
        el.innerHTML = series
            .map((s) => {
                const pct = Math.max(4, Math.round(((s.raw_count || 0) / maxVal) * 100));
                const shortDate = String(s.date || "").slice(5);
                return `
                    <div class="cc-bar-col" title="${esc(s.date)}: ${s.raw_count} raw events">
                        <span class="cc-bar-val cc-mono">${s.raw_count}</span>
                        <div class="cc-bar-fill" style="height:${pct}%"></div>
                        <span class="cc-bar-lbl cc-mono">${esc(shortDate)}</span>
                    </div>
                `;
            })
            .join("");
    }

    async function loadOverview() {
        const reqId = ++state.reqIds.overview;
        const banner = document.getElementById("cc-sufficiency-banner");
        if (banner) banner.textContent = "Loading Conflict Corridor overview...";
        try {
            const params = getFilterParams();
            const res = await fetch(`/api/conflict-corridor/overview/?${params.toString()}`);
            if (reqId !== state.reqIds.overview) return;
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const d = await res.json();
            if (reqId !== state.reqIds.overview) return;
            state.overviewData = d;

            const c = d.counts || {};
            const setTxt = (id, val) => {
                const el = document.getElementById(id);
                if (el) el.textContent = val;
            };
            setTxt("cc-kpi-raw", (c.raw_processed_events ?? 0).toLocaleString());
            setTxt("cc-kpi-dedup", (c.url_deduplicated_events ?? 0).toLocaleString());
            setTxt("cc-kpi-attr", `${(c.territory_attributed_events ?? 0).toLocaleString()} (${c.attribution_pct ?? 0}%)`);
            setTxt("cc-kpi-bilateral", `${c.strict_bilateral_raw ?? 0} / ${c.strict_bilateral_url_deduplicated ?? 0}`);
            setTxt("cc-kpi-days", `${c.distinct_ingestion_days ?? 0}d ing / ${c.distinct_publication_days ?? 0}d pub`);
            setTxt("cc-kpi-sources", String(c.active_sources_count ?? 0));
            if (banner) banner.textContent = d.data_sufficiency?.notice || "";

            renderDailyChart(state.seriesMode === "ingested" ? d.daily_series_ingested : d.daily_series_published);

            const catWrap = document.getElementById("cc-category-table");
            if (catWrap) {
                const rows = d.by_category || [];
                catWrap.innerHTML = rows.length
                    ? `<table class="cc-table"><thead><tr><th>Category</th><th>Raw Events</th></tr></thead><tbody>${rows
                          .map((r) => `<tr><td>${esc(r.category)}</td><td class="cc-mono">${r.raw_count.toLocaleString()}</td></tr>`)
                          .join("")}</tbody></table>`
                    : `<span class="cc-muted">No matching categories.</span>`;
            }

            const topWrap = document.getElementById("cc-top-territories-table");
            if (topWrap) {
                const rows = d.top_primary_territories || [];
                topWrap.innerHTML = rows.length
                    ? `<table class="cc-table"><thead><tr><th>Country / Territory</th><th>ISO3</th><th>Raw</th></tr></thead><tbody>${rows
                          .map(
                              (r) =>
                                  `<tr class="cc-row-click" data-quick-iso="${esc(r.iso3)}"><td>${esc(r.name)}</td><td class="cc-mono">${esc(r.iso3)}</td><td class="cc-mono">${r.raw_count}</td></tr>`
                          )
                          .join("")}</tbody></table>`
                    : `<span class="cc-muted">No resolved primary territories match the filter.</span>`;
                topWrap.querySelectorAll("[data-quick-iso]").forEach((tr) => {
                    tr.addEventListener("click", () => {
                        const iso = tr.getAttribute("data-quick-iso");
                        const inp = document.getElementById("cc-filter-territory");
                        if (inp && iso) {
                            inp.value = iso;
                            reloadActiveAndInvalidate();
                        }
                    });
                });
            }
        } catch (err) {
            if (reqId !== state.reqIds.overview) return;
            if (banner) {
                banner.innerHTML = `Failed to load Conflict Corridor overview (${esc(err.message)}). <button type="button" class="cc-btn cc-btn-sm" id="cc-ov-retry">Retry</button>`;
                document.getElementById("cc-ov-retry")?.addEventListener("click", loadOverview);
            }
        }
    }

    async function loadEvents(page = 1) {
        const reqId = ++state.reqIds.events;
        state.eventsPage = page;
        const wrap = document.getElementById("cc-events-table-wrap");
        const meta = document.getElementById("cc-events-meta");
        if (wrap) wrap.innerHTML = `<span class="cc-muted">Loading event intelligence...</span>`;
        try {
            const params = getFilterParams();
            params.set("page", String(page));
            params.set("page_size", "20");
            params.set("dedupe_urls", document.getElementById("cc-events-dedupe")?.checked ? "1" : "0");
            params.set("date_field", document.getElementById("cc-events-datefield")?.value || "published");

            const res = await fetch(`/api/conflict-corridor/events/?${params.toString()}`);
            if (reqId !== state.reqIds.events) return;
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const d = await res.json();
            if (reqId !== state.reqIds.events) return;
            state.eventsLoaded = true;

            if (meta) {
                meta.textContent = `Raw: ${(d.raw_total ?? 0).toLocaleString()} • URL-Deduplicated: ${(d.url_deduplicated_total ?? 0).toLocaleString()}${d.dedupe_urls_applied ? " (URL deduplication active)" : ""}`;
            }

            const rows = d.results || [];
            if (wrap) {
                if (!rows.length) {
                    wrap.innerHTML = `<span class="cc-muted">No modern events match the current filters.</span>`;
                } else {
                    wrap.innerHTML = `<table class="cc-table"><thead><tr><th>Published (UTC)</th><th>Headline</th><th>Category</th><th>Territories</th><th>Source</th><th>Attribution</th></tr></thead><tbody>${rows
                        .map((ev, idx) => {
                            const pub = ev.published_at ? ev.published_at.slice(0, 16).replace("T", " ") : "—";
                            const pri = ev.primary_territory ? ev.primary_territory.iso3 : "—";
                            const sec = ev.secondary_territory ? ev.secondary_territory.iso3 : "";
                            const terrTxt = sec ? `${pri} ↔ ${sec}` : pri;
                            const audit = ev.resolution_audit ? `${ev.resolution_audit.status} (${ev.resolution_audit.confidence})` : "—";
                            return `<tr class="cc-row-click" data-ev-row="${idx}">
                                <td class="cc-mono">${esc(pub)}</td>
                                <td>${esc(ev.title)}</td>
                                <td><span class="cc-pill">${esc(ev.category)}</span></td>
                                <td class="cc-mono">${esc(terrTxt)}</td>
                                <td>${esc(ev.source_type || ev.source_name || "—")}</td>
                                <td class="cc-mono">${esc(audit)}</td>
                            </tr>`;
                        })
                        .join("")}</tbody></table>`;

                    wrap.querySelectorAll("[data-ev-row]").forEach((tr) => {
                        tr.addEventListener("click", () => {
                            const ev = rows[Number(tr.getAttribute("data-ev-row"))];
                            if (ev) openEventDrawer(ev);
                        });
                    });
                }
            }

            const pageInfo = document.getElementById("cc-ev-page-info");
            if (pageInfo) pageInfo.textContent = `Page ${d.page} / ${d.total_pages}`;
            const prevBtn = document.getElementById("cc-ev-prev");
            const nextBtn = document.getElementById("cc-ev-next");
            if (prevBtn) prevBtn.disabled = d.page <= 1;
            if (nextBtn) nextBtn.disabled = d.page >= d.total_pages;
        } catch (err) {
            if (reqId !== state.reqIds.events) return;
            if (wrap) {
                wrap.innerHTML = `<span class="cc-muted">Failed to load events (${esc(err.message)}). <button type="button" class="cc-btn cc-btn-sm" id="cc-ev-retry">Retry</button></span>`;
                document.getElementById("cc-ev-retry")?.addEventListener("click", () => loadEvents(state.eventsPage));
            }
        }
    }

    function openEventDrawer(ev) {
        const drawer = document.getElementById("cc-event-drawer");
        const body = document.getElementById("cc-drawer-body");
        if (!drawer || !body) return;
        drawer.hidden = false;
        const audit = ev.resolution_audit || {};
        const safeUrl = ev.url && /^https?:\/\//i.test(ev.url) ? esc(ev.url) : "";
        body.innerHTML = `
            <p style="margin:0 0 0.5rem; font-weight:600;">${esc(ev.title)}</p>
            <dl class="cc-kv">
                <dt>Source</dt><dd>${esc(ev.source_name || "—")} (${esc(ev.source_type || "—")})</dd>
                <dt>Published At</dt><dd class="cc-mono">${esc(ev.published_at || "—")}</dd>
                <dt>Ingested At</dt><dd class="cc-mono">${esc(ev.ingested_at || "—")}</dd>
                <dt>Processed At</dt><dd class="cc-mono">${esc(ev.processed_at || "—")}</dd>
                <dt>Category / CAMEO</dt><dd class="cc-mono">${esc(ev.category)} / ${esc(ev.cameo_code || "—")}</dd>
                <dt>Goldstein / Sentiment</dt><dd class="cc-mono">${ev.goldstein_score ?? "—"} / ${ev.sentiment_score ?? "—"}</dd>
                <dt>Primary Territory</dt><dd>${ev.primary_territory ? `${esc(ev.primary_territory.name)} (${esc(ev.primary_territory.iso3)})` : "Unresolved"}</dd>
                <dt>Secondary Territory</dt><dd>${ev.secondary_territory ? `${esc(ev.secondary_territory.name)} (${esc(ev.secondary_territory.iso3)})` : "Unresolved"}</dd>
                <dt>Resolution Audit</dt><dd class="cc-mono">${esc(audit.status || "—")} • ${esc(audit.confidence || "—")} • method: ${esc(audit.method || "—")}</dd>
                <dt>Matched Aliases</dt><dd class="cc-mono">${esc(audit.matched_primary_alias || "—")} / ${esc(audit.matched_secondary_alias || "—")}</dd>
            </dl>
            ${safeUrl ? `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer" class="cc-btn cc-btn-sm">Open Original Source &rarr;</a>` : ""}
        `;
    }

    async function loadRelationships() {
        const reqId = ++state.reqIds.relationships;
        const wrap = document.getElementById("cc-rel-table-wrap");
        const sumEl = document.getElementById("cc-rel-summary");
        const methEl = document.getElementById("cc-rel-methodology");
        if (wrap) wrap.innerHTML = `<span class="cc-muted">Loading bilateral country relationships...</span>`;
        try {
            const params = getFilterParams();
            const res = await fetch(`/api/conflict-corridor/relationships/?${params.toString()}`);
            if (reqId !== state.reqIds.relationships) return;
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const d = await res.json();
            if (reqId !== state.reqIds.relationships) return;
            state.relationshipsLoaded = true;

            const s = d.summary || {};
            if (sumEl) {
                sumEl.textContent = `${s.distinct_bilateral_pairs ?? 0} distinct bilateral pairs • Strict bilateral raw: ${s.strict_bilateral_raw_total ?? 0} • URL-deduplicated: ${s.strict_bilateral_url_deduplicated_total ?? 0} • Excluded self-pairs: ${s.excluded_self_pair_events ?? 0}`;
            }
            if (methEl) methEl.textContent = `${d.methodology_note || ""} ${d.non_state_actors_note || ""}`.trim();

            const rows = d.results || [];
            if (wrap) {
                wrap.innerHTML = rows.length
                    ? `<table class="cc-table"><thead><tr><th>Pair</th><th>Basis</th><th>Raw</th><th>URL-Dedup</th><th>Categories</th><th>Actions</th></tr></thead><tbody>${rows
                          .map((r) => {
                              const cats = Object.entries(r.category_breakdown || {})
                                  .map(([k, v]) => `${k}: ${v}`)
                                  .join(", ");
                              const badge = r.is_tracked_pair
                                  ? `<span class="cc-pill cc-pill-tracked">Tracked Pair</span>`
                                  : `<span class="cc-pill cc-pill-muted">Co-Occurrence</span>`;
                              return `<tr>
                                  <td><strong>${esc(r.pair_code)}</strong><div class="cc-muted">${esc(r.territory_a.name)} &harr; ${esc(r.territory_b.name)}</div></td>
                                  <td>${badge}</td>
                                  <td class="cc-mono">${r.raw_event_count}</td>
                                  <td class="cc-mono">${r.url_deduplicated_count}</td>
                                  <td class="cc-mono">${esc(cats || "—")}</td>
                                  <td>
                                      <button type="button" class="cc-btn cc-btn-sm" data-rel-hist="${esc(r.pair_code)}">History</button>
                                  </td>
                              </tr>`;
                          })
                          .join("")}</tbody></table>`
                    : `<span class="cc-muted">No strict bilateral country interactions match the current filters.</span>`;

                wrap.querySelectorAll("[data-rel-hist]").forEach((btn) => {
                    btn.addEventListener("click", () => {
                        const pairCode = btn.getAttribute("data-rel-hist");
                        if (!pairCode) return;
                        const pairSel = document.getElementById("cc-hist-pair-select");
                        const terrInp = document.getElementById("cc-hist-territory-input");
                        if (pairSel) pairSel.value = pairCode;
                        if (terrInp) terrInp.value = "";
                        activateTab("history");
                        loadHistoricalContext(pairCode, "");
                    });
                });
            }
        } catch (err) {
            if (reqId !== state.reqIds.relationships) return;
            if (wrap) {
                wrap.innerHTML = `<span class="cc-muted">Failed to load country relationships (${esc(err.message)}). <button type="button" class="cc-btn cc-btn-sm" id="cc-rel-retry">Retry</button></span>`;
                document.getElementById("cc-rel-retry")?.addEventListener("click", loadRelationships);
            }
        }
    }

    async function loadHistoricalContext(pairVal = "", territoryVal = "") {
        const reqId = ++state.reqIds.history;
        const container = document.getElementById("cc-hist-content");
        const discEl = document.getElementById("cc-hist-disclaimer");
        if (!container) return;

        const pair = (pairVal || "").trim();
        const terr = (territoryVal || "").trim();
        if (!pair && !terr) {
            container.innerHTML = `<span class="cc-muted">Select a tracked bilateral pair or enter a territory ISO3/name.</span>`;
            return;
        }

        container.innerHTML = `<span class="cc-muted">Loading Track A historical context...</span>`;
        try {
            const p = new URLSearchParams();
            if (terr) p.set("territory", terr);
            else p.set("pair", pair);

            const res = await fetch(`/api/conflict-corridor/historical-context/?${p.toString()}`);
            if (reqId !== state.reqIds.history) return;
            const d = await res.json();
            if (reqId !== state.reqIds.history) return;
            state.historyLoaded = true;

            if (discEl && d.context_disclaimer) discEl.textContent = d.context_disclaimer;

            if (!res.ok || !d.found) {
                container.innerHTML = `<span class="cc-muted">${esc(d.error || "Territory not found.")}</span>`;
                return;
            }

            const ctxCards = (d.contexts || [])
                .map((ctx) => {
                    if (!ctx.has_historical_context) {
                        return `<div class="cc-ctx-box">
                            <h3>${esc(ctx.territory.name)} (${esc(ctx.territory.iso3)})</h3>
                            <p class="cc-muted">${esc(ctx.notice)}</p>
                        </div>`;
                    }
                    const ce = ctx.canonical_entity;
                    const preds = (ctx.lineage?.predecessors || [])
                        .map((x) => `${esc(x.from_name || x.from_id)} [${esc(x.relationship)}${x.year ? `, ${x.year}` : ""}]`)
                        .join("; ");
                    const succs = (ctx.lineage?.successors || [])
                        .map((x) => `${esc(x.to_name || x.to_id)} [${esc(x.relationship)}${x.year ? `, ${x.year}` : ""}]`)
                        .join("; ");
                    const evList = (ctx.historical_events || [])
                        .slice(0, 8)
                        .map(
                            (ev) =>
                                `<li><strong>${ev.start_year ?? "?"}</strong> — ${esc(ev.name)} <span class="cc-pill">${esc(ev.category)}</span> <span class="cc-muted">(${esc(ev.source_reference)})</span></li>`
                        )
                        .join("");

                    return `<div class="cc-ctx-box">
                        <h3>${esc(ctx.territory.name)} (${esc(ctx.territory.iso3)}) &rarr; ${esc(ce.primary_name)}</h3>
                        <dl class="cc-kv">
                            <dt>Canonical ID</dt><dd class="cc-mono">${esc(ce.canonical_id)}</dd>
                            <dt>Classification</dt><dd>${esc(ce.classification)}</dd>
                            <dt>Lifespan</dt><dd class="cc-mono">${ce.start_year ?? "?"} – ${ce.end_year ?? "Present"}</dd>
                            <dt>Verification</dt><dd class="cc-mono">${esc(ce.verification_status)} (${esc(ce.identity_confidence)})</dd>
                            <dt>Predecessors</dt><dd>${preds || "None recorded"}</dd>
                            <dt>Successors</dt><dd>${succs || "None recorded"}</dd>
                        </dl>
                        <div class="cc-kpi-label">Curated Historical Events (${(ctx.historical_events || []).length})</div>
                        ${evList ? `<ul class="cc-list">${evList}</ul>` : `<p class="cc-muted">No curated Track A events linked.</p>`}
                    </div>`;
                })
                .join("");

            const shared = d.shared_historical_events || [];
            const sharedHtml = shared.length
                ? `<div class="cc-ctx-box" style="margin-top:0.75rem;">
                    <h3>Shared Documented Historical Events (${shared.length})</h3>
                    <ul class="cc-list">${shared
                        .map(
                            (ev) =>
                                `<li><strong>${ev.start_year ?? "?"}</strong> — ${esc(ev.name)} <span class="cc-pill">${esc(ev.category)}</span> <span class="cc-muted">(${esc(ev.source_reference)})</span></li>`
                        )
                        .join("")}</ul>
                </div>`
                : "";

            container.innerHTML = `<div class="cc-ctx-grid">${ctxCards}</div>${sharedHtml}`;
        } catch (err) {
            if (reqId !== state.reqIds.history) return;
            container.innerHTML = `<span class="cc-muted">Failed to load historical context (${esc(err.message)}). <button type="button" class="cc-btn cc-btn-sm" id="cc-hist-retry">Retry</button></span>`;
            document.getElementById("cc-hist-retry")?.addEventListener("click", () => loadHistoricalContext(pair, terr));
        }
    }

    async function loadDataQuality() {
        const reqId = ++state.reqIds.quality;
        const el = document.getElementById("cc-dq-content");
        if (!el) return;
        el.innerHTML = `<span class="cc-muted">Loading live data quality &amp; Track B gate status...</span>`;
        try {
            const res = await fetch("/api/conflict-corridor/data-quality/?days=30");
            if (reqId !== state.reqIds.quality) return;
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const d = await res.json();
            if (reqId !== state.reqIds.quality) return;
            state.qualityLoaded = true;

            const cs = d.corpus_summary || {};
            const tc = d.temporal_coverage || {};
            const tb = d.track_b_gate || {};
            const audits = d.attribution_audit_breakdown || [];
            const pairs = tb.pair_eligibility || [];

            el.innerHTML = `
                <div class="cc-kpi-grid">
                    <div class="cc-kpi-card"><span class="cc-kpi-label">Raw / Processed</span><strong class="cc-kpi-val cc-mono">${cs.raw_events_total ?? 0} / ${cs.processed_events_total ?? 0}</strong></div>
                    <div class="cc-kpi-card"><span class="cc-kpi-label">Duplicate URL / Title Groups</span><strong class="cc-kpi-val cc-mono">${cs.duplicate_url_groups ?? 0} / ${cs.duplicate_title_groups ?? 0}</strong></div>
                    <div class="cc-kpi-card"><span class="cc-kpi-label">UTC Day Streak / Missing (30d)</span><strong class="cc-kpi-val cc-mono">${tc.consecutive_day_streak ?? 0}d / ${tc.missing_dates_count ?? 0}d</strong></div>
                    <div class="cc-kpi-card"><span class="cc-kpi-label">Track B Forecast Gate</span><strong class="cc-kpi-val cc-mono">${esc(String(tb.production_status || "insufficient_data").toUpperCase())}</strong></div>
                </div>
                <div class="cc-hist-disclaimer">${esc(tb.disclosure || "Forecasting remains gated until 30-day coverage is met.")}</div>
                <div class="cc-two-col">
                    <div>
                        <h3 class="cc-card-title" style="margin-bottom:0.4rem;">Territory Attribution Audit</h3>
                        <table class="cc-table"><thead><tr><th>Status</th><th>Confidence</th><th>Count</th></tr></thead><tbody>${audits
                            .map((a) => `<tr><td class="cc-mono">${esc(a.status)}</td><td class="cc-mono">${esc(a.confidence)}</td><td class="cc-mono">${a.count}</td></tr>`)
                            .join("")}</tbody></table>
                    </div>
                    <div>
                        <h3 class="cc-card-title" style="margin-bottom:0.4rem;">Tracked Pair Eligibility (30d / 20ev Gate)</h3>
                        <table class="cc-table"><thead><tr><th>Pair</th><th>Days</th><th>Events</th><th>Status</th></tr></thead><tbody>${pairs
                            .map(
                                (p) =>
                                    `<tr><td class="cc-mono">${esc(p.pair)}</td><td class="cc-mono">${p.distinct_observation_days}</td><td class="cc-mono">${p.resolved_event_count}</td><td><span class="cc-pill cc-pill-warn">${esc(p.status)}</span></td></tr>`
                            )
                            .join("")}</tbody></table>
                    </div>
                </div>
                <h3 class="cc-card-title" style="margin:0.85rem 0 0.35rem;">Epistemic &amp; Architectural Safeguards</h3>
                <ul class="cc-list">${(d.epistemic_notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
            `;
        } catch (err) {
            if (reqId !== state.reqIds.quality) return;
            el.innerHTML = `<span class="cc-muted">Failed to load data quality diagnostics (${esc(err.message)}). <button type="button" class="cc-btn cc-btn-sm" id="cc-dq-retry">Retry</button></span>`;
            document.getElementById("cc-dq-retry")?.addEventListener("click", loadDataQuality);
        }
    }

    function activateTab(tabName) {
        state.activeTab = tabName;
        const tabs = Array.from(document.querySelectorAll("[data-cc-tab]"));
        const panels = Array.from(document.querySelectorAll(".cc-panel"));
        tabs.forEach((t) => {
            const act = t.getAttribute("data-cc-tab") === tabName;
            t.classList.toggle("active", act);
            t.setAttribute("aria-selected", String(act));
            t.setAttribute("tabindex", act ? "0" : "-1");
        });
        panels.forEach((p) => {
            p.hidden = p.id !== `cc-panel-${tabName}`;
        });

        if (tabName === "events" && !state.eventsLoaded) loadEvents(1);
        if (tabName === "relationships" && !state.relationshipsLoaded) loadRelationships();
        if (tabName === "history" && !state.historyLoaded) {
            const pairVal = document.getElementById("cc-hist-pair-select")?.value || "IND-PAK";
            const terrVal = document.getElementById("cc-hist-territory-input")?.value || "";
            loadHistoricalContext(pairVal, terrVal);
        }
        if (tabName === "quality" && !state.qualityLoaded) loadDataQuality();
    }

    function reloadActiveAndInvalidate() {
        state.eventsLoaded = false;
        state.relationshipsLoaded = false;
        loadOverview();
        if (state.activeTab === "events") loadEvents(1);
        if (state.activeTab === "relationships") loadRelationships();
    }

    // Bind tab clicks & keyboard navigation
    const tabs = Array.from(document.querySelectorAll("[data-cc-tab]"));
    tabs.forEach((tab, idx) => {
        tab.addEventListener("click", () => activateTab(tab.getAttribute("data-cc-tab")));
        tab.addEventListener("keydown", (e) => {
            let nextIdx = null;
            if (e.key === "ArrowDown" || e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
            else if (e.key === "ArrowUp" || e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
            else if (e.key === "Home") nextIdx = 0;
            else if (e.key === "End") nextIdx = tabs.length - 1;
            if (nextIdx !== null) {
                e.preventDefault();
                const nt = tabs[nextIdx];
                activateTab(nt.getAttribute("data-cc-tab"));
                nt.focus();
            }
        });
    });

    // Global filter form
    document.getElementById("cc-filter-form")?.addEventListener("submit", (e) => {
        e.preventDefault();
        reloadActiveAndInvalidate();
    });
    document.getElementById("cc-reset-btn")?.addEventListener("click", () => {
        ["cc-filter-q", "cc-filter-territory", "cc-filter-pair", "cc-filter-category", "cc-filter-source", "cc-filter-start", "cc-filter-end"].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = "";
        });
        reloadActiveAndInvalidate();
    });

    // Daily chart toggle
    document.getElementById("cc-series-pub-btn")?.addEventListener("click", () => {
        state.seriesMode = "published";
        document.getElementById("cc-series-pub-btn")?.classList.add("active");
        document.getElementById("cc-series-ing-btn")?.classList.remove("active");
        if (state.overviewData) renderDailyChart(state.overviewData.daily_series_published);
    });
    document.getElementById("cc-series-ing-btn")?.addEventListener("click", () => {
        state.seriesMode = "ingested";
        document.getElementById("cc-series-ing-btn")?.classList.add("active");
        document.getElementById("cc-series-pub-btn")?.classList.remove("active");
        if (state.overviewData) renderDailyChart(state.overviewData.daily_series_ingested);
    });

    // Event intelligence controls
    document.getElementById("cc-events-dedupe")?.addEventListener("change", () => loadEvents(1));
    document.getElementById("cc-events-datefield")?.addEventListener("change", () => loadEvents(1));
    document.getElementById("cc-ev-prev")?.addEventListener("click", () => {
        if (state.eventsPage > 1) loadEvents(state.eventsPage - 1);
    });
    document.getElementById("cc-ev-next")?.addEventListener("click", () => loadEvents(state.eventsPage + 1));
    document.getElementById("cc-drawer-close")?.addEventListener("click", () => {
        const d = document.getElementById("cc-event-drawer");
        if (d) d.hidden = true;
    });

    // Historical context form
    document.getElementById("cc-hist-form")?.addEventListener("submit", (e) => {
        e.preventDefault();
        const pairVal = document.getElementById("cc-hist-pair-select")?.value || "";
        const terrVal = document.getElementById("cc-hist-territory-input")?.value || "";
        loadHistoricalContext(pairVal, terrVal);
    });

    // Data quality refresh
    document.getElementById("cc-dq-refresh")?.addEventListener("click", loadDataQuality);

    // Initial load: Overview only (other 4 tabs lazy-loaded!)
    loadOverview();
});
