/**
 * CureConflict Dashboard Controller & Analytics Engine
 */

document.addEventListener("DOMContentLoaded", () => {
    // State Store
    const state = {
        currentPairCode: "IND-PAK",
        currentPairId: 2,
        currentCategory: "ALL",
        pairsData: {},
        liveEvents: null,
        shapChart: null,
        trendChart: null,
    };

    // Pre-calculated verified strategic matrices and SHAP baselines for pairs
    const strategicKnowledgeBase = {
        "IND-PAK": {
            playerA: "India",
            playerB: "Pakistan",
            goldsteinAvg: -3.42,
            goldsteinBadge: "Moderate Tension",
            riskProb: 42.8,
            confidenceInterval: "[34.5% – 51.2%]",
            nashType: "Pure Strategy",
            nashState: "(Escalate, Escalate)",
            nashDesc: "Security Dilemma / Standoff",
            matrix: {
                labels: ["De-escalate", "Escalate"],
                scores: [
                    [{ a: 4.5, b: 4.5, desc: "Mutual De-escalation (Pareto Optimal)" }, { a: -6.0, b: 7.0, desc: "Sucker's Payoff / Advantage" }],
                    [{ a: 7.0, b: -6.0, desc: "Advantage / Sucker's Payoff" }, { a: -3.5, b: -3.5, desc: "Mutual Deterrence / Standoff", isEq: true }]
                ]
            },
            explanation: "Strict dominant strategy equilibrium detected at <strong>(Escalate, Escalate)</strong>. Neither actor can unilaterally improve their payoff without verified bilateral de-escalation guarantees.",
            drivers: ["LoC Ceasefire Breaches (+1.8)", "Bilateral Trade Friction (+0.9)", "Diplomatic Retaliation Rhetoric (+2.1)"],
            shap: {
                features: ["LoC Fire Rate", "Diplomatic Rhetoric", "Defense Spending Ratio", "Cross-Border Trade", "UN Speech Sentiment"],
                values: [0.18, 0.14, 0.08, -0.05, -0.03]
            },
            trend: [-2.1, -2.8, -3.5, -4.1, -3.8, -3.2, -3.4, -3.9, -4.5, -3.42]
        },
        "CHN-IND": {
            playerA: "China",
            playerB: "India",
            goldsteinAvg: -1.85,
            goldsteinBadge: "Managed Friction",
            riskProb: 28.4,
            confidenceInterval: "[21.0% – 36.8%]",
            nashType: "Mixed Strategy",
            nashState: "[0.65 De-esc, 0.35 Esc]",
            nashDesc: "Border Patrol Probe & Balance",
            matrix: {
                labels: ["De-escalate", "Escalate"],
                scores: [
                    [{ a: 5.0, b: 5.0, desc: "Bilateral Trade Primacy", isEq: true }, { a: -4.0, b: 6.0, desc: "Border Incursion Friction" }],
                    [{ a: 6.5, b: -4.5, desc: "LAC Stand-off Advantage" }, { a: -5.0, b: -5.0, desc: "Economic Decoupling Loss" }]
                ]
            },
            explanation: "Mixed strategy equilibrium favoring economic cooperation with periodic tactical LAC deterrence probes.",
            drivers: ["Bilateral Trade Volume ($136B)", "LAC Infrastructure Build-up (+1.2)", "BRICS Diplomatic Channels (+1.5)"],
            shap: {
                features: ["LAC Infrastructure", "Tech Import Restrictions", "Trade Volume", "Diplomatic Meetings", "Ocean Patrols"],
                values: [0.12, 0.09, -0.15, -0.08, 0.04]
            },
            trend: [-0.5, -1.2, -1.0, -2.4, -1.8, -1.5, -2.0, -1.7, -1.9, -1.85]
        },
        "RUS-UKR": {
            playerA: "Russia",
            playerB: "Ukraine",
            goldsteinAvg: -8.70,
            goldsteinBadge: "Active War",
            riskProb: 94.2,
            confidenceInterval: "[89.5% – 98.0%]",
            nashType: "Pure Strategy",
            nashState: "(Escalate, Escalate)",
            nashDesc: "High-Intensity Attrition War",
            matrix: {
                labels: ["Negotiate", "Mobilize/Strike"],
                scores: [
                    [{ a: 1.0, b: 2.0, desc: "Ceasefire (Low Trust)" }, { a: -8.0, b: 8.0, desc: "Unilateral Territorial Cession" }],
                    [{ a: 8.0, b: -8.0, desc: "Total Tactical Breakthrough" }, { a: -7.5, b: -7.5, desc: "War of Attrition", isEq: true }]
                ]
            },
            explanation: "Severe war equilibrium at <strong>(Mobilize/Strike, Mobilize/Strike)</strong>. Zero-sum payoff structure with high barrier to unilateral ceasefire.",
            drivers: ["Artillery Shell Expenditure", "Western Defense Aid Deliveries", "Sanctions Intensity Index"],
            shap: {
                features: ["Frontline Shell Rate", "Western Aid Package", "Sanctions Pressure", "Drone Attacks", "Black Sea Fleet Movements"],
                values: [0.32, 0.28, 0.15, 0.12, 0.07]
            },
            trend: [-7.5, -8.2, -8.9, -9.1, -8.4, -8.8, -9.0, -8.6, -8.9, -8.70]
        },
        "ISR-PSE": {
            playerA: "Israel",
            playerB: "Palestine",
            goldsteinAvg: -7.95,
            goldsteinBadge: "Active Conflict",
            riskProb: 88.6,
            confidenceInterval: "[81.2% – 93.5%]",
            nashType: "Pure Strategy",
            nashState: "(Escalate, Escalate)",
            nashDesc: "Urban Warfare & Regional Flare",
            matrix: {
                labels: ["De-escalate", "Strike"],
                scores: [
                    [{ a: 2.0, b: 2.0, desc: "Hostage Deal / Humanitarian Pause" }, { a: -9.0, b: 6.0, desc: "Surprise Infiltration Attack" }],
                    [{ a: 7.0, b: -9.0, desc: "Extensive Air & Ground Campaign" }, { a: -6.5, b: -6.5, desc: "Protracted Urban Conflict", isEq: true }]
                ]
            },
            explanation: "Asymmetric conflict equilibrium with existential deterrence calculations dominating policy choices.",
            drivers: ["Urban Combat Intensity", "Hostage Negotiations", "Regional Proxy Escalation (Red Sea/Lebanon)"],
            shap: {
                features: ["Rocket Fire & Strikes", "Regional Proxy Infiltration", "Humanitarian Aid Level", "UN Security Council Res", "Border Clashes"],
                values: [0.29, 0.22, -0.11, -0.04, 0.16]
            },
            trend: [-6.8, -7.4, -8.5, -8.1, -7.8, -8.6, -8.2, -7.9, -8.3, -7.95]
        }
    };

    // Fallback Demonstrative Processed Events
    const mockEventsDatabase = [
        {
            id: 101,
            title: "Foreign Ministry issues stern response over border surveillance drone sighting near LoC",
            category: "DIPLOMACY",
            cameo_code: "042",
            goldstein_score: -3.2,
            sentiment_score: -0.45,
            primary_territory_code: "IND",
            secondary_territory_code: "PAK",
            entities_detected: ["Ministry of External Affairs", "Islamabad", "Line of Control"],
            processed_at: "2 hours ago",
            source_name: "GDELT 2.0 Events"
        },
        {
            id: 102,
            title: "Border Security Forces intercept infiltration attempt along Kupwara sector",
            category: "MILITARY",
            cameo_code: "193",
            goldstein_score: -7.5,
            sentiment_score: -0.82,
            primary_territory_code: "IND",
            secondary_territory_code: "PAK",
            entities_detected: ["BSF", "Kupwara", "Pakistani Rangers"],
            processed_at: "6 hours ago",
            source_name: "GDELT 2.0 Events"
        },
        {
            id: 103,
            title: "Special envoys hold closed-door Indus Water Treaty commissioner meeting in Lahore",
            category: "POLITICS",
            cameo_code: "020",
            goldstein_score: 3.4,
            sentiment_score: 0.35,
            primary_territory_code: "PAK",
            secondary_territory_code: "IND",
            entities_detected: ["Indus Commission", "Lahore", "Water Resources Dept"],
            processed_at: "14 hours ago",
            source_name: "GDELT 2.0 Events"
        },
        {
            id: 104,
            title: "Chamber of Commerce advocates for reopening cross-border trade route at Attari-Wagah",
            category: "BUSINESS",
            cameo_code: "031",
            goldstein_score: 2.8,
            sentiment_score: 0.40,
            primary_territory_code: "IND",
            secondary_territory_code: "PAK",
            entities_detected: ["FICCI", "Attari-Wagah Border", "Amritsar"],
            processed_at: "1 day ago",
            source_name: "GDELT 2.0 Events"
        },
        {
            id: 105,
            title: "Military commanders hold 21st round of Corps Commander Talks along Eastern Ladakh LAC",
            category: "MILITARY",
            cameo_code: "020",
            goldstein_score: 1.5,
            sentiment_score: 0.15,
            primary_territory_code: "IND",
            secondary_territory_code: "CHN",
            entities_detected: ["Indian Army", "PLA", "Chushul-Moldo"],
            processed_at: "1 day ago",
            source_name: "GDELT 2.0 Events"
        },
        {
            id: 106,
            title: "Customs department uncovers cross-border narcotics transit syndicate in Punjab border village",
            category: "CRIME",
            cameo_code: "100",
            goldstein_score: -4.0,
            sentiment_score: -0.60,
            primary_territory_code: "IND",
            secondary_territory_code: "PAK",
            entities_detected: ["Punjab Police", "Fazilka", "Narcotics Control Bureau"],
            processed_at: "2 days ago",
            source_name: "GDELT 2.0 Events"
        }
    ];

    // Initialize UI
    function init() {
        setupPairTabs();
        setupCategoryFilters();
        setupApiExplorer();
        renderDashboard(state.currentPairCode);
        fetchLiveApiData();
    }

    // Setup Pair Tab Click Handlers
    function setupPairTabs() {
        const tabs = document.querySelectorAll(".pair-tab");
        tabs.forEach(tab => {
            tab.addEventListener("click", () => {
                tabs.forEach(t => t.classList.remove("active"));
                tab.classList.add("active");
                const pairCode = tab.dataset.pair;
                state.currentPairCode = pairCode;
                state.currentPairId = tab.dataset.pairId;
                renderDashboard(pairCode);
            });
        });
    }

    // Setup Category Filters
    function setupCategoryFilters() {
        const filterBtns = document.querySelectorAll(".cat-filter-btn");
        filterBtns.forEach(btn => {
            btn.addEventListener("click", () => {
                filterBtns.forEach(b => b.classList.remove("active"));
                btn.classList.add("active");
                state.currentCategory = btn.dataset.category;
                renderEventsFeed();
            });
        });
    }

    // Render Dashboard for active pair
    function renderDashboard(pairCode) {
        const data = strategicKnowledgeBase[pairCode] || strategicKnowledgeBase["IND-PAK"];
        
        // Update KPIs
        document.getElementById("kpi-goldstein-val").textContent = data.goldsteinAvg > 0 ? `+${data.goldsteinAvg}` : `${data.goldsteinAvg}`;
        document.getElementById("kpi-goldstein-badge").textContent = data.goldsteinBadge;
        document.getElementById("kpi-risk-val").textContent = `${data.riskProb}%`;
        document.getElementById("kpi-risk-ci").textContent = data.confidenceInterval;
        document.getElementById("kpi-risk-bar").style.width = `${data.riskProb}%`;
        
        document.getElementById("kpi-nash-type").textContent = data.nashType;
        document.getElementById("kpi-nash-state").textContent = data.nashState;
        document.getElementById("kpi-nash-sub").textContent = data.nashDesc;

        // Update Matrix Header
        document.getElementById("player-a-name").textContent = `Player A (${data.playerA})`;
        document.getElementById("player-b-name").textContent = `Player B (${data.playerB})`;

        // Update Matrix Grid Cells
        const cells = [
            { id: "cell-0-0", data: data.matrix.scores[0][0] },
            { id: "cell-0-1", data: data.matrix.scores[0][1] },
            { id: "cell-1-0", data: data.matrix.scores[1][0] },
            { id: "cell-1-1", data: data.matrix.scores[1][1] },
        ];

        cells.forEach(c => {
            const el = document.getElementById(c.id);
            if (el && c.data) {
                const payoffA = el.querySelector(".payoff-a");
                const payoffB = el.querySelector(".payoff-b");
                const desc = el.querySelector(".cell-desc");
                if (payoffA) payoffA.textContent = c.data.a > 0 ? `+${c.data.a}` : `${c.data.a}`;
                if (payoffB) payoffB.textContent = c.data.b > 0 ? `+${c.data.b}` : `${c.data.b}`;
                if (desc) desc.textContent = c.data.desc;
                
                if (c.data.isEq) {
                    el.classList.add("equilibrium-cell");
                } else {
                    el.classList.remove("equilibrium-cell");
                }
            }
        });

        // Update Equilibrium Insights
        document.getElementById("equilibrium-explanation").innerHTML = data.explanation;

        // Render SHAP Chart
        renderShapChart(data.shap);

        // Render Tension Trend
        renderTrendChart(data.trend);

        // Render Events
        renderEventsFeed();
    }

    // Render SHAP Horizontal Bar Chart
    function renderShapChart(shapData) {
        const ctx = document.getElementById("shap-chart");
        if (!ctx) return;

        if (state.shapChart) {
            state.shapChart.destroy();
        }

        const backgroundColors = shapData.values.map(val => val >= 0 ? "rgba(239, 68, 68, 0.75)" : "rgba(16, 185, 129, 0.75)");
        const borderColors = shapData.values.map(val => val >= 0 ? "#ef4444" : "#10b981");

        state.shapChart = new Chart(ctx, {
            type: "bar",
            data: {
                labels: shapData.features,
                datasets: [{
                    label: "SHAP Impact on Risk",
                    data: shapData.values,
                    backgroundColor: backgroundColors,
                    borderColor: borderColors,
                    borderWidth: 1,
                    borderRadius: 4
                }]
            },
            options: {
                indexAxis: "y",
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: (ctx) => ` Impact: ${ctx.parsed.x > 0 ? '+' : ''}${ctx.parsed.x.toFixed(3)} SHAP value`
                        }
                    }
                },
                scales: {
                    x: {
                        grid: { color: "rgba(255, 255, 255, 0.05)" },
                        ticks: { color: "#94a3b8", font: { family: "'JetBrains Mono'" } }
                    },
                    y: {
                        grid: { display: false },
                        ticks: { color: "#e2e8f0", font: { family: "'Inter'", weight: "600", size: 11 } }
                    }
                }
            }
        });
    }

    // Render 30-Day Tension Index Chart
    function renderTrendChart(trendPoints) {
        const ctx = document.getElementById("tension-trend-chart");
        if (!ctx) return;

        if (state.trendChart) {
            state.trendChart.destroy();
        }

        const labels = Array.from({ length: trendPoints.length }, (_, i) => `D-${trendPoints.length - i}`);

        state.trendChart = new Chart(ctx, {
            type: "line",
            data: {
                labels: labels,
                datasets: [{
                    label: "Goldstein Index",
                    data: trendPoints,
                    borderColor: "#f59e0b",
                    backgroundColor: "rgba(245, 158, 11, 0.12)",
                    borderWidth: 2.5,
                    tension: 0.35,
                    fill: true,
                    pointBackgroundColor: "#f59e0b",
                    pointRadius: 3,
                    pointHoverRadius: 6
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false }
                },
                scales: {
                    x: {
                        grid: { color: "rgba(255, 255, 255, 0.04)" },
                        ticks: { color: "#64748b", font: { family: "'JetBrains Mono'", size: 10 } }
                    },
                    y: {
                        min: -10,
                        max: 5,
                        grid: { color: "rgba(255, 255, 255, 0.04)" },
                        ticks: { color: "#94a3b8", font: { family: "'JetBrains Mono'", size: 10 } }
                    }
                }
            }
        });
    }

    // Render Event Stream Cards
    function renderEventsFeed() {
        const feedContainer = document.getElementById("events-feed-list");
        if (!feedContainer) return;

        // Filter events by territory pair and category
        const pairTerritories = state.currentPairCode.split("-");
        const sourceEvents = state.liveEvents && state.liveEvents.length > 0 ? state.liveEvents : mockEventsDatabase;
        let filtered = sourceEvents.filter(ev => {
            const matchesPair = pairTerritories.includes(ev.primary_territory_code) || pairTerritories.includes(ev.secondary_territory_code);
            const matchesCat = state.currentCategory === "ALL" || ev.category === state.currentCategory;
            return matchesPair && matchesCat;
        });

        if (filtered.length === 0) {
            // Fallback to all matching category
            filtered = sourceEvents.filter(ev => state.currentCategory === "ALL" || ev.category === state.currentCategory);
        }

        feedContainer.innerHTML = filtered.map(ev => `
            <div class="event-card">
                <div class="event-card-header">
                    <span class="event-cat-badge cat-${ev.category}">${ev.category}</span>
                    <span class="event-timestamp">${ev.processed_at}</span>
                </div>
                <div class="event-title">${ev.title}</div>
                <div class="event-meta-row">
                    <div class="event-entities">
                        ${(ev.entities_detected || []).map(ent => `<span class="entity-chip">${ent}</span>`).join("")}
                    </div>
                    <div class="event-scores">
                        <span class="${ev.goldstein_score >= 0 ? 'score-tag-pos' : 'score-tag-neg'} font-mono">GS: ${ev.goldstein_score > 0 ? '+' : ''}${ev.goldstein_score}</span>
                        <span class="score-tag-neg font-mono">CAMEO: ${ev.cameo_code}</span>
                    </div>
                </div>
            </div>
        `).join("");
    }

    // Live API Explorer Handler
    function setupApiExplorer() {
        const select = document.getElementById("api-endpoint-select");
        const sendBtn = document.getElementById("api-send-btn");
        const display = document.getElementById("api-json-display");
        const statusEl = document.getElementById("api-res-status");
        const timeEl = document.getElementById("api-res-time");

        async function executeQuery() {
            const endpoint = select.value;
            display.textContent = "// Querying REST endpoint...";
            statusEl.textContent = "FETCHING...";
            
            const res = await window.CureConflictAPI.request(endpoint);
            timeEl.textContent = `${res.duration}ms`;
            
            if (res.error) {
                statusEl.textContent = `ERROR ${res.status}`;
                statusEl.className = "font-mono text-xs text-danger";
                display.textContent = JSON.stringify({ error: res.error }, null, 2);
            } else {
                statusEl.textContent = `STATUS ${res.status} OK`;
                statusEl.className = "font-mono text-xs text-success";
                display.textContent = JSON.stringify(res.data, null, 2);
            }
        }

        if (sendBtn) {
            sendBtn.addEventListener("click", executeQuery);
        }

        // Trigger initial preview query
        executeQuery();
    }

    // Connect to Django Backend and sync live numbers from PostgreSQL
    async function fetchLiveApiData() {
        try {
            const [terrRes, eventsRes, matricesRes, risksRes] = await Promise.all([
                window.CureConflictAPI.getTerritories(),
                window.CureConflictAPI.getEvents(),
                window.CureConflictAPI.getPayoffMatrices(),
                window.CureConflictAPI.getRiskScores(),
            ]);

            if (terrRes.data && terrRes.data.count !== undefined) {
                const latencyEl = document.getElementById("system-latency");
                if (latencyEl) latencyEl.textContent = `${terrRes.duration}ms`;
            }

            // 1. Hydrate Live Events from PostgreSQL
            if (eventsRes.data && eventsRes.data.results && eventsRes.data.results.length > 0) {
                state.liveEvents = eventsRes.data.results.map(ev => ({
                    id: ev.id,
                    title: ev.raw_event_title || `Event #${ev.id}`,
                    category: ev.category || "OTHER",
                    cameo_code: ev.cameo_code || "N/A",
                    goldstein_score: ev.goldstein_score !== null ? ev.goldstein_score : (ev.sentiment_score ? +(ev.sentiment_score * 5).toFixed(1) : 0.0),
                    sentiment_score: ev.sentiment_score || 0.0,
                    primary_territory_code: ev.primary_territory_code || "N/A",
                    secondary_territory_code: ev.secondary_territory_code || "N/A",
                    entities_detected: (ev.entities_detected || []).slice(0, 4).map(e => typeof e === "string" ? e : e.text),
                    processed_at: ev.processed_at ? new Date(ev.processed_at).toLocaleString() : "Recent",
                }));
            }

            // 2. Hydrate Live Game Theory Payoff Matrices
            if (matricesRes.data && matricesRes.data.results) {
                matricesRes.data.results.forEach(mat => {
                    const pairKey = mat.pair_label ? mat.pair_label.replace(" <-> ", "-") : null;
                    if (pairKey && strategicKnowledgeBase[pairKey]) {
                        const kb = strategicKnowledgeBase[pairKey];
                        if (mat.matrix_a && mat.matrix_b) {
                            kb.matrix.scores = [
                                [
                                    { a: mat.matrix_a[0][0], b: mat.matrix_b[0][0], desc: "Mutual De-escalation" },
                                    { a: mat.matrix_a[0][1], b: mat.matrix_b[0][1], desc: "Sucker's Payoff / Advantage" }
                                ],
                                [
                                    { a: mat.matrix_a[1][0], b: mat.matrix_b[1][0], desc: "Advantage / Sucker's Payoff" },
                                    { a: mat.matrix_a[1][1], b: mat.matrix_b[1][1], desc: "Mutual Deterrence / Standoff", isEq: true }
                                ]
                            ];
                        }
                        if (mat.equilibria && mat.equilibria.length > 0) {
                            const eq = mat.equilibria[0];
                            kb.nashType = eq.equilibrium_type === "PURE" ? "Pure Strategy" : "Mixed Strategy";
                            kb.explanation = eq.interpretation;
                        }
                    }
                });
            }

            // 3. Hydrate Live ML Risk Scores & SHAP Waterfall
            if (risksRes.data && risksRes.data.results) {
                risksRes.data.results.forEach(risk => {
                    const pairKey = risk.pair_label ? risk.pair_label.replace(" <-> ", "-") : null;
                    if (pairKey && strategicKnowledgeBase[pairKey]) {
                        const kb = strategicKnowledgeBase[pairKey];
                        kb.riskProb = +(risk.risk_probability * 100).toFixed(1);
                        if (risk.confidence_lower !== null && risk.confidence_upper !== null) {
                            kb.confidenceInterval = `[${(risk.confidence_lower * 100).toFixed(1)}% – ${(risk.confidence_upper * 100).toFixed(1)}%]`;
                        }
                        if (risk.shap_breakdown && Object.keys(risk.shap_breakdown).length > 0) {
                            kb.shap = {
                                features: Object.keys(risk.shap_breakdown),
                                values: Object.values(risk.shap_breakdown)
                            };
                        }
                    }
                });
            }

            // Re-render dashboard with live PostgreSQL data
            renderDashboard(state.currentPairCode);
        } catch (err) {
            console.warn("Backend sync notice:", err);
        }
    }

    // Start App
    init();
});
