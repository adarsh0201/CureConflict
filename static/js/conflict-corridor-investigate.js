/* Conflict Corridor — Simplified AI Conflict Investigation Agent & Interactive Relationship Map */
(function () {
    "use strict";

    const API_BASE = "/api/conflict-corridor/investigations";
    const STORAGE_PREFIX = "cc_graph_layout_v2:";
    const MAX_STARTING_COUNTRIES = 10;

    const TERMINAL_STATUSES = new Set([
        "COMPLETED",
        "COMPLETED_WITH_WARNINGS",
        "INSUFFICIENT_EVIDENCE",
        "SOURCE_LIMIT_REACHED",
        "ITERATION_LIMIT_REACHED",
        "EXTERNAL_RESEARCH_UNAVAILABLE",
        "FAILED",
        "CANCELLED",
    ]);

    const STATUS_LABELS = {
        DRAFT: "Draft",
        QUEUED: "Waiting",
        PLANNING: "Planning research tasks",
        RESEARCHING: "Collecting information",
        ANALYZING_EVIDENCE: "Analyzing evidence & claims",
        DISCOVERING_ACTORS: "Identifying countries and actors",
        VALIDATING_EVIDENCE: "Checking evidence",
        VERIFYING_RELATIONSHIPS: "Verifying relationships",
        IDENTIFYING_CONTRADICTIONS: "Checking competing accounts",
        GAP_ANALYSIS: "Identifying evidence gaps",
        FOLLOW_UP_RESEARCH: "Running follow-up checks",
        BUILDING_GRAPH: "Building relationship map",
        GENERATING_REPORT: "Preparing conflict report",
        COMPLETED: "Completed",
        COMPLETED_WITH_WARNINGS: "Completed with warnings",
        INSUFFICIENT_EVIDENCE: "Insufficient evidence",
        SOURCE_LIMIT_REACHED: "Source limit reached",
        ITERATION_LIMIT_REACHED: "Iteration limit reached",
        EXTERNAL_RESEARCH_UNAVAILABLE: "External research unavailable",
        FAILED: "Failed",
        CANCELLED: "Cancelled",
    };

    const VALIDATION_LABELS = {
        CONFIRMED: "Supported by evidence",
        CANDIDATE: "Needs further confirmation",
        AMBIGUOUS: "Unclear in sources",
        REJECTED: "Not supported",
        CORROBORATED: "Supported by multiple sources",
        SUPPORTED: "Supported by single source",
        DISPUTED: "Sources disagree",
        INSUFFICIENT_EVIDENCE: "Not enough evidence",
        PENDING: "Pending check",
    };

    const CONFIDENCE_LABELS = {
        HIGH: "Strong",
        MODERATE: "Moderate",
        LOW: "Limited",
        DISPUTED: "Sources disagree",
        UNKNOWN: "Unclear",
    };

    const ACTOR_CATEGORY_META = {
        COUNTRY: { label: "Country", color: "#0284c7" },
        TERRITORY: { label: "Territory", color: "#0891b2" },
        ALLIANCE: { label: "Alliance", color: "#4338ca" },
        IGO: { label: "International organization", color: "#4338ca" },
        MILITARY_ORG: { label: "Military organization", color: "#b91c1c" },
        ARMED_GROUP: { label: "Armed group", color: "#991b1b" },
        GOVERNMENT: { label: "Government institution", color: "#b45309" },
        POLITICAL_ORG: { label: "Political organization", color: "#d97706" },
        PUBLIC_PERSON: { label: "Public figure", color: "#7e22ce" },
        COMPANY: { label: "Organization / Company", color: "#475569" },
        OTHER: { label: "Other involved group", color: "#64748b" },
    };

    const REL_CATEGORY_MAP = {
        FOUGHT_AGAINST: { cat: "Military conflict", label: "Fought against", color: "#dc2626", dash: "" },
        OCCUPIED_OR_CONTESTED: { cat: "Military conflict", label: "Contested / occupied", color: "#dc2626", dash: "8,3" },
        DISPUTED_TERRITORY_WITH: { cat: "Military conflict", label: "Territorial dispute", color: "#dc2626", dash: "6,3" },
        PROVIDED_MILITARY_SUPPORT_TO: { cat: "Military support", label: "Military support", color: "#ea580c", dash: "7,3,2,3" },
        SANCTIONED: { cat: "Sanctions and restrictions", label: "Sanctions / restrictions", color: "#d97706", dash: "5,4" },
        PROVIDED_FINANCIAL_SUPPORT_TO: { cat: "Trade and economic relations", label: "Financial support", color: "#059669", dash: "" },
        NEGOTIATED_WITH: { cat: "Mediation and negotiations", label: "Negotiated with", color: "#0f766e", dash: "" },
        MEDIATED_FOR: { cat: "Mediation and negotiations", label: "Mediated for", color: "#0f766e", dash: "4,3" },
        PROVIDED_DIPLOMATIC_SUPPORT_TO: { cat: "Diplomatic relations", label: "Diplomatic support", color: "#2563eb", dash: "" },
        CONDEMNED: { cat: "Diplomatic relations", label: "Condemned", color: "#2563eb", dash: "6,4" },
        ALLIED_WITH: { cat: "Alliances and cooperation", label: "Allied with", color: "#4338ca", dash: "" },
        COOPERATED_WITH: { cat: "Alliances and cooperation", label: "Cooperated with", color: "#4338ca", dash: "4,3" },
        MEMBER_OF: { cat: "Alliances and cooperation", label: "Member of", color: "#4338ca", dash: "2,3" },
        LINKED_HISTORICALLY_TO: { cat: "Historical connections", label: "Historical connection", color: "#64748b", dash: "2,4" },
    };

    const TOOLTIPS = {
        evidence_strength:
            "An indication of how strongly the available sources support this finding. It is not a statistical probability.",
        disputed:
            "Available sources disagree about this relationship or claim.",
        co_occurrence:
            "Two countries or groups appeared together in the same report. This does not necessarily mean they have a direct relationship.",
        historical:
            "A connection based on documented historical information. It does not prove that history caused the current conflict.",
        neo4j:
            "A database used to store and explore connections between countries, people, organizations, and events.",
    };

    const REPORT_GROUPS = [
        { title: "1. Conflict Overview", keys: ["1_executive_summary", "2_conflict_scope_and_methodology"], tag: "Overview" },
        { title: "2. Countries and Involved Groups", keys: ["3_starting_countries_profile", "4_discovered_actors_and_entities"], tag: "Directly documented & discovered" },
        { title: "3. Connections and External Involvement", keys: ["5_relationship_network_analysis"], tag: "Source-reported claims" },
        { title: "4. Background and Timeline", keys: ["6_chronological_timeline"], tag: "Chronological record" },
        { title: "5. Military, Diplomatic, and Economic Developments", keys: ["9_military_and_security_dynamics", "8_diplomatic_and_international_response", "10_economic_and_strategic_dimensions"], tag: "Source-reported claims" },
        { title: "6. Competing Claims and Disagreements", keys: ["11_contradictions_and_disputed_claims"], tag: "Sources disagree" },
        { title: "7. Historical Context", keys: ["7_historical_context_and_lineage"], tag: "Historical background" },
        { title: "8. Evidence Assessment & Key Findings", keys: ["12_evidence_and_source_assessment", "13_confidence_assessment"], tag: "Evidence assessment" },
        { title: "9. Uncertainties, Limitations & Analytical Framing", keys: ["14_knowledge_gaps_and_limitations", "15_conceptual_game_theory_lens"], tag: "Analytical interpretation" },
        { title: "10. Sources and References", keys: ["16_source_bibliography"], tag: "Where this information came from" },
    ];

    const state = {
        territories: [],
        selectedCountries: [],
        investigations: [],
        activeId: null,
        activeDetail: null,
        graphData: null,
        layoutMode: "force",
        nodePositions: {}, // { [nodeId]: { x, y } }
        visibleNodes: [],
        visibleEdges: [],
        selectedNodeId: null,
        selectedEdgeId: null,
        viewMode: "map", // "map" | "table"
        viewBox: { x: -460, y: -300, w: 920, h: 600 },
        pollTimer: null,
        drag: null, // { type: "node"|"pan", nodeId, startClientX, startClientY, startX, startY, moved }
    };

    const $ = (id) => document.getElementById(id);

    function esc(str) {
        return String(str == null ? "" : str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function tipBtn(key, ariaLabel) {
        const text = TOOLTIPS[key];
        if (!text) return "";
        return `<button type="button" class="cci-tip-btn" data-tip="${esc(text)}" aria-label="${esc(ariaLabel || "Explanation")}">?</button>`;
    }

    function friendlyStatus(code) {
        return STATUS_LABELS[code] || code || "Unknown";
    }

    function friendlyValidation(code) {
        return VALIDATION_LABELS[code] || code || "Unclear";
    }

    function friendlyConfidence(code) {
        return CONFIDENCE_LABELS[code] || code || "Unclear";
    }

    function getEdgeStyle(edge) {
        if (edge.is_disputed) {
            return {
                cat: "Disputed relationships",
                label: (REL_CATEGORY_MAP[edge.relationship_type] || {}).label || edge.relationship_type.replace(/_/g, " "),
                color: "#dc2626",
                dash: "6,4",
            };
        }
        return (
            REL_CATEGORY_MAP[edge.relationship_type] || {
                cat: "Alliances and cooperation",
                label: edge.relationship_type.replace(/_/g, " "),
                color: "#64748b",
                dash: "",
            }
        );
    }

    function formatShortDate(iso) {
        if (!iso) return "";
        try {
            const d = new Date(iso);
            return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
        } catch (_) {
            return String(iso).slice(0, 10);
        }
    }

    function getCsrfToken() {
        const inp = document.querySelector("input[name='csrfmiddlewaretoken']");
        if (inp && inp.value) return inp.value;
        const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : "";
    }

    async function apiJson(url, options = {}) {
        const headers = Object.assign({ Accept: "application/json" }, options.headers || {});
        if (options.method && options.method !== "GET") {
            headers["Content-Type"] = "application/json";
            headers["X-CSRFToken"] = getCsrfToken();
        }
        const resp = await fetch(url, Object.assign({}, options, { headers }));
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
        return data;
    }

    /* ---------------- Persistence (Browser-Side per Investigation) ---------------- */
    function loadSavedLayout(invId) {
        try {
            const raw = localStorage.getItem(STORAGE_PREFIX + invId);
            if (!raw) return null;
            const parsed = JSON.parse(raw);
            return parsed && typeof parsed === "object" ? parsed : null;
        } catch (_) {
            return null;
        }
    }

    function saveLayout(invId) {
        if (!invId) return;
        try {
            localStorage.setItem(
                STORAGE_PREFIX + invId,
                JSON.stringify({
                    layout: state.layoutMode,
                    positions: state.nodePositions,
                })
            );
        } catch (_) {
            // Ignore quota errors gracefully
        }
    }

    function clearSavedLayout(invId) {
        if (!invId) return;
        try {
            localStorage.removeItem(STORAGE_PREFIX + invId);
        } catch (_) {}
    }

    /* ---------------- Territory Autocomplete Picker ---------------- */
    async function loadTerritories() {
        try {
            const data = await apiJson(`${API_BASE}/territories/`);
            state.territories = data.territories || [];
        } catch (err) {
            console.error("Could not load countries:", err);
        }
    }

    function renderSelectedCountries() {
        const wrap = $("cci-selected-countries");
        const hint = $("cci-country-hint");
        if (!wrap) return;
        wrap.innerHTML = state.selectedCountries
            .map(
                (c) =>
                    `<span class="cci-chip" data-iso3="${esc(c.iso3)}">${esc(c.name)} <button type="button" aria-label="Remove ${esc(c.name)}" data-remove-iso3="${esc(c.iso3)}">&times;</button></span>`
            )
            .join("");
        if (hint) {
            const n = state.selectedCountries.length;
            if (n < 2) {
                hint.textContent = `Add at least ${2 - n} more starting ${2 - n === 1 ? "country" : "countries"} to begin.`;
            } else if (n >= MAX_STARTING_COUNTRIES) {
                hint.textContent = `Maximum of ${MAX_STARTING_COUNTRIES} starting countries reached.`;
            } else {
                hint.textContent = `${n} starting countries selected. You can add more or click Start Investigation.`;
            }
        }
    }

    function addCountry(terr) {
        if (state.selectedCountries.length >= MAX_STARTING_COUNTRIES) return;
        if (state.selectedCountries.some((c) => c.iso3 === terr.iso3)) return;
        state.selectedCountries.push({ iso3: terr.iso3, name: terr.name });
        renderSelectedCountries();
        const search = $("cci-country-search");
        if (search) {
            search.value = "";
            search.focus();
        }
        const dd = $("cci-country-dropdown");
        if (dd) dd.hidden = true;
    }

    function renderCountryDropdown(query) {
        const dd = $("cci-country-dropdown");
        if (!dd) return;
        const q = (query || "").trim().toLowerCase();
        if (!q) {
            dd.hidden = true;
            return;
        }
        const matches = state.territories
            .filter(
                (t) =>
                    !state.selectedCountries.some((s) => s.iso3 === t.iso3) &&
                    (t.name.toLowerCase().includes(q) ||
                        t.iso3.toLowerCase().includes(q) ||
                        (t.iso2 || "").toLowerCase() === q)
            )
            .slice(0, 10);

        if (!matches.length) {
            dd.innerHTML = `<div class="cci-country-opt cci-muted">No matching countries found</div>`;
            dd.hidden = false;
            return;
        }
        dd.innerHTML = matches
            .map(
                (t) =>
                    `<button type="button" role="option" class="cci-country-opt" data-pick-iso3="${esc(t.iso3)}"><span>${esc(t.name)}</span><span class="cci-mono cci-muted">${esc(t.iso3)}</span></button>`
            )
            .join("");
        dd.hidden = false;
    }

    /* ---------------- Saved Investigations ---------------- */
    async function loadSavedInvestigations(selectFirstIfNone = false) {
        const listEl = $("cci-saved-list");
        const cntEl = $("cci-saved-count");
        try {
            const data = await apiJson(`${API_BASE}/`);
            state.investigations = data.investigations || [];
            if (cntEl) cntEl.textContent = String(state.investigations.length);
            if (!state.investigations.length) {
                listEl.innerHTML = `<p class="cci-muted">No saved investigations yet. Select countries above to start your first one.</p>`;
                return;
            }
            listEl.innerHTML = state.investigations
                .map((inv) => {
                    const active = inv.investigation_id === state.activeId ? " active" : "";
                    const countries = (inv.starting_countries || []).map((c) => c.name).join(", ");
                    return `<button type="button" class="cci-saved-item${active}" data-open-inv="${esc(inv.investigation_id)}">
                        <div class="cci-saved-title">${esc(inv.title)}</div>
                        <div class="cci-saved-meta">
                            <span>${esc(countries)}</span>
                            <span>${esc(formatShortDate(inv.created_at))}</span>
                            <span><strong>${esc(friendlyStatus(inv.status))}</strong></span>
                        </div>
                    </button>`;
                })
                .join("");

            if (selectFirstIfNone && !state.activeId && state.investigations.length) {
                openInvestigation(state.investigations[0].investigation_id);
            }
        } catch (err) {
            listEl.innerHTML = `<p class="cci-form-error">Could not load saved investigations: ${esc(err.message)}</p>`;
        }
    }

    /* ---------------- Create / Open / Poll ---------------- */
    async function handleCreateSubmit(ev) {
        ev.preventDefault();
        const errBox = $("cci-form-error");
        errBox.hidden = true;

        if (state.selectedCountries.length < 2) {
            errBox.textContent = "Please add at least 2 starting countries before starting an investigation.";
            errBox.hidden = false;
            return;
        }

        let title = ($("cci-title-input").value || "").trim();
        if (!title) {
            title = state.selectedCountries.slice(0, 3).map((c) => c.name).join(" – ") + " Conflict";
        }

        const btn = $("cci-submit-btn");
        btn.disabled = true;
        btn.textContent = "Starting...";
        try {
            const payload = {
                title,
                starting_countries: state.selectedCountries.map((c) => c.iso3),
                research_question: ($("cci-question-input").value || "").trim(),
                depth: $("cci-depth-select").value,
                historical_emphasis: $("cci-historical-check").checked,
                start_date: $("cci-start-date").value || null,
                end_date: $("cci-end-date").value || null,
            };
            const created = await apiJson(`${API_BASE}/`, {
                method: "POST",
                body: JSON.stringify(payload),
            });
            await loadSavedInvestigations(false);
            await openInvestigation(created.investigation_id);
            $("cci-saved-drawer").hidden = true;
            $("cci-toggle-saved-btn").setAttribute("aria-expanded", "false");
        } catch (err) {
            errBox.textContent = err.message;
            errBox.hidden = false;
        } finally {
            btn.disabled = false;
            btn.textContent = "Start Investigation";
        }
    }

    function stopPolling() {
        if (state.pollTimer) {
            clearTimeout(state.pollTimer);
            state.pollTimer = null;
        }
    }

    async function openInvestigation(invId) {
        stopPolling();
        closeDrawer();
        state.activeId = invId;
        state.selectedNodeId = null;
        state.selectedEdgeId = null;
        state.graphData = null;
        state.nodePositions = {};
        const svg = $("cci-graph-svg");
        if (svg) svg.innerHTML = "";

        $("cci-empty-state").hidden = true;
        $("cci-active-view").hidden = false;

        document.querySelectorAll(".cci-saved-item").forEach((el) => {
            el.classList.toggle("active", el.dataset.openInv === invId);
        });

        switchTab(window.location.hash === "#review" ? "review" : "graph");
        await refreshActiveInvestigation();
    }

    async function refreshActiveInvestigation() {
        if (!state.activeId) return;
        try {
            const detail = await apiJson(`${API_BASE}/${encodeURIComponent(state.activeId)}/`);
            state.activeDetail = detail;
            renderStatusBanner(detail);

            if (!TERMINAL_STATUSES.has(detail.status)) {
                state.pollTimer = setTimeout(refreshActiveInvestigation, 1800);
            } else {
                stopPolling();
                await Promise.all([
                    loadGraph(detail.investigation_id),
                    loadReport(detail.investigation_id),
                    loadTimeline(detail.investigation_id, ""),
                    loadEvidence(detail.investigation_id),
                    loadResearchActivity(detail.investigation_id),
                    loadReviewWorkspace(detail.investigation_id),
                    loadFollowUps(detail.investigation_id),
                    loadSavedInvestigations(false),
                ]);
            }
        } catch (err) {
            console.error("Failed to refresh investigation:", err);
        }
    }

    function renderStatusBanner(d) {
        $("cci-active-title").textContent = d.title;
        $("cci-active-date").textContent = formatShortDate(d.created_at);

        const pill = $("cci-active-status");
        pill.textContent = friendlyStatus(d.status);
        pill.className = "cci-badge cci-status-pill";
        if (d.status === "COMPLETED") pill.classList.add("completed");
        else if (d.status === "COMPLETED_WITH_WARNINGS") pill.classList.add("warn");
        else if (d.status === "FAILED" || d.status === "CANCELLED") pill.classList.add("failed");
        else pill.classList.add("running");

        const graphBadge = $("cci-graph-backend-badge");
        if (d.neo4j_synced) {
            graphBadge.innerHTML = `Relationship map powered by Neo4j ${tipBtn("neo4j", "What is Neo4j?")}`;
        } else if (TERMINAL_STATUSES.has(d.status)) {
            graphBadge.innerHTML = `Fallback mode: loaded from database (Neo4j unavailable) ${tipBtn("neo4j", "What is Neo4j?")}`;
        } else {
            graphBadge.textContent = "";
        }

        $("cci-cancel-btn").hidden = TERMINAL_STATUSES.has(d.status);

        const cWrap = $("cci-active-countries");
        const startChips = (d.starting_countries || []).map(
            (c) => `<span class="cci-badge">Starting country: ${esc(c.name)}</span>`
        );
        const discChips = (d.discovered_countries || [])
            .slice(0, 6)
            .map(
                (c) =>
                    `<span class="cci-badge">Discovered: ${esc(c.name)} (${esc(friendlyValidation(c.validation_status))})</span>`
            );
        cWrap.innerHTML = startChips.concat(discChips).join("");

        // Real 6-stage progress stepper
        const visited = new Set((d.stage_history || []).map((s) => s.stage));
        const isDone = d.status === "COMPLETED" || d.status === "COMPLETED_WITH_WARNINGS";
        document.querySelectorAll("#cci-stage-tracker li").forEach((li) => {
            const st = li.dataset.stage;
            li.classList.remove("done", "active");
            if (isDone || (visited.has(st) && d.current_stage !== st)) {
                li.classList.add("done");
            } else if (d.current_stage === st) {
                li.classList.add("active");
            }
        });

        // Honest notices (deterministic engine / Neo4j fallback / errors)
        const wBox = $("cci-warnings-box");
        const notices = [];
        if (d.error_message) notices.push(`<strong>Error:</strong> ${esc(d.error_message)}`);
        (d.warnings || []).forEach((w) => notices.push(esc(w)));
        if (TERMINAL_STATUSES.has(d.status) && !d.neo4j_synced) {
            notices.push(
                "Live Neo4j graph storage was unavailable during this run; the relationship map is displayed using the verified PostgreSQL fallback."
            );
        }
        if (notices.length) {
            wBox.innerHTML = `<strong>Transparency Notes</strong><ul>${notices.map((n) => `<li>${n}</li>`).join("")}</ul>`;
            wBox.hidden = false;
        } else {
            wBox.hidden = true;
        }

        const c = d.counts || {};
        $("cci-kpis").innerHTML = `
            <span><strong>${esc(c.unique_sources || 0)}</strong> unique sources (${esc(c.sources || 0)} total)</span>
            <span><strong>${esc(c.actors || 0)}</strong> countries &amp; groups</span>
            <span><strong>${esc(c.relationships || 0)}</strong> documented connections</span>
            <span><strong>${esc(c.findings || 0)}</strong> findings ${tipBtn("evidence_strength", "About evidence strength")}</span>
        `;
    }

    /* ---------------- Graph Layout Algorithms ---------------- */
    function hashSeed(str) {
        let h = 2166136261;
        for (let i = 0; i < str.length; i++) {
            h ^= str.charCodeAt(i);
            h = Math.imul(h, 16777619);
        }
        return (h >>> 0) / 4294967295;
    }

    function computeCircularLayout(nodes) {
        const pos = {};
        const n = nodes.length || 1;
        const radius = Math.max(180, Math.min(380, n * 34));
        const ordered = [...nodes].sort((a, b) => {
            if (a.origin !== b.origin) return a.origin === "USER_PROVIDED" ? -1 : 1;
            return (b.evidence_count || 0) - (a.evidence_count || 0);
        });
        ordered.forEach((node, idx) => {
            const angle = -Math.PI / 2 + (2 * Math.PI * idx) / n;
            pos[node.id] = {
                x: Math.round(Math.cos(angle) * radius),
                y: Math.round(Math.sin(angle) * radius * 0.8),
            };
        });
        return pos;
    }

    function computeGroupedLayout(nodes) {
        const groups = [[], [], [], []];
        nodes.forEach((n) => {
            if (n.origin === "USER_PROVIDED") groups[0].push(n);
            else if (n.actor_type === "COUNTRY" || n.actor_type === "TERRITORY") groups[1].push(n);
            else if (["IGO", "ALLIANCE", "GOVERNMENT", "POLITICAL_ORG"].includes(n.actor_type)) groups[2].push(n);
            else groups[3].push(n);
        });
        const nonEmpty = groups.filter((g) => g.length > 0);
        const colSpacing = 240;
        const startX = -((nonEmpty.length - 1) * colSpacing) / 2;
        const pos = {};
        nonEmpty.forEach((col, cIdx) => {
            const x = Math.round(startX + cIdx * colSpacing);
            const rowSpacing = Math.max(95, Math.min(130, 520 / Math.max(col.length, 1)));
            const startY = -((col.length - 1) * rowSpacing) / 2;
            col.forEach((n, rIdx) => {
                pos[n.id] = { x, y: Math.round(startY + rIdx * rowSpacing) };
            });
        });
        return pos;
    }

    function computeForceLayout(nodes, edges) {
        const pos = {};
        const vel = {};
        const n = nodes.length;
        if (!n) return pos;

        // Seed positions deterministically (starting countries near center, others on spaced ring)
        const userNodes = nodes.filter((x) => x.origin === "USER_PROVIDED");
        const otherNodes = nodes.filter((x) => x.origin !== "USER_PROVIDED");

        userNodes.forEach((node, i) => {
            const angle = (2 * Math.PI * i) / Math.max(userNodes.length, 1);
            const r = userNodes.length <= 2 ? 130 : 145;
            pos[node.id] = { x: Math.cos(angle) * r, y: Math.sin(angle) * r * 0.65 };
            vel[node.id] = { vx: 0, vy: 0 };
        });

        const outerR = Math.max(230, Math.min(370, otherNodes.length * 30));
        otherNodes.forEach((node, i) => {
            const angle = (2 * Math.PI * i) / Math.max(otherNodes.length, 1) + hashSeed(node.id) * 0.25;
            pos[node.id] = { x: Math.cos(angle) * outerR, y: Math.sin(angle) * outerR * 0.78 };
            vel[node.id] = { vx: 0, vy: 0 };
        });

        const minSep = 120;
        const idealLen = 195;

        for (let iter = 0; iter < 110; iter++) {
            // Pairwise repulsion + strict collision separation
            for (let i = 0; i < n; i++) {
                for (let j = i + 1; j < n; j++) {
                    const a = nodes[i].id;
                    const b = nodes[j].id;
                    let dx = pos[b].x - pos[a].x;
                    let dy = pos[b].y - pos[a].y;
                    let dist = Math.hypot(dx, dy);
                    if (dist < 1) {
                        dx = 1;
                        dy = 0.5;
                        dist = 1.12;
                    }
                    const repulse = 11500 / (dist * dist);
                    const ux = dx / dist;
                    const uy = dy / dist;
                    vel[a].vx -= ux * repulse;
                    vel[a].vy -= uy * repulse;
                    vel[b].vx += ux * repulse;
                    vel[b].vy += uy * repulse;

                    if (dist < minSep) {
                        const push = (minSep - dist) * 0.35;
                        vel[a].vx -= ux * push;
                        vel[a].vy -= uy * push;
                        vel[b].vx += ux * push;
                        vel[b].vy += uy * push;
                    }
                }
            }

            // Spring attraction along edges
            edges.forEach((e) => {
                const pa = pos[e.source];
                const pb = pos[e.target];
                if (!pa || !pb) return;
                const dx = pb.x - pa.x;
                const dy = pb.y - pa.y;
                const dist = Math.hypot(dx, dy) || 1;
                const force = (dist - idealLen) * 0.028;
                const ux = dx / dist;
                const uy = dy / dist;
                vel[e.source].vx += ux * force;
                vel[e.source].vy += uy * force;
                vel[e.target].vx -= ux * force;
                vel[e.target].vy -= uy * force;
            });

            // Gentle center gravity + damping + bounds
            nodes.forEach((node) => {
                const p = pos[node.id];
                const v = vel[node.id];
                const grav = node.origin === "USER_PROVIDED" ? 0.02 : 0.008;
                v.vx = (v.vx - p.x * grav) * 0.72;
                v.vy = (v.vy - p.y * grav) * 0.72;
                p.x = Math.max(-460, Math.min(460, p.x + Math.max(-18, Math.min(18, v.vx))));
                p.y = Math.max(-290, Math.min(290, p.y + Math.max(-18, Math.min(18, v.vy))));
            });
        }

        nodes.forEach((node) => {
            pos[node.id] = { x: Math.round(pos[node.id].x), y: Math.round(pos[node.id].y) };
        });
        return pos;
    }

    function ensurePositions(nodes, edges, forceRecompute = false) {
        const saved = !forceRecompute ? loadSavedLayout(state.activeId) : null;
        if (saved && saved.layout && !forceRecompute) {
            state.layoutMode = saved.layout;
            const sel = $("cci-graph-layout");
            if (sel) sel.value = saved.layout;
        }

        let computed;
        if (state.layoutMode === "circular") computed = computeCircularLayout(nodes);
        else if (state.layoutMode === "grouped") computed = computeGroupedLayout(nodes);
        else computed = computeForceLayout(nodes, edges);

        const merged = {};
        nodes.forEach((n) => {
            if (!forceRecompute && state.nodePositions[n.id]) {
                merged[n.id] = state.nodePositions[n.id];
            } else if (!forceRecompute && saved && saved.positions && saved.positions[n.id]) {
                merged[n.id] = saved.positions[n.id];
            } else {
                merged[n.id] = computed[n.id];
            }
        });
        state.nodePositions = merged;
    }

    /* ---------------- Graph Rendering & Live Drag Updates ---------------- */
    async function loadGraph(invId) {
        try {
            const data = await apiJson(`${API_BASE}/${encodeURIComponent(invId)}/graph/`);
            state.graphData = data;
            if (state.activeDetail && data.neo4j_synced && !state.activeDetail.neo4j_synced) {
                state.activeDetail.neo4j_synced = true;
                renderStatusBanner(state.activeDetail);
            }
            populateCategoryFilter(data);
            ensurePositions(data.nodes || [], data.edges || [], false);
            fitGraphViewBox(data.nodes || []);
            renderGraphAndTable();
        } catch (err) {
            console.error("Failed to load relationship map:", err);
        }
    }

    function populateCategoryFilter(data) {
        const sel = $("cci-graph-cat-filter");
        if (!sel) return;
        const cats = new Set();
        (data.edges || []).forEach((e) => cats.add(getEdgeStyle(e).cat));
        const cur = sel.value;
        sel.innerHTML =
            `<option value="">All connection types</option>` +
            Array.from(cats)
                .sort()
                .map((c) => `<option value="${esc(c)}">${esc(c)}</option>`)
                .join("");
        sel.value = cur;
    }

    function getFilteredGraph() {
        const allNodes = (state.graphData && state.graphData.nodes) || [];
        const allEdges = (state.graphData && state.graphData.edges) || [];

        const q = ($("cci-graph-search").value || "").trim().toLowerCase();
        const catFilter = $("cci-graph-cat-filter").value;
        const showDiscovered = $("cci-toggle-discovered").checked;
        const showDisputed = $("cci-toggle-disputed").checked;

        let nodes = allNodes.filter((n) => {
            if (!showDiscovered && n.origin !== "USER_PROVIDED") return false;
            if (q && !n.label.toLowerCase().includes(q)) return false;
            return true;
        });

        const nodeSet = new Set(nodes.map((n) => n.id));
        let edges = allEdges.filter((e) => {
            if (!nodeSet.has(e.source) || !nodeSet.has(e.target)) return false;
            if (!showDisputed && e.is_disputed) return false;
            if (catFilter && getEdgeStyle(e).cat !== catFilter) return false;
            return true;
        });

        // Assign parallel-edge curve index so multiple edges between same pair never overlap
        const pairCounts = {};
        edges.forEach((e) => {
            const pairKey = [e.source, e.target].sort().join("||");
            pairCounts[pairKey] = (pairCounts[pairKey] || 0) + 1;
        });
        const pairSeen = {};
        edges = edges.map((e) => {
            const pairKey = [e.source, e.target].sort().join("||");
            const idx = pairSeen[pairKey] || 0;
            pairSeen[pairKey] = idx + 1;
            const total = pairCounts[pairKey];
            const curveIndex = idx - (total - 1) / 2;
            return Object.assign({}, e, { _curveOffset: curveIndex * 34 + (total === 1 ? 14 : 0) });
        });

        state.visibleNodes = nodes;
        state.visibleEdges = edges;
        return { nodes, edges };
    }

    function computeEdgeGeometry(edge) {
        const p1 = state.nodePositions[edge.source];
        const p2 = state.nodePositions[edge.target];
        if (!p1 || !p2) return null;
        const dx = p2.x - p1.x;
        const dy = p2.y - p1.y;
        const dist = Math.hypot(dx, dy) || 1;
        const nx = -dy / dist;
        const ny = dx / dist;
        const offset = edge._curveOffset || 14;
        const cx = (p1.x + p2.x) / 2 + nx * offset;
        const cy = (p1.y + p2.y) / 2 + ny * offset;
        // Point on quadratic bezier at t = 0.5 for label placement
        const lx = 0.25 * p1.x + 0.5 * cx + 0.25 * p2.x;
        const ly = 0.25 * p1.y + 0.5 * cy + 0.25 * p2.y;
        return {
            pathD: `M ${p1.x} ${p1.y} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${p2.x} ${p2.y}`,
            lx: lx.toFixed(1),
            ly: ly.toFixed(1),
        };
    }

    function fitGraphViewBox(nodes) {
        const pts = (nodes || []).map((n) => state.nodePositions[n.id]).filter(Boolean);
        if (!pts.length) {
            state.viewBox = { x: -460, y: -300, w: 920, h: 600 };
            return;
        }
        let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
        pts.forEach((p) => {
            if (p.x < minX) minX = p.x;
            if (p.x > maxX) maxX = p.x;
            if (p.y < minY) minY = p.y;
            if (p.y > maxY) maxY = p.y;
        });
        const pad = 110;
        const w = Math.max(520, maxX - minX + pad * 2);
        const h = Math.max(360, maxY - minY + pad * 2);
        const cx = (minX + maxX) / 2;
        const cy = (minY + maxY) / 2;
        state.viewBox = { x: Math.round(cx - w / 2), y: Math.round(cy - h / 2), w: Math.round(w), h: Math.round(h) };
    }

    function renderGraphAndTable() {
        const { nodes, edges } = getFilteredGraph();
        renderSvgGraph(nodes, edges);
        renderRelationshipTable(edges);
    }

    function renderSvgGraph(nodes, edges) {
        const svg = $("cci-graph-svg");
        if (!svg) return;
        const vb = state.viewBox;
        svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);

        if (!nodes.length) {
            svg.innerHTML = `<text x="${vb.x + vb.w / 2}" y="${vb.y + vb.h / 2}" text-anchor="middle" fill="#78716c" font-size="15">No countries or groups match your current filters.</text>`;
            return;
        }

        const showAllLabels = $("cci-toggle-labels").checked || edges.length <= 6;
        const selectedEdge = edges.find((e) => e.id === state.selectedEdgeId) || null;
        const highlightedNodes = new Set();
        if (selectedEdge) {
            highlightedNodes.add(selectedEdge.source);
            highlightedNodes.add(selectedEdge.target);
        } else if (state.selectedNodeId) {
            highlightedNodes.add(state.selectedNodeId);
            edges.forEach((e) => {
                if (e.source === state.selectedNodeId) highlightedNodes.add(e.target);
                if (e.target === state.selectedNodeId) highlightedNodes.add(e.source);
            });
        }
        const hasSelection = highlightedNodes.size > 0;

        const defs = `
            <defs>
                <marker id="cci-arr-default" viewBox="0 0 10 10" refX="27" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b" />
                </marker>
                <marker id="cci-arr-red" viewBox="0 0 10 10" refX="27" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#dc2626" />
                </marker>
                <marker id="cci-arr-teal" viewBox="0 0 10 10" refX="27" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#0f766e" />
                </marker>
                <marker id="cci-arr-blue" viewBox="0 0 10 10" refX="27" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="#2563eb" />
                </marker>
            </defs>
        `;

        const edgesMarkup = edges
            .map((e) => {
                const geom = computeEdgeGeometry(e);
                if (!geom) return "";
                const st = getEdgeStyle(e);
                const isSel = e.id === state.selectedEdgeId;
                const dimmed = hasSelection && !isSel && (!state.selectedNodeId || (e.source !== state.selectedNodeId && e.target !== state.selectedNodeId));
                const marker =
                    st.color === "#dc2626"
                        ? "url(#cci-arr-red)"
                        : st.color === "#0f766e"
                        ? "url(#cci-arr-teal)"
                        : st.color === "#2563eb"
                        ? "url(#cci-arr-blue)"
                        : "url(#cci-arr-default)";
                const labelText = (e.is_disputed ? "⚠ " : "") + st.label;
                const labelOpacity = showAllLabels || isSel ? "1" : "0";
                const sw = isSel ? "3.2" : "1.9";
                return `
                    <g class="cci-edge-group${isSel ? " is-selected" : ""}" data-edge-id="${esc(e.id)}" data-src="${esc(e.source)}" data-tgt="${esc(e.target)}" opacity="${dimmed ? "0.22" : "1"}">
                        <path class="cci-edge-hit" d="${geom.pathD}" fill="none" stroke="transparent" stroke-width="16" />
                        <path class="cci-edge-line" d="${geom.pathD}" fill="none" stroke="${st.color}" stroke-width="${sw}" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""} marker-end="${marker}" />
                        <g class="cci-edge-label-wrap" transform="translate(${geom.lx}, ${geom.ly})" style="opacity:${labelOpacity};">
                            <rect x="-66" y="-10" width="132" height="20" rx="10" fill="#ffffff" fill-opacity="0.95" stroke="${st.color}" stroke-width="0.9" />
                            <text x="0" y="3.5" text-anchor="middle" font-size="9.5" font-weight="600" fill="${st.color}">${esc(labelText.slice(0, 22))}</text>
                        </g>
                    </g>
                `;
            })
            .join("");

        const nodesMarkup = nodes
            .map((n) => {
                const p = state.nodePositions[n.id] || { x: 0, y: 0 };
                const isStart = n.origin === "USER_PROVIDED";
                const meta = ACTOR_CATEGORY_META[n.actor_type] || ACTOR_CATEGORY_META.OTHER;
                const fill = isStart ? "#0f766e" : meta.color;
                const r = isStart ? 24 : n.validation_status === "CONFIRMED" ? 18 : 14;
                const isSel = n.id === state.selectedNodeId;
                const dimmed = hasSelection && !highlightedNodes.has(n.id);
                const halo = isStart
                    ? `<circle cx="0" cy="0" r="${r + 6}" fill="none" stroke="#0f766e" stroke-width="2.2" stroke-opacity="0.4" />`
                    : isSel
                    ? `<circle cx="0" cy="0" r="${r + 6}" fill="none" stroke="#1c1917" stroke-width="2" />`
                    : "";
                const dash = n.validation_status === "CANDIDATE" ? 'stroke-dasharray="4,2"' : "";
                return `
                    <g class="cci-node-group" data-node-id="${esc(n.id)}" transform="translate(${p.x}, ${p.y})" opacity="${dimmed ? "0.28" : "1"}">
                        ${halo}
                        <circle cx="0" cy="0" r="${r}" fill="${fill}" stroke="#ffffff" stroke-width="2.2" ${dash} />
                        <rect x="-56" y="${r + 5}" width="112" height="17" rx="4" fill="#fafaf9" fill-opacity="0.88" />
                        <text x="0" y="${r + 17}" text-anchor="middle" font-size="11" font-weight="600" fill="#1c1917">${esc(n.label.slice(0, 22))}</text>
                    </g>
                `;
            })
            .join("");

        svg.innerHTML = defs + edgesMarkup + nodesMarkup;
    }

    function updateConnectedEdgesInDom(movedNodeId) {
        const svg = $("cci-graph-svg");
        if (!svg) return;
        state.visibleEdges.forEach((edge) => {
            if (edge.source !== movedNodeId && edge.target !== movedNodeId) return;
            const geom = computeEdgeGeometry(edge);
            if (!geom) return;
            const g = svg.querySelector(`.cci-edge-group[data-edge-id="${CSS.escape(edge.id)}"]`);
            if (!g) return;
            const hit = g.querySelector(".cci-edge-hit");
            const line = g.querySelector(".cci-edge-line");
            const lbl = g.querySelector(".cci-edge-label-wrap");
            if (hit) hit.setAttribute("d", geom.pathD);
            if (line) line.setAttribute("d", geom.pathD);
            if (lbl) lbl.setAttribute("transform", `translate(${geom.lx}, ${geom.ly})`);
        });
    }

    function clientToSvgDelta(svg, dxPx, dyPx) {
        const rect = svg.getBoundingClientRect();
        if (!rect.width || !rect.height) return { dx: dxPx, dy: dyPx };
        return {
            dx: (dxPx / rect.width) * state.viewBox.w,
            dy: (dyPx / rect.height) * state.viewBox.h,
        };
    }

    /* ---------------- Accessible Relationship Table ---------------- */
    function renderRelationshipTable(edges) {
        const tbody = $("cci-rel-table-body");
        if (!tbody) return;
        if (!edges.length) {
            tbody.innerHTML = `<tr><td colspan="7" class="cci-muted">No documented connections match your current filters.</td></tr>`;
            return;
        }
        tbody.innerHTML = edges
            .map((e) => {
                const st = getEdgeStyle(e);
                return `<tr data-row-edge-id="${esc(e.id)}" tabindex="0">
                    <td><strong>${esc(e.source_name)}</strong></td>
                    <td>${e.is_disputed ? "⚠ " : ""}${esc(st.label)}</td>
                    <td><strong>${esc(e.target_name)}</strong></td>
                    <td>${esc(st.cat)}</td>
                    <td>${esc(friendlyValidation(e.validation_status))}</td>
                    <td>${esc(friendlyConfidence(e.confidence))}</td>
                    <td class="cci-muted">${esc(e.valid_from)} &rarr; ${esc(e.valid_to)}</td>
                </tr>`;
            })
            .join("");
    }

    /* ---------------- Area C: Contextual Details & Evidence Drawer ---------------- */
    function openDrawer(title, bodyHtml) {
        $("cci-drawer-title").textContent = title;
        $("cci-drawer-body").innerHTML = bodyHtml;
        $("cci-context-drawer").hidden = false;
        $("cci-drawer-backdrop").hidden = false;
    }

    function closeDrawer() {
        $("cci-context-drawer").hidden = true;
        $("cci-drawer-backdrop").hidden = true;
        if (state.selectedNodeId || state.selectedEdgeId) {
            state.selectedNodeId = null;
            state.selectedEdgeId = null;
            if (state.graphData) renderGraphAndTable();
        }
    }

    function inspectNode(nodeId) {
        const node = ((state.graphData && state.graphData.nodes) || []).find((n) => n.id === nodeId);
        if (!node) return;
        state.selectedNodeId = nodeId;
        state.selectedEdgeId = null;
        renderGraphAndTable();

        const meta = ACTOR_CATEGORY_META[node.actor_type] || ACTOR_CATEGORY_META.OTHER;
        const originLabel =
            node.origin === "USER_PROVIDED"
                ? "Starting country supplied by you"
                : "Discovered by the investigation agent";

        const connected = ((state.graphData && state.graphData.edges) || []).filter(
            (e) => e.source === nodeId || e.target === nodeId
        );

        const connectedHtml = connected.length
            ? `<ul class="cci-inspector-list">${connected
                  .map((e) => {
                      const st = getEdgeStyle(e);
                      return `<li><strong>${esc(e.source_name)}</strong> &rarr; ${esc(st.label)} &rarr; <strong>${esc(e.target_name)}</strong> <span class="cci-muted">(${esc(friendlyConfidence(e.confidence))})</span></li>`;
                  })
                  .join("")}</ul>`
            : `<p class="cci-muted">No direct connections recorded in this investigation.</p>`;

        const findingsHtml = (node.findings || []).length
            ? `<ul class="cci-inspector-list">${node.findings
                  .map(
                      (f) =>
                          `<li><span class="cci-badge">${esc(friendlyConfidence(f.confidence))}</span> ${esc(f.statement)}</li>`
                  )
                  .join("")}</ul>`
            : `<p class="cci-muted">No separate findings listed.</p>`;

        const sourcesHtml = (node.sources || []).length
            ? `<ul class="cci-inspector-list">${node.sources
                  .map((s) => {
                      const lnk = s.url
                          ? `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>`
                          : esc(s.title);
                      return `<li>${lnk} <span class="cci-muted">(${esc(s.publisher)})</span></li>`;
                  })
                  .join("")}</ul>`
            : `<p class="cci-muted">No external source links available.</p>`;

        openDrawer(
            node.label,
            `
            <div class="cci-status-badges">
                <span class="cci-badge">${esc(meta.label)}</span>
                <span class="cci-badge">${esc(friendlyValidation(node.validation_status))}</span>
            </div>
            <p>${esc(node.description || "Relevant country or group identified during the investigation.")}</p>
            <p class="cci-muted"><strong>How identified:</strong> ${esc(originLabel)}${node.iso3 ? ` &bull; Country code: <span class="cci-mono">${esc(node.iso3)}</span>` : ""}</p>
            <p class="cci-muted"><strong>Supporting findings:</strong> ${(node.findings || []).length} &bull; <strong>Sources:</strong> ${esc(node.evidence_count)}</p>
            <h4>Connected Countries &amp; Groups (${connected.length})</h4>
            ${connectedHtml}
            <h4>What the Investigation Found</h4>
            ${findingsHtml}
            <h4>Where This Information Came From</h4>
            ${sourcesHtml}
            `
        );
    }

    function inspectEdge(edgeId) {
        const edge = ((state.graphData && state.graphData.edges) || []).find((e) => e.id === edgeId);
        if (!edge) return;
        state.selectedEdgeId = edgeId;
        state.selectedNodeId = null;
        renderGraphAndTable();

        const st = getEdgeStyle(edge);
        const disputeNote = edge.is_disputed
            ? `<div class="cci-notices"><strong>Sources disagree ${tipBtn("disputed", "Why sources disagree")}</strong><p style="margin:0.3rem 0 0;">${esc(edge.contradiction_note || "Available sources contain competing or disputed claims about this connection.")}</p></div>`
            : "";

        const histTip =
            edge.relationship_type === "LINKED_HISTORICALLY_TO"
                ? ` ${tipBtn("historical", "About historical connections")}`
                : "";

        const sourcesHtml = (edge.sources || []).length
            ? `<ul class="cci-inspector-list">${edge.sources
                  .map((s) => {
                      const lnk = s.url
                          ? `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>`
                          : esc(s.title);
                      return `<li>${lnk} <span class="cci-muted">(${esc(s.publisher)})</span></li>`;
                  })
                  .join("")}</ul>`
            : `<p class="cci-muted">No external source URLs linked.</p>`;

        openDrawer(
            `${edge.source_name} → ${edge.target_name}`,
            `
            <div class="cci-status-badges">
                <span class="cci-badge">${esc(st.cat)}${histTip}</span>
                <span class="cci-badge">${esc(friendlyValidation(edge.validation_status))}</span>
                <span class="cci-badge">Evidence strength: ${esc(friendlyConfidence(edge.confidence))} ${tipBtn("evidence_strength", "About evidence strength")}</span>
            </div>
            <p><strong>Connection:</strong> ${esc(st.label)}</p>
            <p>${esc(edge.summary)}</p>
            <p class="cci-muted"><strong>Time period:</strong> ${esc(edge.valid_from)} &rarr; ${esc(edge.valid_to)}</p>
            ${disputeNote}
            <h4>Where This Information Came From (${(edge.sources || []).length})</h4>
            ${sourcesHtml}
            `
        );
    }

    /* ---------------- Tab 2: Readable Grouped Conflict Report (All 16 Sections Preserved) ---------------- */
    async function loadReport(invId) {
        const box = $("cci-report-container");
        try {
            const data = await apiJson(`${API_BASE}/${encodeURIComponent(invId)}/report/`);
            if (!data.ready) {
                box.innerHTML = `<p class="cci-muted">The conflict report is still being prepared...</p>`;
                return;
            }
            const sections = data.sections || {};
            box.innerHTML = REPORT_GROUPS.map((grp) => {
                const inner = grp.keys
                    .map((k) => sections[k])
                    .filter(Boolean)
                    .map((sec) => {
                        let body = "";
                        if (sec.summary) body += `<p>${esc(sec.summary)}</p>`;
                        if (sec.highlights) {
                            body += `<ul>${sec.highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>`;
                        }
                        if (sec.items && sec.items.length) {
                            if (typeof sec.items[0] === "string") {
                                body += `<ul>${sec.items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
                            } else {
                                body += `<div class="cci-table-scroll"><table class="cci-table"><thead><tr><th>Country</th><th>Evidence status</th><th>Supporting sources</th></tr></thead><tbody>${sec.items
                                    .map(
                                        (x) =>
                                            `<tr><td><strong>${esc(x.name)}</strong> (${esc(x.iso3)})</td><td>${esc(friendlyValidation(x.validation_status))}</td><td>${esc(x.evidence_count)}</td></tr>`
                                    )
                                    .join("")}</tbody></table></div>`;
                            }
                        }
                        if (sec.relationships && sec.relationships.length) {
                            body += `<div class="cci-table-scroll"><table class="cci-table"><thead><tr><th>From</th><th>Connection</th><th>To</th><th>Evidence strength</th><th>Sources</th></tr></thead><tbody>${sec.relationships
                                .map(
                                    (r) =>
                                        `<tr><td>${esc(r.source)}</td><td>${esc((REL_CATEGORY_MAP[r.relationship_type] || {}).label || r.relationship_type)}</td><td>${esc(r.target)}</td><td>${esc(friendlyConfidence(r.confidence))}</td><td>${esc(r.source_count)}</td></tr>`
                                )
                                .join("")}</tbody></table></div>`;
                        }
                        if (sec.disputes && sec.disputes.length) {
                            body += `<ul>${sec.disputes
                                .map((d) => `<li><strong>${esc(d.pair)}</strong>: ${esc(d.note)}</li>`)
                                .join("")}</ul>`;
                        }
                        if (sec.gaps && sec.gaps.length) {
                            body += `<ul>${sec.gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>`;
                        }
                        if (sec.sources && sec.sources.length) {
                            body += `<ol>${sec.sources
                                .slice(0, 30)
                                .map((s) => {
                                    const lnk = s.url
                                        ? `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>`
                                        : esc(s.title);
                                    return `<li>${lnk} &mdash; <span class="cci-muted">${esc(s.publisher)}${s.published_at ? ` &bull; ${esc(formatShortDate(s.published_at))}` : ""}</span></li>`;
                                })
                                .join("")}</ol>`;
                        }
                        return `<article class="cci-report-section">
                            <h4>
                                <span>${esc(sec.title)}</span>
                                <span class="cci-badge">Evidence strength: ${esc(friendlyConfidence(sec.confidence))} ${tipBtn("evidence_strength", "About evidence strength")}</span>
                            </h4>
                            ${body}
                        </article>`;
                    })
                    .join("");

                return `<section class="cci-report-group">
                    <div class="cci-status-top" style="margin-bottom:0.5rem;">
                        <h3 class="cci-report-group-title">${esc(grp.title)}</h3>
                        <span class="cci-epistemic-tag">${esc(grp.tag)}</span>
                    </div>
                    ${inner}
                </section>`;
            }).join("");
        } catch (err) {
            box.innerHTML = `<p class="cci-form-error">Could not load conflict report: ${esc(err.message)}</p>`;
        }
    }

    /* ---------------- Tab 3: Timeline ---------------- */
    async function loadTimeline(invId, era) {
        const box = $("cci-timeline-list");
        try {
            const q = era ? `?era=${encodeURIComponent(era)}` : "";
            const data = await apiJson(`${API_BASE}/${encodeURIComponent(invId)}/timeline/${q}`);
            const events = data.events || [];
            if (!events.length) {
                box.innerHTML = `<p class="cci-muted">No timeline entries found for this period.</p>`;
                return;
            }
            box.innerHTML = events
                .map(
                    (e) => `<div class="cci-timeline-item">
                        <div class="cci-status-badges">
                            <span class="cci-badge">${e.era === "HISTORICAL" ? "Historical background" : "Recent development"}</span>
                            <span class="cci-muted">${esc(e.event_date || e.year || "Date not specified")}</span>
                            <span class="cci-badge">Evidence strength: ${esc(friendlyConfidence(e.confidence))}</span>
                        </div>
                        <strong>${esc(e.title)}</strong>
                        <p class="cci-muted" style="margin:0.3rem 0 0;">${esc(e.summary)}</p>
                    </div>`
                )
                .join("");
        } catch (err) {
            box.innerHTML = `<p class="cci-form-error">Could not load timeline: ${esc(err.message)}</p>`;
        }
    }

    /* ---------------- Tab 4: Evidence ---------------- */
    async function loadEvidence(invId) {
        const box = $("cci-evidence-container");
        try {
            const data = await apiJson(`${API_BASE}/${encodeURIComponent(invId)}/evidence/`);
            const findings = data.findings || [];
            box.innerHTML = `
                <h3 style="margin-top:0;">What the Investigation Found (${findings.length})</h3>
                ${findings
                    .slice(0, 50)
                    .map(
                        (f) => `<div class="cci-finding-card">
                            <div class="cci-status-badges">
                                <span class="cci-badge">Finding #${esc(f.id)}</span>
                                <span class="cci-badge">${esc(friendlyValidation(f.validation_status))}</span>
                                <span class="cci-badge">Evidence strength: ${esc(friendlyConfidence(f.confidence))} ${tipBtn("evidence_strength", "About evidence strength")}</span>
                            </div>
                            <div>${esc(f.statement)}</div>
                            ${f.dispute_notes ? `<div class="cci-notices" style="margin-top:0.4rem;">${esc(f.dispute_notes)}</div>` : ""}
                        </div>`
                    )
                    .join("")}
            `;
        } catch (err) {
            box.innerHTML = `<p class="cci-form-error">Could not load evidence: ${esc(err.message)}</p>`;
        }
    }

    /* ---------------- Tab 5: Ask Follow-up Questions ---------------- */
    async function loadFollowUps(invId) {
        const thread = $("cci-followup-thread");
        try {
            const data = await apiJson(`${API_BASE}/${encodeURIComponent(invId)}/follow-up/`);
            const list = data.follow_ups || [];
            if (!list.length) {
                thread.innerHTML = `<p class="cci-muted">Ask any follow-up question below. Answers are strictly grounded in what this investigation found.</p>`;
                return;
            }
            thread.innerHTML = list
                .map(
                    (fu) => `<div class="cci-qa-item">
                        <div class="cci-qa-q">Q: ${esc(fu.question)}</div>
                        <div class="cci-qa-a">${esc(fu.answer)}</div>
                        <div class="cci-status-badges" style="margin-top:0.45rem;">
                            <span class="cci-badge">Evidence strength: ${esc(friendlyConfidence(fu.confidence))}</span>
                            <span class="cci-badge">Findings cited: ${(fu.cited_finding_ids || []).length}</span>
                            <span class="cci-badge">Sources cited: ${(fu.cited_source_ids || []).length}</span>
                        </div>
                    </div>`
                )
                .join("");
        } catch (err) {
            thread.innerHTML = `<p class="cci-form-error">Could not load follow-up answers: ${esc(err.message)}</p>`;
        }
    }

    async function handleFollowUpSubmit(ev) {
        ev.preventDefault();
        if (!state.activeId) return;
        const inp = $("cci-followup-input");
        const q = (inp.value || "").trim();
        if (!q) return;

        const btn = $("cci-followup-submit");
        btn.disabled = true;
        btn.textContent = "Answering...";
        try {
            await apiJson(`${API_BASE}/${encodeURIComponent(state.activeId)}/follow-up/`, {
                method: "POST",
                body: JSON.stringify({ question: q }),
            });
            inp.value = "";
            await loadFollowUps(state.activeId);
        } catch (err) {
            alert(`Follow-up failed: ${err.message}`);
        } finally {
            btn.disabled = false;
            btn.textContent = "Ask";
        }
    }

    /* ---------------- Tooltips (Desktop Hover/Focus + Mobile Tap) ---------------- */
    function showTooltipFor(btn) {
        const pop = $("cci-tooltip-pop");
        if (!pop || !btn || !btn.dataset.tip) return;
        pop.textContent = btn.dataset.tip;
        pop.hidden = false;
        const r = btn.getBoundingClientRect();
        const pw = pop.offsetWidth || 260;
        const ph = pop.offsetHeight || 60;
        let left = r.left + r.width / 2 - pw / 2;
        left = Math.max(10, Math.min(window.innerWidth - pw - 10, left));
        let top = r.top - ph - 8;
        if (top < 10) top = r.bottom + 8;
        pop.style.left = `${Math.round(left)}px`;
        pop.style.top = `${Math.round(top)}px`;
    }

    function hideTooltip() {
        const pop = $("cci-tooltip-pop");
        if (pop) pop.hidden = true;
    }

    /* ---------------- Tabs & Event Wiring ---------------- */
    function switchTab(tabName) {
        document.querySelectorAll(".cci-tab").forEach((btn) => {
            const on = btn.dataset.tab === tabName;
            btn.classList.toggle("active", on);
            btn.setAttribute("aria-selected", on ? "true" : "false");
            btn.tabIndex = on ? 0 : -1;
        });
        document.querySelectorAll(".cci-panel").forEach((panel) => {
            panel.hidden = panel.id !== `cci-panel-${tabName}`;
        });
    }

    function bindEvents() {
        // Saved investigations toggle
        $("cci-toggle-saved-btn").addEventListener("click", () => {
            const drawer = $("cci-saved-drawer");
            drawer.hidden = !drawer.hidden;
            $("cci-toggle-saved-btn").setAttribute("aria-expanded", drawer.hidden ? "false" : "true");
        });

        // Country picker
        const searchInp = $("cci-country-search");
        searchInp.addEventListener("input", () => renderCountryDropdown(searchInp.value));
        searchInp.addEventListener("focus", () => {
            if (searchInp.value.trim()) renderCountryDropdown(searchInp.value);
        });
        document.addEventListener("click", (ev) => {
            if (!ev.target.closest(".cci-country-picker")) {
                $("cci-country-dropdown").hidden = true;
            }
            if (!ev.target.closest(".cci-tip-btn")) {
                hideTooltip();
            }
        });

        $("cci-country-dropdown").addEventListener("click", (ev) => {
            const btn = ev.target.closest("[data-pick-iso3]");
            if (!btn) return;
            const terr = state.territories.find((t) => t.iso3 === btn.dataset.pickIso3);
            if (terr) addCountry(terr);
        });

        $("cci-selected-countries").addEventListener("click", (ev) => {
            const btn = ev.target.closest("[data-remove-iso3]");
            if (!btn) return;
            state.selectedCountries = state.selectedCountries.filter((c) => c.iso3 !== btn.dataset.removeIso3);
            renderSelectedCountries();
        });

        $("cci-create-form").addEventListener("submit", handleCreateSubmit);
        $("cci-refresh-list-btn").addEventListener("click", () => loadSavedInvestigations(false));

        $("cci-saved-list").addEventListener("click", (ev) => {
            const btn = ev.target.closest("[data-open-inv]");
            if (btn) {
                openInvestigation(btn.dataset.openInv);
                $("cci-saved-drawer").hidden = true;
                $("cci-toggle-saved-btn").setAttribute("aria-expanded", "false");
            }
        });

        $("cci-retry-btn").addEventListener("click", async () => {
            if (!state.activeId) return;
            await apiJson(`${API_BASE}/${encodeURIComponent(state.activeId)}/retry/`, {
                method: "POST",
                body: JSON.stringify({}),
            });
            await refreshActiveInvestigation();
        });

        $("cci-cancel-btn").addEventListener("click", async () => {
            if (!state.activeId) return;
            await apiJson(`${API_BASE}/${encodeURIComponent(state.activeId)}/cancel/`, {
                method: "POST",
                body: JSON.stringify({}),
            });
            await refreshActiveInvestigation();
        });

        // Tabs + keyboard navigation
        const tabButtons = Array.from(document.querySelectorAll(".cci-tab"));
        tabButtons.forEach((btn, idx) => {
            btn.addEventListener("click", () => switchTab(btn.dataset.tab));
            btn.addEventListener("keydown", (ev) => {
                if (ev.key === "ArrowRight") {
                    const next = tabButtons[(idx + 1) % tabButtons.length];
                    next.focus();
                    switchTab(next.dataset.tab);
                } else if (ev.key === "ArrowLeft") {
                    const prev = tabButtons[(idx - 1 + tabButtons.length) % tabButtons.length];
                    prev.focus();
                    switchTab(prev.dataset.tab);
                }
            });
        });

        // Graph controls
        $("cci-graph-search").addEventListener("input", renderGraphAndTable);
        $("cci-graph-cat-filter").addEventListener("change", renderGraphAndTable);
        $("cci-toggle-discovered").addEventListener("change", renderGraphAndTable);
        $("cci-toggle-disputed").addEventListener("change", renderGraphAndTable);
        $("cci-toggle-labels").addEventListener("change", renderGraphAndTable);

        $("cci-graph-layout").addEventListener("change", (ev) => {
            state.layoutMode = ev.target.value;
            if (!state.graphData) return;
            ensurePositions(state.graphData.nodes || [], state.graphData.edges || [], true);
            saveLayout(state.activeId);
            fitGraphViewBox(state.graphData.nodes || []);
            renderGraphAndTable();
        });

        $("cci-reset-layout").addEventListener("click", () => {
            if (!state.graphData) return;
            clearSavedLayout(state.activeId);
            state.nodePositions = {};
            ensurePositions(state.graphData.nodes || [], state.graphData.edges || [], true);
            fitGraphViewBox(state.graphData.nodes || []);
            renderGraphAndTable();
        });

        // Full-Screen Relationship Map (Browser Fullscreen API + CSS fixed fallback, single graph instance)
        const graphPanel = $("cci-panel-graph");
        const fsEnterBtn = $("cci-fullscreen-btn");
        const fsExitBtn = $("cci-exit-fullscreen-btn");

        function applyFullscreenUI(active) {
            if (!graphPanel) return;
            graphPanel.classList.toggle("wp-graph-fullscreen", active);
            document.body.classList.toggle("wp-fs-lock", active);
            if (fsEnterBtn) {
                fsEnterBtn.hidden = active;
                fsEnterBtn.setAttribute("aria-expanded", active ? "true" : "false");
            }
            if (fsExitBtn) {
                fsExitBtn.hidden = !active;
            }
            if (state.graphData) {
                renderGraphAndTable();
            }
        }

        function enterGraphFullscreen() {
            if (!graphPanel) return;
            applyFullscreenUI(true);
            if (typeof graphPanel.requestFullscreen === "function") {
                try {
                    const p = graphPanel.requestFullscreen();
                    if (p && typeof p.catch === "function") {
                        p.catch(() => {
                            /* gracefully stay in CSS fixed-position full-screen fallback */
                        });
                    }
                } catch (e) {
                    /* CSS fallback already active */
                }
            }
        }

        function exitGraphFullscreen() {
            if (document.fullscreenElement === graphPanel && typeof document.exitFullscreen === "function") {
                try {
                    const p = document.exitFullscreen();
                    if (p && typeof p.catch === "function") p.catch(() => {});
                } catch (e) {}
            }
            applyFullscreenUI(false);
            if (fsEnterBtn) fsEnterBtn.focus();
        }

        if (fsEnterBtn) fsEnterBtn.addEventListener("click", enterGraphFullscreen);
        if (fsExitBtn) fsExitBtn.addEventListener("click", exitGraphFullscreen);

        document.addEventListener("fullscreenchange", () => {
            if (document.fullscreenElement !== graphPanel && graphPanel && graphPanel.classList.contains("wp-graph-fullscreen")) {
                // Only auto-exit if browser exited native fullscreen
                if (!document.fullscreenElement) {
                    applyFullscreenUI(false);
                }
            }
        });

        document.addEventListener("keydown", (ev) => {
            if (ev.key === "Escape" && graphPanel && graphPanel.classList.contains("wp-graph-fullscreen")) {
                const drawerOpen = $("cci-context-drawer") && !$("cci-context-drawer").hidden;
                if (!drawerOpen) {
                    exitGraphFullscreen();
                }
            }
        });

        $("cci-zoom-in").addEventListener("click", () => {
            const cx = state.viewBox.x + state.viewBox.w / 2;
            const cy = state.viewBox.y + state.viewBox.h / 2;
            state.viewBox.w = Math.round(state.viewBox.w * 0.82);
            state.viewBox.h = Math.round(state.viewBox.h * 0.82);
            state.viewBox.x = Math.round(cx - state.viewBox.w / 2);
            state.viewBox.y = Math.round(cy - state.viewBox.h / 2);
            renderGraphAndTable();
        });
        $("cci-zoom-out").addEventListener("click", () => {
            const cx = state.viewBox.x + state.viewBox.w / 2;
            const cy = state.viewBox.y + state.viewBox.h / 2;
            state.viewBox.w = Math.round(state.viewBox.w * 1.22);
            state.viewBox.h = Math.round(state.viewBox.h * 1.22);
            state.viewBox.x = Math.round(cx - state.viewBox.w / 2);
            state.viewBox.y = Math.round(cy - state.viewBox.h / 2);
            renderGraphAndTable();
        });
        $("cci-zoom-fit").addEventListener("click", () => {
            fitGraphViewBox(state.visibleNodes);
            renderGraphAndTable();
        });

        // Map vs Table toggle
        $("cci-view-map-btn").addEventListener("click", () => {
            state.viewMode = "map";
            $("cci-graph-wrap").hidden = false;
            $("cci-rel-table-wrap").hidden = true;
            $("cci-view-map-btn").classList.add("active");
            $("cci-view-map-btn").setAttribute("aria-pressed", "true");
            $("cci-view-table-btn").classList.remove("active");
            $("cci-view-table-btn").setAttribute("aria-pressed", "false");
        });
        $("cci-view-table-btn").addEventListener("click", () => {
            state.viewMode = "table";
            $("cci-graph-wrap").hidden = true;
            $("cci-rel-table-wrap").hidden = false;
            $("cci-view-table-btn").classList.add("active");
            $("cci-view-table-btn").setAttribute("aria-pressed", "true");
            $("cci-view-map-btn").classList.remove("active");
            $("cci-view-map-btn").setAttribute("aria-pressed", "false");
        });

        // Table row click -> inspect edge
        $("cci-rel-table-body").addEventListener("click", (ev) => {
            const tr = ev.target.closest("[data-row-edge-id]");
            if (tr) inspectEdge(tr.dataset.rowEdgeId);
        });
        $("cci-rel-table-body").addEventListener("keydown", (ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
                const tr = ev.target.closest("[data-row-edge-id]");
                if (tr) {
                    ev.preventDefault();
                    inspectEdge(tr.dataset.rowEdgeId);
                }
            }
        });

        // Pointer-based Node Dragging & Canvas Panning (window-level move/up for smooth fast dragging)
        const svg = $("cci-graph-svg");
        svg.addEventListener("pointerdown", (ev) => {
            if (ev.button !== 0) return;
            const nodeG = ev.target.closest(".cci-node-group");
            if (nodeG) {
                ev.preventDefault();
                const nodeId = nodeG.dataset.nodeId;
                const pos = state.nodePositions[nodeId] || { x: 0, y: 0 };
                state.drag = {
                    type: "node",
                    nodeId,
                    nodeEl: nodeG,
                    startClientX: ev.clientX,
                    startClientY: ev.clientY,
                    startX: pos.x,
                    startY: pos.y,
                    moved: false,
                };
                nodeG.classList.add("is-dragging");
                return;
            }
            if (ev.target.closest(".cci-edge-group")) return;

            ev.preventDefault();
            state.drag = {
                type: "pan",
                startClientX: ev.clientX,
                startClientY: ev.clientY,
                startX: state.viewBox.x,
                startY: state.viewBox.y,
                moved: false,
            };
            svg.classList.add("is-panning");
        });

        window.addEventListener("pointermove", (ev) => {
            if (!state.drag) return;
            const dxPx = ev.clientX - state.drag.startClientX;
            const dyPx = ev.clientY - state.drag.startClientY;
            if (Math.hypot(dxPx, dyPx) >= 4) state.drag.moved = true;

            const { dx, dy } = clientToSvgDelta(svg, dxPx, dyPx);
            if (state.drag.type === "node" && state.drag.moved) {
                const nx = Math.round(state.drag.startX + dx);
                const ny = Math.round(state.drag.startY + dy);
                state.nodePositions[state.drag.nodeId] = { x: nx, y: ny };
                state.drag.nodeEl.setAttribute("transform", `translate(${nx}, ${ny})`);
                updateConnectedEdgesInDom(state.drag.nodeId);
            } else if (state.drag.type === "pan" && state.drag.moved) {
                state.viewBox.x = Math.round(state.drag.startX - dx);
                state.viewBox.y = Math.round(state.drag.startY - dy);
                svg.setAttribute("viewBox", `${state.viewBox.x} ${state.viewBox.y} ${state.viewBox.w} ${state.viewBox.h}`);
            }
        });

        window.addEventListener("pointerup", () => {
            if (!state.drag) return;
            const d = state.drag;
            state.drag = null;
            svg.classList.remove("is-panning");
            if (d.nodeEl) d.nodeEl.classList.remove("is-dragging");

            if (d.type === "node") {
                if (d.moved) {
                    saveLayout(state.activeId);
                } else {
                    inspectNode(d.nodeId);
                }
            }
        });

        svg.addEventListener("click", (ev) => {
            const edgeG = ev.target.closest(".cci-edge-group");
            if (edgeG) inspectEdge(edgeG.dataset.edgeId);
        });

        // Drawer close
        $("cci-drawer-close").addEventListener("click", closeDrawer);
        $("cci-drawer-backdrop").addEventListener("click", closeDrawer);
        document.addEventListener("keydown", (ev) => {
            if (ev.key === "Escape") {
                closeDrawer();
                hideTooltip();
            }
        });

        // Timeline era filter
        document.querySelectorAll("[data-era]").forEach((btn) => {
            btn.addEventListener("click", () => {
                document.querySelectorAll("[data-era]").forEach((b) => b.classList.remove("active"));
                btn.classList.add("active");
                if (state.activeId) loadTimeline(state.activeId, btn.dataset.era);
            });
        });

        // Follow-up form & prompts
        $("cci-followup-form").addEventListener("submit", handleFollowUpSubmit);
        document.querySelectorAll("[data-prompt]").forEach((btn) => {
            btn.addEventListener("click", () => {
                $("cci-followup-input").value = btn.dataset.prompt;
                $("cci-followup-form").requestSubmit();
            });
        });

        // Accessible tooltips (hover, focus, tap)
        document.addEventListener("mouseover", (ev) => {
            const btn = ev.target.closest(".cci-tip-btn");
            if (btn) showTooltipFor(btn);
        });
        document.addEventListener("mouseout", (ev) => {
            if (ev.target.closest(".cci-tip-btn")) hideTooltip();
        });
        document.addEventListener("focusin", (ev) => {
            const btn = ev.target.closest(".cci-tip-btn");
            if (btn) showTooltipFor(btn);
        });
        document.addEventListener("focusout", (ev) => {
            if (ev.target.closest(".cci-tip-btn")) hideTooltip();
        });
        document.addEventListener("click", (ev) => {
            const btn = ev.target.closest(".cci-tip-btn");
            if (btn) {
                ev.stopPropagation();
                showTooltipFor(btn);
            }
        });
    }

    async function loadResearchActivity(invId) {
        const box = $("cci-activity-container");
        if (!box) return;
        try {
            const [data, projData, healthData, covData] = await Promise.all([
                apiJson(`${API_BASE}/${encodeURIComponent(invId)}/research-activity/`),
                apiJson(`${API_BASE}/${encodeURIComponent(invId)}/projection/status/`).catch(() => null),
                apiJson(`/api/conflict-corridor/sources/health/`).catch(() => null),
                apiJson(`${API_BASE}/${encodeURIComponent(invId)}/source-coverage/`).catch(() => null),
            ]);
            const c = data.progress_counts || {};
            const plan = data.plan;
            const tasks = data.tasks || [];
            const iterations = data.iterations || [];
            const contradictions = data.contradictions || [];
            const gaps = data.gaps || [];
            const projSummary = (projData && projData.eligibility_summary) || {};
            const blockedActors = (projData && projData.blocked_or_ambiguous_actors) || [];
            const blockedRels = (projData && projData.blocked_or_unverified_relationships) || [];
            const providers = (healthData && healthData.providers) || [];
            const cov = covData || {};

            const planBadge = plan
                ? `Plan v${esc(plan.plan_version)} &bull; ${esc(plan.deterministic_mode ? "Deterministic Mode" : "External LLM Mode")} &bull; Stop: ${esc(plan.termination_reason || plan.status)}`
                : "No autonomous research plan run yet.";

            const tasksHtml = tasks.length
                ? `<ul class="cci-list">${tasks
                      .map(
                          (t) =>
                              `<li><strong>[${esc(t.status)}] ${esc(t.category)}</strong> (${esc(t.priority_tier)}): ${esc(t.research_question)}<div class="cci-muted">${esc(t.priority_rationale)}</div></li>`
                      )
                      .join("")}</ul>`
                : `<p class="cci-muted">Run the grounded autonomous research pass to generate a traceable task plan.</p>`;

            const gapsHtml = gaps.length
                ? `<ul class="cci-list">${gaps
                      .map(
                          (g) =>
                              `<li><strong>${esc(g.gap_type)}</strong> [${esc(g.dataset_availability)}]: ${esc(g.description)}<div class="cci-muted">Why it matters: ${esc(g.why_it_matters)}</div></li>`
                      )
                      .join("")}</ul>`
                : `<p class="cci-muted">No open research gaps recorded yet.</p>`;

            const contraHtml = contradictions.length
                ? `<ul class="cci-list">${contradictions
                      .map(
                          (ca) =>
                              `<li><strong>${esc(ca.category)}</strong>: ${esc(ca.side_a_summary)} <em>vs.</em> ${esc(ca.side_b_summary)}</li>`
                      )
                      .join("")}</ul>`
                : `<p class="cci-muted">No conflicting accounts recorded in this pass.</p>`;

            box.innerHTML = `
                <div class="cci-activity-head" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
                    <div>
                        <strong>Autonomous Research Activity</strong>
                        <div class="cci-muted">${planBadge}</div>
                    </div>
                    <button type="button" class="cci-btn cci-btn-sm cci-btn-primary" id="cci-run-autonomous-btn">Run Grounded Research Pass</button>
                </div>
                <p class="cci-muted" style="margin-bottom:12px;">${esc(data.counts_disclaimer || "Counts show pipeline progress only and do not represent empirical accuracy.")}</p>
                <div class="cci-summary-strip" style="margin-bottom:16px;">
                    <span><strong>${esc(c.sources_examined || 0)}</strong> sources examined</span>
                    <span><strong>${esc(c.evidence_records || 0)}</strong> evidence records</span>
                    <span><strong>${esc(c.claims_analyzed || 0)}</strong> claims analyzed</span>
                    <span><strong>${esc(c.actors_proposed || 0)}</strong> actors proposed</span>
                    <span><strong>${esc(c.relationships_proposed || 0)}</strong> relationships proposed</span>
                    <span><strong>${esc(c.unresolved_gaps || 0)}</strong> unresolved gaps</span>
                </div>
                <h4>Research Plan &amp; Tasks (${tasks.length})</h4>
                ${tasksHtml}
                <h4 style="margin-top:16px;">Evidence Gaps (${gaps.length})</h4>
                ${gapsHtml}
                <h4 style="margin-top:16px;">Competing Accounts &amp; Contradictions (${contradictions.length})</h4>
                ${contraHtml}
                <h4 style="margin-top:16px;">Graph Projection Eligibility &amp; Blocked Candidates (Phase A9)</h4>
                <p class="cci-muted">Automated pipeline verification is kept strictly separate from human validation (NOT_REVIEWED until reviewed). Blocked and ambiguous candidates are never projected as established graph facts.</p>
                <div class="cci-summary-strip" style="margin-bottom:10px;">
                    <span><strong>${esc(projSummary.relationships_eligible_verified || 0)}</strong> pipeline-verified</span>
                    <span><strong>${esc(projSummary.relationships_provisional || 0)}</strong> provisional</span>
                    <span><strong>${esc(projSummary.relationships_allegation || 0)}</strong> allegations</span>
                    <span><strong>${esc(projSummary.relationships_disputed || 0)}</strong> disputed</span>
                    <span><strong>${esc(projSummary.relationships_historical || 0)}</strong> historical</span>
                    <span><strong>${esc(blockedActors.length)}</strong> blocked/ambiguous actors</span>
                    <span><strong>${esc(blockedRels.length)}</strong> blocked/unverified relationships</span>
                </div>
                <h4 style="margin-top:16px;">Data Sources &amp; Freshness (Phase A10)</h4>
                <p class="cci-muted">External APIs supply candidate information only; every record is evaluated through verification. Stored evidence: <strong>${esc(cov.postgres_evidence_total || 0)}</strong> &bull; External API evidence: <strong>${esc(cov.external_api_evidence_count || 0)}</strong> &bull; Clusters: <strong>${esc(cov.distinct_syndication_clusters || 0)}</strong></p>
                ${
                    providers.length
                        ? `<ul class="cci-list">${providers
                              .map(
                                  (p) =>
                                      `<li><strong>${esc(p.provider_name)}</strong> (${esc(p.provider_category)}) &mdash; <em>${esc(p.operational_state || p.health_status)}</em>${p.is_scheduled ? " [Scheduled]" : " [Unscheduled]"} &bull; Retrieved: ${esc(p.records_retrieved_total || 0)}${p.missing_credentials && p.missing_credentials.length ? ` &bull; Missing env: ${esc(p.missing_credentials.join(", "))}` : ""}</li>`
                              )
                              .join("")}</ul>`
                        : `<p class="cci-muted">Provider health telemetry unavailable.</p>`
                }
                <h4 style="margin-top:16px;">Iteration Trace (${iterations.length})</h4>
                ${
                    iterations.length
                        ? `<ul class="cci-list">${iterations
                              .map(
                                  (it) =>
                                      `<li><strong>#${esc(it.iteration_number)}</strong> [${esc(it.retrieval_method)}] ${esc(it.research_question)} &mdash; <em>${esc(it.termination_reason)}</em></li>`
                              )
                              .join("")}</ul>`
                        : `<p class="cci-muted">No iterations logged yet.</p>`
                }
            `;

            const runBtn = $("cci-run-autonomous-btn");
            if (runBtn) {
                runBtn.addEventListener("click", async () => {
                    runBtn.disabled = true;
                    runBtn.textContent = "Running...";
                    try {
                        await apiJson(`${API_BASE}/${encodeURIComponent(invId)}/autonomous-run/`, {
                            method: "POST",
                            body: JSON.stringify({}),
                        });
                        await refreshActiveInvestigation();
                    } catch (err) {
                        box.insertAdjacentHTML("afterbegin", `<p class="cci-form-error">${esc(err.message)}</p>`);
                    } finally {
                        runBtn.disabled = false;
                        runBtn.textContent = "Run Grounded Research Pass";
                    }
                });
            }
        } catch (err) {
            box.innerHTML = `<p class="cci-muted">Research activity unavailable: ${esc(err.message)}</p>`;
        }
    }

    async function loadReviewWorkspace(invId, selectedDim = "CLAIM_VERIFICATION", selectedStatus = "") {
        const box = $("cci-review-container");
        if (!box) return;
        try {
            const [dash, queue] = await Promise.all([
                apiJson(`/api/conflict-corridor/review/dashboard/?investigation_id=${encodeURIComponent(invId)}`),
                apiJson(
                    `/api/conflict-corridor/review/queue/?investigation_id=${encodeURIComponent(invId)}&dimension=${encodeURIComponent(selectedDim)}&review_status=${encodeURIComponent(selectedStatus)}&page_size=15`
                ),
            ]);
            const s = dash.summary || {};
            const dims = dash.dimensions || [];
            const items = queue.items || [];
            const guidance = queue.guidance || {};

            const dimOpts = dims
                .map(
                    (d) =>
                        `<option value="${esc(d.dimension)}"${d.dimension === selectedDim ? " selected" : ""}>${esc(d.title)} (${esc(d.human_annotations)}/${esc(d.available_records)})</option>`
                )
                .join("");

            const queueHtml = items.length
                ? `<ul class="cci-list">${items
                      .map(
                          (it) =>
                              `<li style="margin-bottom:8px;">
                                <strong>[${esc(it.review_status)}]</strong> ${esc(it.title)}
                                <span class="cci-muted">(${esc(it.era)} &bull; Pipeline: ${esc(it.pipeline_status)})</span>
                                <button type="button" class="cci-btn cci-btn-sm" data-review-open="${esc(it.record_type)}:${esc(it.record_id)}">Inspect &amp; Review</button>
                              </li>`
                      )
                      .join("")}</ul>`
                : `<p class="cci-muted">No reviewable items match the current dimension and status filter.</p>`;

            box.innerHTML = `
                <div style="margin-bottom:12px;">
                    <strong>Human Review &amp; Evaluation Workspace (Phase A11)</strong>
                    <div class="cci-muted">${esc(dash.calibration_policy || "")}</div>
                </div>
                <div class="cci-summary-strip" style="margin-bottom:14px;">
                    <span><strong>${esc(s.total_eligible_items || 0)}</strong> eligible items</span>
                    <span><strong>${esc(s.benchmark_items_count || 0)}</strong> benchmark items</span>
                    <span><strong>${esc(s.awaiting_review || 0)}</strong> awaiting review</span>
                    <span><strong>${esc(s.awaiting_second_review || 0)}</strong> awaiting 2nd review</span>
                    <span><strong>${esc(s.disagreements || 0)}</strong> disagreements</span>
                    <span><strong>${esc(s.adjudicated || 0)}</strong> adjudicated</span>
                </div>
                <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px;">
                    <label for="cci-rev-dim">Dimension:</label>
                    <select id="cci-rev-dim" class="cci-select cci-select-sm">${dimOpts}</select>
                    <label for="cci-rev-status">Status:</label>
                    <select id="cci-rev-status" class="cci-select cci-select-sm">
                        <option value=""${selectedStatus === "" ? " selected" : ""}>All</option>
                        <option value="AWAITING_REVIEW"${selectedStatus === "AWAITING_REVIEW" ? " selected" : ""}>Awaiting Review</option>
                        <option value="AWAITING_SECOND_REVIEW"${selectedStatus === "AWAITING_SECOND_REVIEW" ? " selected" : ""}>Awaiting 2nd Review</option>
                        <option value="DISAGREED"${selectedStatus === "DISAGREED" ? " selected" : ""}>Disagreements</option>
                        <option value="ADJUDICATED"${selectedStatus === "ADJUDICATED" ? " selected" : ""}>Adjudicated</option>
                    </select>
                </div>
                <div class="cci-muted" style="margin-bottom:12px;">
                    <strong>Guidance:</strong> ${esc(guidance.evaluates || "")} <em>Caution: ${esc(guidance.caution || "")}</em>
                </div>
                <h4>Review Queue (${esc(queue.total || 0)})</h4>
                ${queueHtml}
                <div id="cci-review-detail-box" style="margin-top:14px;"></div>
            `;

            const dimSel = $("cci-rev-dim");
            const stSel = $("cci-rev-status");
            if (dimSel) dimSel.addEventListener("change", () => loadReviewWorkspace(invId, dimSel.value, stSel.value));
            if (stSel) stSel.addEventListener("change", () => loadReviewWorkspace(invId, dimSel.value, stSel.value));

            box.querySelectorAll("[data-review-open]").forEach((btn) => {
                btn.addEventListener("click", async () => {
                    const [rt, rid] = btn.dataset.reviewOpen.split(":");
                    const detailBox = $("cci-review-detail-box");
                    detailBox.innerHTML = `<p class="cci-muted">Loading original source evidence...</p>`;
                    try {
                        const det = await apiJson(
                            `/api/conflict-corridor/review/item/${encodeURIComponent(invId)}/${encodeURIComponent(rt)}/${encodeURIComponent(rid)}/?dimension=${encodeURIComponent(selectedDim)}`
                        );
                        const fbOpts = (det.feedback_options || [])
                            .map((f) => `<option value="${esc(f)}">${esc(f)}</option>`)
                            .join("");
                        const renderStructuredObject = (obj) => {
                            if (obj == null) return `<p class="cci-muted">None recorded.</p>`;
                            if (typeof obj !== "object") return `<p>${esc(String(obj))}</p>`;
                            if (Array.isArray(obj)) {
                                if (!obj.length) return `<p class="cci-muted">None recorded.</p>`;
                                return `<ul class="cci-list">${obj
                                    .map((entry) =>
                                        typeof entry === "object" && entry !== null
                                            ? `<li>${renderStructuredObject(entry)}</li>`
                                            : `<li>${esc(String(entry))}</li>`
                                    )
                                    .join("")}</ul>`;
                            }
                            const entries = Object.entries(obj).filter(([, v]) => v !== null && v !== undefined && v !== "");
                            if (!entries.length) return `<p class="cci-muted">No fields recorded.</p>`;
                            return `<dl class="wp-review-kv">${entries
                                .map(([k, v]) => {
                                    const label = k.replace(/_/g, " ");
                                    let valHtml;
                                    if (typeof v === "string" && /^https?:\/\//i.test(v)) {
                                        valHtml = `<a href="${esc(v)}" target="_blank" rel="noopener noreferrer">${esc(v)}</a>`;
                                    } else if (Array.isArray(v)) {
                                        valHtml = v.length
                                            ? v
                                                  .map((x) =>
                                                      typeof x === "object" && x !== null
                                                          ? renderStructuredObject(x)
                                                          : esc(String(x))
                                                  )
                                                  .join(", ")
                                            : `<span class="cci-muted">None</span>`;
                                    } else if (typeof v === "object") {
                                        valHtml = renderStructuredObject(v);
                                    } else {
                                        valHtml = esc(String(v));
                                    }
                                    return `<div class="wp-review-kv-row"><dt>${esc(label)}</dt><dd>${valHtml}</dd></div>`;
                                })
                                .join("")}</dl>`;
                        };

                        detailBox.innerHTML = `
                            <div class="wp-review-card">
                                <div class="wp-review-head">
                                    <h4>Evidence-First Inspection (${esc(rt.toUpperCase())} #${esc(rid)})</h4>
                                    <span class="cci-badge">Dimension: ${esc(selectedDim)}</span>
                                </div>
                                <div class="wp-review-grid">
                                    <section class="wp-review-panel">
                                        <h5 class="wp-review-panel-title">What the Source Explicitly Says</h5>
                                        ${renderStructuredObject(det.what_source_explicitly_says)}
                                    </section>
                                    <section class="wp-review-panel">
                                        <h5 class="wp-review-panel-title">What the Automated System Inferred</h5>
                                        ${renderStructuredObject(det.what_system_inferred)}
                                    </section>
                                </div>
                                <div class="wp-review-unknowns">
                                    <strong>What Remains Unknown:</strong> ${esc((det.what_remains_unknown || []).join("; ") || "None noted")}
                                </div>
                                ${det.peer_reviews_hidden_for_blind_isolation ? `<div class="wp-review-blind-note"><strong>Blind Review Active:</strong> Prior peer reviewer outcomes are hidden until you submit your independent review.</div>` : ""}
                                <form id="cci-review-submit-form" style="margin-top:10px;display:grid;gap:8px;">
                                    <div style="display:flex;gap:8px;flex-wrap:wrap;">
                                        <select id="cci-rev-outcome" class="cci-select cci-select-sm" aria-label="Review outcome" required>
                                            <option value="CORRECT">CORRECT</option>
                                            <option value="INCORRECT">INCORRECT</option>
                                            <option value="PARTIALLY_CORRECT">PARTIALLY_CORRECT</option>
                                            <option value="UNCERTAIN">UNCERTAIN</option>
                                            <option value="NOT_APPLICABLE">NOT_APPLICABLE</option>
                                        </select>
                                        <select id="cci-rev-specific" class="cci-select cci-select-sm" aria-label="Specific diagnostic label">${fbOpts}</select>
                                    </div>
                                    <textarea id="cci-rev-rationale" class="cci-input" rows="2" placeholder="Mandatory written rationale explaining your assessment against the source evidence..." required></textarea>
                                    <button type="submit" class="cci-btn cci-btn-sm cci-btn-primary">Submit Independent Review</button>
                                </form>
                                <div id="cci-rev-feedback-msg" class="cci-muted" style="margin-top:6px;"></div>
                                <details class="wp-review-raw">
                                    <summary>Inspect raw JSON payload (technical)</summary>
                                    <pre>${esc(JSON.stringify({ what_source_explicitly_says: det.what_source_explicitly_says, what_system_inferred: det.what_system_inferred }, null, 2))}</pre>
                                </details>
                            </div>
                        `;
                        const frm = $("cci-review-submit-form");
                        if (frm) {
                            frm.addEventListener("submit", async (ev) => {
                                ev.preventDefault();
                                const msg = $("cci-rev-feedback-msg");
                                try {
                                    await apiJson("/api/conflict-corridor/review/annotate/", {
                                        method: "POST",
                                        body: JSON.stringify({
                                            investigation_id: invId,
                                            record_type: rt,
                                            record_id: Number(rid),
                                            dimension: selectedDim,
                                            label: $("cci-rev-outcome").value,
                                            specific_label: $("cci-rev-specific").value,
                                            rationale: $("cci-rev-rationale").value,
                                        }),
                                    });
                                    msg.textContent = "Independent review recorded.";
                                    await loadReviewWorkspace(invId, selectedDim, selectedStatus);
                                } catch (err) {
                                    if (/sign in|authorized|permission|403/i.test(err.message || "")) {
                                        msg.innerHTML = `${esc(err.message)} <a href="/accounts/login/?next=%2Fconflict-corridor%2F%23review" style="font-weight:600; text-decoration:underline;">Sign in as an authorized reviewer</a>`;
                                    } else {
                                        msg.textContent = err.message;
                                    }
                                }
                            });
                        }
                    } catch (err) {
                        detailBox.innerHTML = `<p class="cci-form-error">${esc(err.message)}</p>`;
                    }
                });
            });
        } catch (err) {
            box.innerHTML = `<p class="cci-muted">Review workspace unavailable: ${esc(err.message)}</p>`;
        }
    }

    async function init() {
        bindEvents();
        window.addEventListener("hashchange", () => {
            if (window.location.hash === "#review") {
                switchTab("review");
            }
        });
        await loadTerritories();
        await loadSavedInvestigations(true);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
