/**
 * CureConflict Interactive Globe & Nation Dashboard Controller
 * Choropleth GDP-per-capita 3D Globe + Nation Profile, Unrest Meter & Live News.
 */
import { scaleSequentialSqrt } from "https://esm.sh/d3-scale";
import { interpolateYlOrRd } from "https://esm.sh/d3-scale-chromatic";

document.addEventListener("DOMContentLoaded", () => {
    const colorScale = scaleSequentialSqrt(interpolateYlOrRd);
    const getVal = feat => (feat.properties.GDP_MD_EST || feat.properties.GDP_MD || 0) / Math.max(1e5, feat.properties.POP_EST || 1e5);

    const state = {
        globe: null,
        countriesGeo: [],
        allNations: [],
        selectedCountry: null,
        hoveredCountry: null,
        newsMode: "country", // 'country' or 'global'
        unrestCache: {},
        cachedRiskScores: [],
        cachedMatrices: [],
        cachedEvents: []
    };

    const drawer = document.getElementById("nation-drawer");
    const closeBtn = document.getElementById("drawer-close-btn");
    const searchInput = document.getElementById("country-search-input");

    const tooltipEl = document.getElementById("globe-hover-tooltip");

    function getUnrestColor(score) {
        if (score <= 30) return "#8FBC8F";
        if (score <= 60) return "#EEDC82";
        if (score <= 85) return "#E2725B";
        return "#CB4154";
    }

    function renderHoverTooltip(name, scoreData) {
        if (!tooltipEl) return;
        const score = scoreData && typeof scoreData.unrest_score === "number" ? scoreData.unrest_score : null;
        const dotColor = score !== null ? getUnrestColor(score) : "#948e82";
        const scoreLabel = score !== null ? `Unrest: ${score}/100` : "Unrest: ...";

        tooltipEl.innerHTML = `
            <span class="tooltip-country-name">${name}</span>
            <span class="tooltip-unrest-pill">
                <span class="tooltip-dot" style="background-color:${dotColor};"></span>
                <span>${scoreLabel}</span>
            </span>
        `;
        tooltipEl.classList.add("visible");
        tooltipEl.setAttribute("aria-hidden", "false");
    }

    // 1. Initialize 3D Globe
    function initGlobe() {
        const container = document.getElementById("globe-viewport");
        if (!container || typeof Globe === "undefined") return;

        container.addEventListener("mousemove", (e) => {
            if (tooltipEl && tooltipEl.classList.contains("visible")) {
                tooltipEl.style.left = `${e.clientX + 16}px`;
                tooltipEl.style.top = `${e.clientY + 16}px`;
            }
        });

        container.addEventListener("mouseleave", () => {
            if (tooltipEl) {
                tooltipEl.classList.remove("visible");
                tooltipEl.setAttribute("aria-hidden", "true");
            }
        });

        const world = Globe()(container)
            .globeImageUrl("//cdn.jsdelivr.net/npm/three-globe/example/img/earth-night.jpg")
            .backgroundImageUrl("//cdn.jsdelivr.net/npm/three-globe/example/img/night-sky.png")
            .lineHoverPrecision(0)
            .polygonAltitude(0.06)
            .polygonCapColor(feat => feat === state.selectedCountry ? "steelblue" : colorScale(getVal(feat)))
            .polygonSideColor(() => "rgba(0, 100, 0, 0.15)")
            .polygonStrokeColor(() => "#111")
            .polygonLabel(() => "")
            .onPolygonHover(hoverD => {
                state.hoveredCountry = hoverD;
                world
                    .polygonAltitude(d => d === hoverD || d === state.selectedCountry ? 0.12 : 0.06)
                    .polygonCapColor(d => d === hoverD || d === state.selectedCountry ? "steelblue" : colorScale(getVal(d)));

                if (!hoverD) {
                    if (tooltipEl) {
                        tooltipEl.classList.remove("visible");
                        tooltipEl.setAttribute("aria-hidden", "true");
                    }
                    return;
                }

                const props = hoverD.properties || {};
                const name = props.ADMIN || props.NAME || "Unknown";
                const iso3 = props.ISO_A3 !== "-99" ? props.ISO_A3 : (props.ADM0_A3 || name);

                if (state.unrestCache[iso3]) {
                    renderHoverTooltip(name, state.unrestCache[iso3]);
                } else {
                    renderHoverTooltip(name, null);
                    fetch(`/api/unrest-score/${encodeURIComponent(iso3)}/`)
                        .then(r => r.ok ? r.json() : null)
                        .then(data => {
                            if (data) {
                                state.unrestCache[iso3] = data;
                                if (state.hoveredCountry === hoverD) {
                                    renderHoverTooltip(name, data);
                                }
                            }
                        })
                        .catch(() => { });
                }
            })
            .polygonsTransitionDuration(300)
            .onPolygonClick(feat => {
                if (feat) selectCountry(feat);
            })
            // Interactive Microstate Labels & Dots Layer (area < 10,000 sq km)
            .labelsData([])
            .labelLat(d => d.latlng[0])
            .labelLng(d => d.latlng[1])
            .labelText(d => d.name)
            .labelSize(0.55)
            .labelDotRadius(0.32)
            .labelColor(() => "#facc15")
            .labelResolution(1)
            .labelAltitude(0.07)
            .onLabelClick(d => {
                if (d) selectNationFromSearch(d);
            });

        world.width(container.clientWidth);
        world.height(container.clientHeight);

        try {
            world.renderer().setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
        } catch (e) { }

        setTimeout(() => {
            try {
                const ctrl = world.controls();
                ctrl.autoRotate = false;
                ctrl.enableZoom = true;
                ctrl.enableDamping = true;
                ctrl.dampingFactor = 0.1;
                ctrl.rotateSpeed = 1.6;
                ctrl.zoomSpeed = 1.2;
            } catch (e) { }
        }, 100);

        window.addEventListener("resize", () => {
            world.width(container.clientWidth);
            world.height(container.clientHeight);
        });

        // Fetch countries GeoJSON (local 50m for fast load, fallback to GitHub)
        fetch("/static/data/ne_50m_admin_0_countries.geojson")
            .then(r => {
                if (!r.ok) throw new Error("Local GeoJSON missing");
                return r.json();
            })
            .catch(() => fetch("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson").then(r => r.json()))
            .then(countries => {
                const filtered = (countries.features || []).filter(d => d.properties.ISO_A2 !== "AQ");
                const maxVal = Math.max(...filtered.map(getVal));
                colorScale.domain([0, maxVal]);

                state.countriesGeo = filtered;
                world.polygonsData(filtered);
            });

        state.globe = world;
    }

    // 1b. Fetch Complete Country & Territory List (all 250 incl. Singapore & Hong Kong) & Populate Microstate Labels Layer
    async function loadAllSovereignNations() {
        try {
            const data = await window.ExternalAPIs.getAllCountries();
            state.allNations = data
                .filter(item => item.name?.common)
                .map(item => ({
                    name: item.name.common,
                    official: item.name?.official || "",
                    iso3: item.cca3 || "",
                    area: typeof item.area === "number" ? item.area : null,
                    latlng: Array.isArray(item.latlng) && item.latlng.length === 2 ? item.latlng : null
                }))
                .sort((a, b) => a.name.localeCompare(b.name));

            // Filter microstates / small island nations (area < 10,000 sq km) for clickable globe dots
            const microstates = state.allNations.filter(
                n => n.area !== null && n.area < 10000 && n.latlng !== null
            );

            if (state.globe && microstates.length > 0) {
                state.globe.labelsData(microstates);
            }
        } catch (err) {
            console.warn("REST Countries list fallback to GeoJSON:", err);
        }
    }

    // Helper: Select a nation from search (supports both GeoJSON polygons & small nations like Singapore)
    function selectNationFromSearch(nation) {
        const isoUpper = (nation.iso3 || "").toUpperCase();
        const nameLower = (nation.name || "").toLowerCase();

        // Check if nation has a polygon in the 110m GeoJSON
        const geoMatch = state.countriesGeo.find(f => {
            const fIso = (f.properties.ISO_A3 !== "-99" ? f.properties.ISO_A3 : f.properties.ADM0_A3 || "").toUpperCase();
            const fAdmin = (f.properties.ADMIN || "").toLowerCase();
            const fName = (f.properties.NAME || "").toLowerCase();
            return (isoUpper && fIso === isoUpper) || fAdmin === nameLower || fName === nameLower;
        });

        if (geoMatch) {
            selectCountry(geoMatch);
            return;
        }

        // Small nation / city-state not in 110m GeoJSON (e.g. Singapore, Monaco, Maldives)
        state.selectedCountry = null;
        if (state.globe) {
            state.globe
                .polygonCapColor(state.globe.polygonCapColor())
                .polygonAltitude(state.globe.polygonAltitude());

            if (nation.latlng) {
                try {
                    state.globe.controls().autoRotate = false;
                    state.globe.pointOfView({ lat: nation.latlng[0], lng: nation.latlng[1], altitude: 1.45 }, 900);
                } catch (e) { }
            }
        }

        state.activeCountryName = nation.name;
        document.getElementById("drawer-country-name").textContent = nation.name;
        document.getElementById("drawer-country-sub").textContent = "Sovereign Nation";
        drawer.classList.add("open");
        drawer.setAttribute("aria-hidden", "false");

        loadNationProfile(nation.iso3, nation.name);
        loadUnrestMeter(nation.iso3, nation.name);
        loadLiveNews(nation.iso3, nation.name);
    }

    // 2. Select Country & Open Sliding Drawer
    async function selectCountry(feature) {
        state.selectedCountry = feature;
        if (state.globe) {
            state.globe
                .polygonCapColor(state.globe.polygonCapColor())
                .polygonAltitude(state.globe.polygonAltitude());

            // Pause rotation & gently focus camera
            try {
                state.globe.controls().autoRotate = false;
                const coords = getCentroid(feature.geometry);
                if (coords) {
                    state.globe.pointOfView({ lat: coords.lat, lng: coords.lng, altitude: 1.85 }, 900);
                }
            } catch (e) { }
        }

        const props = feature.properties || {};
        const name = props.ADMIN || props.NAME || "Unknown";
        const iso3 = props.ISO_A3 !== "-99" ? props.ISO_A3 : (props.ADM0_A3 || "");
        state.activeCountryName = name;

        document.getElementById("drawer-country-name").textContent = name;
        document.getElementById("drawer-country-sub").textContent = props.SUBREGION || props.CONTINENT || "Sovereign Nation";
        drawer.classList.add("open");
        drawer.setAttribute("aria-hidden", "false");

        // Load all 3 tabs concurrently
        loadNationProfile(iso3, name);
        loadUnrestMeter(iso3, name);
        loadLiveNews(iso3, name);
    }

    // 3. Feature A: Unified Nation Profile (Django /api/country-profile/<countryName>/)
    async function updateNationProfile(countryName, fallbackIso3 = "") {
        const flagImg = document.getElementById("drawer-flag");
        if (flagImg) {
            flagImg.style.display = "none";
            flagImg.removeAttribute("src");
        }

        const fieldIds = [
            "profile-timezone", "profile-neighbors", "profile-states",
            "profile-population", "profile-leadership", "profile-religions",
            "profile-gdp-ppp", "profile-gdp-nominal", "profile-sectors",
            "econ-inflation-pct", "econ-food-pct"
        ];
        fieldIds.forEach(id => {
            const el = document.getElementById(id);
            if (el) {
                el.textContent = "...";
                el.classList.add("loading-pulse");
                el.classList.remove("warn-text");
            }
        });

        ["econ-inflation-bar", "econ-food-bar"].forEach(barId => {
            const bar = document.getElementById(barId);
            if (bar) bar.style.width = "0%";
        });

        try {
            const identifier = countryName || fallbackIso3;
            const res = await fetch(`/api/country-profile/${encodeURIComponent(identifier)}/`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();

            if (flagImg && data.flag_svg) {
                flagImg.src = data.flag_svg;
                flagImg.alt = data.flag_alt || `Flag of ${data.name}`;
                flagImg.style.display = "block";
            }

            const regionSub = [data.region, data.subregion].filter(Boolean).join(" / ");
            if (regionSub) {
                document.getElementById("drawer-country-sub").textContent = regionSub;
            }

            // 1. GEOGRAPHY & BORDERS
            document.getElementById("profile-timezone").textContent = data.time_zone || "Data Unavailable";
            document.getElementById("profile-neighbors").textContent = data.neighbors_text || "Data Unavailable";
            document.getElementById("profile-states").textContent = data.total_states || "Data Unavailable";

            // 2. CULTURE & GOVERNANCE
            document.getElementById("profile-population").textContent = data.population || "Data Unavailable";
            document.getElementById("profile-leadership").textContent = data.leadership || "Data Unavailable";
            document.getElementById("profile-religions").textContent = data.religions || "Data Unavailable";

            // 3. ECONOMY
            document.getElementById("profile-gdp-ppp").textContent = data.gdp_ppp || "Data Unavailable";
            document.getElementById("profile-gdp-nominal").textContent = data.gdp_nominal || "Data Unavailable";
            document.getElementById("profile-sectors").textContent = data.economic_sectors || "Data Unavailable";

            // 4. 90-DAY ECONOMIC THREAT FORECAST
            const updateForecastBar = (pctId, barId, rawRisk) => {
                const pctEl = document.getElementById(pctId);
                const barEl = document.getElementById(barId);
                if (!pctEl || !barEl) return;

                if (typeof rawRisk !== "number" || isNaN(rawRisk)) {
                    pctEl.textContent = "Data Unavailable";
                    barEl.style.width = "0%";
                    return;
                }

                const val = Math.max(0, Math.min(100, rawRisk));
                pctEl.textContent = `${val.toFixed(1)}%`;
                barEl.classList.remove("econ-bar-safe", "econ-bar-moderate", "econ-bar-warn");

                if (val > 60) {
                    barEl.classList.add("econ-bar-warn");
                    pctEl.classList.add("warn-text");
                } else if (val > 35) {
                    barEl.classList.add("econ-bar-moderate");
                    pctEl.classList.remove("warn-text");
                } else {
                    barEl.classList.add("econ-bar-safe");
                    pctEl.classList.remove("warn-text");
                }

                requestAnimationFrame(() => {
                    barEl.style.width = `${Math.max(4, val)}%`;
                });
            };

            const econ = data.economic_risk || {};
            updateForecastBar("econ-inflation-pct", "econ-inflation-bar", econ.inflation_spike_risk);
            updateForecastBar("econ-food-pct", "econ-food-bar", econ.food_shortage_risk);

            // Update Unrest Meter directly from hybrid Neo4j + PostgreSQL payload
            renderUnrestMeter(data, data.name || countryName);

            // Store active country name for news toggle and trigger Live News fetch
            state.activeCountryName = data.name || countryName;
            fetchNews(state.activeCountryName);
        } catch (err) {
            console.warn("Country profile fetch error:", err);
            fieldIds.forEach(id => {
                const el = document.getElementById(id);
                if (el && el.textContent === "...") el.textContent = "Data Unavailable";
            });
        } finally {
            fieldIds.forEach(id => {
                const el = document.getElementById(id);
                if (el) el.classList.remove("loading-pulse");
            });
        }
    }

    function loadNationProfile(iso3, name) {
        return updateNationProfile(name, iso3);
    }

    // 4. Feature B: Conflict & Unrest Meter (Hybrid Neo4j 60% + PostgreSQL 30-Day GDELT 40%)
    function renderUnrestMeter(data, name) {
        const arc = document.getElementById("gauge-arc");
        const scoreEl = document.getElementById("unrest-percent");
        const badge = document.getElementById("unrest-badge");
        const summary = document.getElementById("unrest-summary");
        const driversEl = document.getElementById("unrest-drivers");
        const totalLen = 282.74;

        if (!data || typeof data.unrest_score !== "number") return;

        const score = Math.max(0, Math.min(100, Math.round(data.unrest_score)));
        const offset = totalLen - (totalLen * (score / 100));

        let gaugeColor = "#8FBC8F";
        let badgeText = "Calm Outlook";
        let badgeBg = "#e7efe9";
        let badgeFg = "#3b5743";

        if (score <= 30) {
            gaugeColor = "#8FBC8F";
            badgeText = "Calm Outlook";
            badgeBg = "#e7efe9";
            badgeFg = "#3b5743";
        } else if (score <= 60) {
            gaugeColor = "#EEDC82";
            badgeText = "Moderate / Watchful";
            badgeBg = "#f9f1e2";
            badgeFg = "#8a6820";
        } else if (score <= 85) {
            gaugeColor = "#E2725B";
            badgeText = "Elevated Tension";
            badgeBg = "#f6ebe6";
            badgeFg = "#9c4330";
        } else {
            gaugeColor = "#CB4154";
            badgeText = "High Unrest";
            badgeBg = "#fae8eb";
            badgeFg = "#992b3b";
        }

        requestAnimationFrame(() => {
            if (arc) {
                arc.style.stroke = gaugeColor;
                arc.style.strokeDashoffset = offset;
            }
        });

        if (scoreEl) scoreEl.textContent = `${score}`;
        if (badge) {
            badge.textContent = badgeText;
            badge.style.backgroundColor = badgeBg;
            badge.style.color = badgeFg;
        }

        const sig = data.signals || {};
        const neo4jScore = sig.neo4j_structural_score ?? 0;
        const neo4jHasData = Boolean(sig.neo4j_has_data);
        const gdeltAvg = sig.gdelt_30d_goldstein_avg;
        const gdeltCount = sig.gdelt_30d_event_count ?? 0;
        const gdeltNorm = typeof sig.gdelt_30d_normalized_score === "number"
            ? sig.gdelt_30d_normalized_score
            : (typeof sig.fallback_prior_score === "number" ? sig.fallback_prior_score : 0);
        const quality = data.data_quality || "available";
        const confidence = data.confidence || "medium";
        const wStructPct = Math.round((sig.neo4j_weight ?? 0.6) * 100);
        const wEventPct = Math.round((sig.gdelt_weight ?? 0.4) * 100);

        if (summary) {
            const qualityLabel = quality.replace(/_/g, " ");
            summary.textContent = `${name}: ${score}/100 (${qualityLabel}, confidence: ${confidence}) • ${gdeltCount.toLocaleString()} deduplicated 30-day GDELT events.`;
        }

        const rows = [
            {
                label: `Neo4j Structural Friction (${wStructPct}%)`,
                pct: neo4jHasData ? neo4jScore : 0,
                raw: neo4jHasData ? `${neo4jScore}/100` : "No Neo4j record",
                tooltip: "Historical war, water/chokepoint, and infrastructure friction from Neo4j (provisional weight)."
            },
            {
                label: `GDELT 30-Day Goldstein (${wEventPct}%)`,
                pct: gdeltCount > 0 ? gdeltNorm : 0,
                raw: gdeltCount > 0 && gdeltAvg !== null ? `GS: ${Number(gdeltAvg).toFixed(2)} (${gdeltCount} events)` : "Insufficient (0 events)",
                tooltip: "Rolling 30-day deduplicated GDELT Goldstein intensity."
            }
        ];
        if (sig.is_fallback && typeof sig.fallback_prior_score === "number") {
            rows.push({
                label: "Regional Structural Prior (Fallback)",
                pct: sig.fallback_prior_score,
                raw: `${sig.fallback_prior_score}/100`,
                tooltip: "Reproducible regional/border prior used only where live Neo4j or GDELT observations are absent."
            });
        }

        const infoIconSvg = `
            <svg class="signal-info-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="10"></circle>
                <line x1="12" y1="16" x2="12" y2="12"></line>
                <line x1="12" y1="8" x2="12.01" y2="8"></line>
            </svg>
        `;

        if (driversEl) {
            driversEl.innerHTML = rows.map(r => `
                <div class="driver-row">
                    <div class="driver-label-row">
                        <span style="display:inline-flex; align-items:center;">
                            <span>${r.label}</span>
                            <span class="signal-tooltip-trigger" tabindex="0" aria-label="Parameter info">
                                ${infoIconSvg}
                                <span class="signal-tooltip-box" role="tooltip">${r.tooltip}</span>
                            </span>
                        </span>
                        <span style="font-weight:600; color:var(--soil-dark);">${r.raw}</span>
                    </div>
                    <div class="driver-bar-track">
                        <div class="driver-bar-fill" style="width:${Math.max(4, r.pct)}%; background:${gaugeColor};"></div>
                    </div>
                </div>
            `).join("");
        }
    }

    async function loadUnrestMeter(iso3, name) {
        const scoreEl = document.getElementById("unrest-percent");
        const badge = document.getElementById("unrest-badge");
        if (scoreEl) scoreEl.textContent = "...";
        if (badge) badge.textContent = "Calculating...";

        try {
            const code = (iso3 && iso3 !== "-99") ? iso3 : name;
            const res = await fetch(`/api/unrest-score/${encodeURIComponent(code)}/`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            renderUnrestMeter(data, name);
        } catch (err) {
            console.warn("Unrest Meter sync error:", err);
            if (scoreEl) scoreEl.textContent = "N/A";
            if (badge) badge.textContent = "Unavailable";
        }
    }

    // 5. Feature C: Live News Feed (DRF /api/events/?country=...)
    function formatTimeAgo(dateString) {
        if (!dateString) return "Recent";
        const past = new Date(dateString);
        if (isNaN(past.getTime())) return "Recent";
        const diffSec = Math.floor((Date.now() - past.getTime()) / 1000);
        if (diffSec < 60) return "Just now";
        const diffMin = Math.floor(diffSec / 60);
        if (diffMin < 60) return `${diffMin} minute${diffMin === 1 ? "" : "s"} ago`;
        const diffHr = Math.floor(diffMin / 60);
        if (diffHr < 24) return `${diffHr} hour${diffHr === 1 ? "" : "s"} ago`;
        const diffDay = Math.floor(diffHr / 24);
        if (diffDay < 30) return `${diffDay} day${diffDay === 1 ? "" : "s"} ago`;
        return past.toLocaleDateString();
    }

    function getSentimentClass(score) {
        if (typeof score !== "number") return "sentiment-neu";
        if (score >= 0.05) return "sentiment-pos";
        if (score <= -0.05) return "sentiment-neg";
        return "sentiment-neu";
    }

    function populateNewsFeed(articles, countryName = "") {
        const container = document.getElementById("news-feed-container");
        if (!container) return;

        const items = Array.isArray(articles) ? articles : (articles?.results || []);

        if (items.length === 0) {
            container.innerHTML = `
                <div class="context-card" style="text-align:center;">
                    <p style="font-size:0.9rem; color:var(--soil-muted);">
                        No recent headlines found specifically for <strong>${countryName || "this nation"}</strong>.
                        Switch to <strong>Global Headlines</strong> above to view worldwide news.
                    </p>
                </div>`;
            return;
        }

        container.innerHTML = items.slice(0, 10).map(ev => {
            const headline = ev.headline || ev.title || ev.raw_event_title || "Global Event Update";
            const source = ev.source || ev.source_name || "Global Wire";
            const timeStr = formatTimeAgo(ev.timestamp || ev.processed_at);
            const articleUrl = ev.url || ev.raw_event_url || "#";
            const sentimentClass = getSentimentClass(ev.sentiment_score);

            return `
                <article class="news-card-minimal ${sentimentClass}">
                    <div class="news-card-meta">
                        <span class="news-source-badge">${source}</span>
                        <span class="news-date">${timeStr}</span>
                    </div>
                    <h4 class="news-title">
                        <a href="${articleUrl}" target="_blank" rel="noopener noreferrer" class="news-headline-link">
                            ${headline}
                        </a>
                    </h4>
                </article>
            `;
        }).join("");
    }

    async function fetchNews(countryName = "") {
        const container = document.getElementById("news-feed-container");
        if (!container) return;

        // Render pulsing skeleton loading cards
        container.innerHTML = Array.from({ length: 3 }).map(() => `
            <div class="news-skeleton-card loading-pulse">
                <div class="skeleton-line short"></div>
                <div class="skeleton-line long"></div>
            </div>
        `).join("");

        try {
            let url = "/api/events/";
            if (state.newsMode === "country" && countryName) {
                url = `/api/events/?country=${encodeURIComponent(countryName)}`;
            }

            const res = await fetch(url);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            populateNewsFeed(data, countryName);
        } catch (err) {
            console.warn("News fetch error:", err);
            container.innerHTML = `<p style="color:var(--terracotta); text-align:center; padding:1.5rem;">Unable to load live headlines right now.</p>`;
        }
    }

    function loadLiveNews(iso3, name) {
        state.activeCountryName = name;
        return fetchNews(name);
    }

    // 6. UI Event Listeners (Tabs, News Toggle, Search, Quick Chips)
    document.querySelectorAll(".drawer-tab").forEach(tab => {
        tab.addEventListener("click", () => {
            document.querySelectorAll(".drawer-tab").forEach(t => t.classList.remove("active"));
            document.querySelectorAll(".tab-pane").forEach(p => p.classList.remove("active"));
            tab.classList.add("active");
            document.getElementById(`tab-${tab.dataset.tab}`).classList.add("active");
        });
    });

    document.getElementById("btn-news-country").addEventListener("click", (e) => {
        state.newsMode = "country";
        e.target.classList.add("active");
        document.getElementById("btn-news-global").classList.remove("active");
        fetchNews(state.activeCountryName || "");
    });

    document.getElementById("btn-news-global").addEventListener("click", (e) => {
        state.newsMode = "global";
        e.target.classList.add("active");
        document.getElementById("btn-news-country").classList.remove("active");
        fetchNews("");
    });

    closeBtn.addEventListener("click", () => {
        drawer.classList.remove("open");
        drawer.setAttribute("aria-hidden", "true");
        if (state.globe) {
            try { state.globe.controls().autoRotate = true; } catch (e) { }
        }
    });

    document.querySelectorAll(".quick-chip").forEach(chip => {
        chip.addEventListener("click", () => {
            const targetName = chip.dataset.country.toLowerCase();
            const match = state.countriesGeo.find(f =>
                (f.properties.ADMIN || "").toLowerCase() === targetName ||
                (f.properties.NAME || "").toLowerCase() === targetName
            );
            if (match) selectCountry(match);
        });
    });

    const dropdown = document.getElementById("search-dropdown");

    function renderSearchDropdown(query) {
        const q = (query || "").trim().toLowerCase();
        if (!q || !dropdown) {
            if (dropdown) dropdown.classList.remove("visible");
            return;
        }

        // Use comprehensive REST Countries list (fallback to GeoJSON if still loading)
        const sourceList = state.allNations.length > 0
            ? state.allNations
            : state.countriesGeo.map(f => ({
                name: f.properties.ADMIN || f.properties.NAME || "",
                official: f.properties.FORMAL_EN || "",
                iso3: f.properties.ISO_A3 !== "-99" ? f.properties.ISO_A3 : (f.properties.ADM0_A3 || ""),
                latlng: null
            }));

        const matches = sourceList
            .filter(n => {
                const commonLower = (n.name || "").toLowerCase();
                const officialLower = (n.official || "").toLowerCase();
                const isoLower = (n.iso3 || "").toLowerCase();
                return commonLower.includes(q) || officialLower.includes(q) || isoLower === q;
            })
            .sort((a, b) => {
                // Prioritize names that start with the query (e.g. "Singapore" when typing "sing")
                const aStarts = a.name.toLowerCase().startsWith(q) ? 0 : 1;
                const bStarts = b.name.toLowerCase().startsWith(q) ? 0 : 1;
                return aStarts - bStarts || a.name.localeCompare(b.name);
            })
            .slice(0, 8);

        if (matches.length === 0) {
            dropdown.innerHTML = `<div class="search-suggestion-item" style="color:var(--soil-muted); cursor:default;">No matching nations found</div>`;
        } else {
            dropdown.innerHTML = matches.map((n, idx) => `
                <div class="search-suggestion-item" data-match-idx="${idx}" role="option">
                    <span>${n.name}</span>
                    <span class="suggestion-iso">${n.iso3}</span>
                </div>
            `).join("");

            dropdown.querySelectorAll("[data-match-idx]").forEach(item => {
                item.addEventListener("click", () => {
                    const selected = matches[parseInt(item.dataset.matchIdx, 10)];
                    if (selected) {
                        searchInput.value = selected.name;
                        dropdown.classList.remove("visible");
                        selectNationFromSearch(selected);
                    }
                });
            });
        }
        dropdown.classList.add("visible");
    }

    searchInput.addEventListener("input", (e) => {
        renderSearchDropdown(e.target.value);
    });

    searchInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            const q = searchInput.value.trim().toLowerCase();
            if (!q) return;

            const sourceList = state.allNations.length > 0
                ? state.allNations
                : state.countriesGeo.map(f => ({
                    name: f.properties.ADMIN || f.properties.NAME || "",
                    official: "",
                    iso3: f.properties.ISO_A3 !== "-99" ? f.properties.ISO_A3 : (f.properties.ADM0_A3 || ""),
                    latlng: null
                }));

            const match = sourceList.find(n =>
                (n.name || "").toLowerCase().includes(q) ||
                (n.official || "").toLowerCase().includes(q) ||
                (n.iso3 || "").toLowerCase() === q
            );
            if (match) {
                dropdown?.classList.remove("visible");
                selectNationFromSearch(match);
            }
        } else if (e.key === "Escape") {
            dropdown?.classList.remove("visible");
        }
    });

    document.addEventListener("click", (e) => {
        if (dropdown && !e.target.closest(".search-wrapper")) {
            dropdown.classList.remove("visible");
        }
    });

    function getCentroid(geometry) {
        if (!geometry || !geometry.coordinates) return null;
        let ring = null;
        if (geometry.type === "Polygon") {
            ring = geometry.coordinates[0];
        } else if (geometry.type === "MultiPolygon") {
            // Select the largest polygon ring (mainland) for accurate centering
            let maxLen = 0;
            geometry.coordinates.forEach(poly => {
                if (poly[0] && poly[0].length > maxLen) {
                    maxLen = poly[0].length;
                    ring = poly[0];
                }
            });
        }
        if (!Array.isArray(ring) || ring.length === 0) return null;
        let sumLng = 0, sumLat = 0;
        ring.forEach(pt => { sumLng += pt[0]; sumLat += pt[1]; });
        return { lng: sumLng / ring.length, lat: sumLat / ring.length };
    }

    // 8. Top Taskbar View Management (Globe Explorer vs State Dossier)
    const globeViewEl = document.getElementById("view-globe-explorer");
    const dossierViewEl = document.getElementById("view-state-dossier");
    const navTabGlobe = document.getElementById("nav-tab-globe");
    const navTabDossier = document.getElementById("nav-tab-dossier");
    const taskbarStatus = document.getElementById("taskbar-status-label");

    let dossierEntitiesCache = [];
    let activeDossierEntity = null;
    let activeDossierSnapshots = [];

    const formatYearLabel = (y) => (Number(y) < 0 ? `${Math.abs(Number(y))} BC` : `${y}`);

    function switchWorkspaceView(viewName) {
        const isDossier = viewName === "dossier";

        if (navTabGlobe) {
            navTabGlobe.classList.toggle("active", !isDossier);
            navTabGlobe.setAttribute("aria-selected", String(!isDossier));
        }
        if (navTabDossier) {
            navTabDossier.classList.toggle("active", isDossier);
            navTabDossier.setAttribute("aria-selected", String(isDossier));
        }

        if (globeViewEl) {
            globeViewEl.style.display = isDossier ? "none" : "block";
        }
        if (dossierViewEl) {
            dossierViewEl.classList.toggle("active", isDossier);
            dossierViewEl.setAttribute("aria-hidden", String(!isDossier));
        }

        if (taskbarStatus) {
            taskbarStatus.textContent = isDossier
                ? "Single-Entity Historical Borders & Lineage"
                : "Modern Borders (2026) • Live Intelligence";
        }

        if (isDossier) {
            if (drawer) {
                drawer.classList.remove("open");
                drawer.setAttribute("aria-hidden", "true");
            }
            if (state.globe) {
                try { state.globe.controls().autoRotate = false; } catch (e) { }
            }
            openStateDossierWorkspace();
        } else if (state.globe && globeContainer) {
            if (typeof stopAtlasPlayback === "function") stopAtlasPlayback();
            requestAnimationFrame(() => {
                state.globe
                    .width(globeContainer.clientWidth || window.innerWidth)
                    .height(globeContainer.clientHeight || window.innerHeight);
                try { state.globe.controls().autoRotate = !state.selectedCountry; } catch (e) { }
            });
        }
    }

    if (navTabGlobe) navTabGlobe.addEventListener("click", () => switchWorkspaceView("globe"));
    if (navTabDossier) navTabDossier.addEventListener("click", () => switchWorkspaceView("dossier"));

    // 9. State Dossier: Historical Atlas (Single Authoritative selectedYear State)
    const dossierSlider = document.getElementById("dossier-year-slider");
    const dossierYearDisplay = document.getElementById("dossier-year-display");
    const dossierMinYearLabel = document.getElementById("dossier-min-year-label");
    const dossierMaxYearLabel = document.getElementById("dossier-max-year-label");
    const atlasStatusPill = document.getElementById("atlas-status-pill");
    const eraButtons = document.querySelectorAll(".era-bookmark-btn");
    const eraSpinner = document.getElementById("era-loading-spinner");
    const dossierMapContainer = document.getElementById("dossier-leaflet-map");

    const prevYearBtn = document.getElementById("dossier-prev-year-btn");
    const nextYearBtn = document.getElementById("dossier-next-year-btn");
    const playBtn = document.getElementById("dossier-play-btn");
    const jumpForm = document.getElementById("dossier-jump-form");
    const jumpInput = document.getElementById("dossier-jump-input");

    let dossierMap = null;
    let historicalTileLayer = null;
    let availableEraYears = [-8000, -5000, -4000, -3000, -2000, -1500, -1000, -700, -500, -400, -323, -300, -200, -100, -1, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1279, 1300, 1400, 1492, 1500, 1530, 1600, 1650, 1700, 1715, 1783, 1800, 1815, 1871, 1872, 1873, 1878, 1879, 1880, 1900, 1914, 1920, 1930, 1938, 1945, 1960, 1994, 2000, 2010, 2012];

    // Single authoritative year state shared across map, timeline, bookmarks, and sidebar
    let selectedYear = 1914;
    let atlasPlayTimer = null;
    let sliderDebounceTimer = null;
    let dossierAbortCtrl = null;
    let activeDossierRequestId = 0;
    let yearsLoaded = false;

    function setEraLoading(isLoading) {
        if (eraSpinner) eraSpinner.classList.toggle("visible", isLoading);
        if (dossierMapContainer) dossierMapContainer.classList.toggle("is-loading", isLoading);
    }

    function setAtlasStatus(msg) {
        if (atlasStatusPill) atlasStatusPill.textContent = msg;
    }

    function atlasPastelColor(name) {
        let hash = 0;
        const s = String(name || "");
        for (let i = 0; i < s.length; i += 1) {
            hash = ((hash << 5) - hash) + s.charCodeAt(i);
            hash |= 0;
        }
        const palette = [
            "#b8c7a3", "#d8c9a8", "#c8b29b", "#a9bfc4",
            "#d6b3b3", "#c9ba8e", "#b7c4b0", "#ccb7a1"
        ];
        return palette[Math.abs(hash) % palette.length];
    }

    function stopAtlasPlayback() {
        if (atlasPlayTimer) {
            clearInterval(atlasPlayTimer);
            atlasPlayTimer = null;
        }
        if (playBtn) playBtn.innerHTML = "&#9654;";
    }

    function syncYearUI(year) {
        const yLabel = formatYearLabel(year);
        if (dossierSlider) dossierSlider.value = String(year);
        if (dossierYearDisplay) dossierYearDisplay.textContent = yLabel;
        if (jumpInput) jumpInput.value = String(year);

        const metaYearEl = document.getElementById("dossier-meta-year");
        const ovYearEl = document.getElementById("dossier-ov-year");
        if (metaYearEl) metaYearEl.textContent = `Year: ${yLabel}`;
        if (ovYearEl) ovYearEl.textContent = yLabel;

        eraButtons.forEach(b => {
            const val = b.getAttribute("data-era-year");
            b.classList.toggle("active", val !== "selected" && Number(val) === Number(year));
        });
    }

    function initDossierLeafletMap() {
        const mapEl = document.getElementById("dossier-leaflet-map");
        if (!mapEl || typeof L === "undefined") return;
        if (L.DomEvent && !L.DomEvent.fakeStop) {
            L.DomEvent.fakeStop = function (e) {
                if (e) e._stopped = true;
                return this;
            };
        }
        if (!dossierMap) {
            const worldBounds = [[-85, -180], [85, 180]];
            dossierMap = L.map("dossier-leaflet-map", {
                center: [24, 18],
                zoom: 2,
                minZoom: 2,
                maxZoom: 12,
                worldCopyJump: false,
                maxBounds: worldBounds,
                maxBoundsViscosity: 1.0,
                zoomControl: false,
            });
            L.control.zoom({ position: "topright" }).addTo(dossierMap);

            // Warm light historical-atlas basemap (single-world, no horizontal duplication)
            const baseLayer = L.tileLayer(
                "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
                { attribution: "Tiles &copy; Esri", maxZoom: 16, zIndex: 1, noWrap: true, bounds: worldBounds }
            ).addTo(dossierMap);

            const modernLabelsLayer = L.tileLayer(
                "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
                { maxZoom: 16, opacity: 0.5, zIndex: 2, noWrap: true, bounds: worldBounds }
            ).addTo(dossierMap);

            if (!dossierMap.getPane("historicalPane")) {
                const hp = dossierMap.createPane("historicalPane");
                hp.style.zIndex = 420;
                hp.style.pointerEvents = "auto";
            }
            if (!dossierMap.getPane("changeOverlayPane")) {
                const cp = dossierMap.createPane("changeOverlayPane");
                cp.style.zIndex = 435;
                cp.style.pointerEvents = "auto";
            }

            L.control.layers(
                { "Atlas Base": baseLayer },
                { "Modern Reference Labels": modernLabelsLayer },
                { position: "topright", collapsed: true }
            ).addTo(dossierMap);
        }
        setTimeout(() => {
            if (dossierMap) dossierMap.invalidateSize();
        }, 60);
    }

    async function ensureAvailableYearsLoaded() {
        if (yearsLoaded) return;
        try {
            const res = await fetch("/api/tiles/years/");
            if (!res.ok) return;
            const data = await res.json();
            if (Array.isArray(data.years) && data.years.length > 0) {
                availableEraYears = data.years;
                const minY = data.min_year;
                const maxY = data.max_year;
                if (dossierSlider) {
                    dossierSlider.min = minY;
                    dossierSlider.max = maxY;
                    dossierSlider.value = String(selectedYear);
                }
                if (dossierMinYearLabel) dossierMinYearLabel.textContent = formatYearLabel(minY);
                if (dossierMaxYearLabel) dossierMaxYearLabel.textContent = formatYearLabel(maxY);
                if (jumpInput) {
                    jumpInput.min = -12000;
                    jumpInput.max = 2026;
                }
                yearsLoaded = true;
            }
        } catch (err) {
            console.warn("Failed to load available tile years:", err);
        }
    }

    function resolvePrecedingSnapshotYear(targetYear) {
        if (!availableEraYears.length) return null;
        if (targetYear < availableEraYears[0]) return null;
        let best = availableEraYears[0];
        for (const y of availableEraYears) {
            if (y <= targetYear) best = y;
            else break;
        }
        return best;
    }

    function getFeatureStyle(properties) {
        const name = properties?.entity_name || "";
        const isSelected = activeDossierEntity && name.toLowerCase() === activeDossierEntity.toLowerCase();
        return {
            fillColor: atlasPastelColor(name),
            fillOpacity: isSelected ? 0.84 : 0.62,
            color: isSelected ? "#2f3d28" : "#5a5042",
            weight: isSelected ? 2.5 : 1.1,
            stroke: true,
            fill: true,
        };
    }

    function loadTemporalBorders(year, preserveCamera = true) {
        initDossierLeafletMap();
        if (!dossierMap || typeof L === "undefined" || !L.vectorGrid) return;

        const targetYear = Number(year);
        const minAvailable = availableEraYears[0] ?? -8000;

        if (historicalTileLayer) {
            dossierMap.removeLayer(historicalTileLayer);
            historicalTileLayer = null;
        }

        if (targetYear < minAvailable) {
            setEraLoading(false);
            setAtlasStatus(`No historical boundary records exist before ${formatYearLabel(minAvailable)}.`);
            return;
        }

        const resolvedSnap = resolvePrecedingSnapshotYear(targetYear);
        const snapNote = resolvedSnap !== null && resolvedSnap !== targetYear
            ? `Year ${formatYearLabel(targetYear)} (showing ${formatYearLabel(resolvedSnap)} snapshot)`
            : `Year ${formatYearLabel(targetYear)} Snapshot`;

        setEraLoading(true);
        setAtlasStatus(`Loading ${snapNote}...`);

        const worldBounds = [[-85, -180], [85, 180]];
        const tileUrl = `/api/tiles/${encodeURIComponent(targetYear)}/{z}/{x}/{y}/`;
        let tileErrorCount = 0;
        let tileSuccessCount = 0;

        const vectorGridOpts = {
            pane: "historicalPane",
            zIndex: 420,
            maxNativeZoom: 12,
            noWrap: true,
            bounds: worldBounds,
            vectorTileLayerStyles: {
                historical_borders: (properties) => getFeatureStyle(properties),
            },
            interactive: true,
            getFeatureId: (f) => f.properties.entity_name || f.properties.entity_id,
        };
        if (L.canvas && L.canvas.tile) {
            vectorGridOpts.rendererFactory = L.canvas.tile;
        }

        historicalTileLayer = L.vectorGrid.protobuf(tileUrl, vectorGridOpts).addTo(dossierMap);

        historicalTileLayer.on("tileload", () => {
            if (targetYear !== selectedYear) return;
            tileSuccessCount += 1;
        });
        historicalTileLayer.on("load", () => {
            if (targetYear !== selectedYear) return;
            setEraLoading(false);
            if (tileErrorCount > 0 && tileSuccessCount === 0) {
                setAtlasStatus(`Historical tiles unavailable (${tileErrorCount} failed)`);
            } else {
                setAtlasStatus(`${snapNote} • Click any territory`);
            }
        });
        historicalTileLayer.on("tileerror", () => {
            if (targetYear !== selectedYear) return;
            tileErrorCount += 1;
            setEraLoading(false);
            if (tileSuccessCount === 0) {
                setAtlasStatus(`Historical tile load error — check PostGIS tile server`);
            }
        });
        setTimeout(() => {
            if (targetYear === selectedYear) {
                setEraLoading(false);
                if (atlasStatusPill && atlasStatusPill.textContent.startsWith("Loading")) {
                    setAtlasStatus(tileErrorCount > 0 && tileSuccessCount === 0
                        ? `Historical tile load error — check PostGIS tile server`
                        : `${snapNote} • Click any territory`);
                }
            }
        }, 1200);

        historicalTileLayer.on("mouseover", function (e) {
            const p = e.layer?.properties || {};
            const entityName = p.entity_name || "Historical Territory";
            const startLbl = p.start_year != null ? formatYearLabel(p.start_year) : formatYearLabel(targetYear);
            L.popup({ closeButton: false, autoPan: false })
                .setLatLng(e.latlng)
                .setContent(`<strong>${entityName}</strong><br><span style="font-size:0.78rem; color:#5b5243;">Boundary snapshot: ${startLbl}</span>`)
                .openOn(dossierMap);
        });

        historicalTileLayer.on("click", function (e) {
            const entityName = e.layer?.properties?.entity_name;
            if (entityName && entityName !== "Unknown Territory") {
                selectAtlasEntity(entityName, selectedYear, false);
            }
        });

        if (!preserveCamera) {
            dossierMap.setView([24, 18], 2, { animate: true });
        }
    }

    async function fetchDossierWikipediaSummary(entityName, signal, requestId) {
        const wikiEl = document.getElementById("dossier-wiki-content");
        const descEl = document.getElementById("dossier-ov-desc");
        const flagEl = document.getElementById("dossier-flag");
        if (!wikiEl || !entityName) return;

        wikiEl.innerHTML = `<span class="atlas-muted-note">Loading Wikipedia summary for <strong>${entityName}</strong>...</span>`;
        if (flagEl) {
            flagEl.style.display = "none";
            flagEl.removeAttribute("src");
        }

        const applyWiki = (data) => {
            if (requestId !== activeDossierRequestId) return;
            const thumbUrl = data.thumbnail?.source || "";
            const extract = data.extract || "No summary text available.";
            const articleUrl = data.content_urls?.desktop?.page || `https://en.wikipedia.org/wiki/${encodeURIComponent(entityName)}`;
            if (flagEl && thumbUrl) {
                flagEl.src = thumbUrl;
                flagEl.style.display = "block";
            }
            if (descEl) {
                descEl.textContent = extract.length > 260 ? `${extract.slice(0, 257)}...` : extract;
            }
            wikiEl.innerHTML = `
                ${thumbUrl ? `<img src="${thumbUrl}" alt="${data.title || entityName}" class="dossier-wiki-thumb">` : ""}
                <strong style="font-family:var(--font-serif); font-size:0.95rem; color:#2b251c;">${data.title || entityName}</strong>
                <p style="margin:0.35rem 0 0;">${extract}</p>
                <a href="${articleUrl}" target="_blank" rel="noopener noreferrer" class="dossier-wiki-link">Read full article on Wikipedia &rarr;</a>
            `;
        };

        try {
            const directRes = await fetch(
                `https://en.wikipedia.org/api/rest_v1/page/summary/${encodeURIComponent(entityName.replace(/ /g, "_"))}`,
                { signal }
            );
            if (directRes.ok) {
                const directData = await directRes.json();
                if (directData.extract) {
                    applyWiki(directData);
                    return;
                }
            }
            const searchRes = await fetch(
                `https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=${encodeURIComponent(entityName)}&format=json&origin=*&srlimit=1`,
                { signal }
            );
            if (searchRes.ok) {
                const searchData = await searchRes.json();
                const bestTitle = searchData?.query?.search?.[0]?.title;
                if (bestTitle) {
                    const retryRes = await fetch(
                        `https://en.wikipedia.org/api/rest_v1/page/summary/${encodeURIComponent(bestTitle.replace(/ /g, "_"))}`,
                        { signal }
                    );
                    if (retryRes.ok) {
                        applyWiki(await retryRes.json());
                        return;
                    }
                }
            }
            if (requestId === activeDossierRequestId) {
                wikiEl.innerHTML = `<span class="atlas-muted-note">No Wikipedia summary available for "${entityName}".</span>`;
                if (descEl) descEl.textContent = "No external description available for this historical entity.";
            }
        } catch (err) {
            if (err.name === "AbortError" || requestId !== activeDossierRequestId) return;
            wikiEl.innerHTML = `<span class="atlas-muted-note">Wikipedia reference unavailable right now.</span>`;
        }
    }

    function renderDossierAreaChart(snapshots, highlightYear) {
        const container = document.getElementById("dossier-area-chart");
        if (!container) return;
        const valid = (snapshots || []).filter(s => typeof s.area_sq_km === "number");
        if (valid.length === 0) {
            container.innerHTML = `<span class="atlas-muted-note">Area metrics unavailable.</span>`;
            return;
        }

        const maxArea = Math.max(...valid.map(s => s.area_sq_km), 1);
        const w = 440, h = 122, padX = 12, padY = 16;
        const barW = Math.max(8, Math.min(34, (w - padX * 2) / valid.length - 4));
        const step = (w - padX * 2) / valid.length;

        const bars = valid.map((s, i) => {
            const barH = Math.max(6, ((s.area_sq_km / maxArea) * (h - padY * 2)));
            const x = padX + i * step + (step - barW) / 2;
            const y = h - padY - barH;
            const isSelected = highlightYear !== null && s.start_year === highlightYear;
            const fill = isSelected ? "#a85744" : "#6b7d5c";
            return `
                <g>
                    <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${barH.toFixed(1)}" rx="2" fill="${fill}">
                        <title>${formatYearLabel(s.start_year)}: ${s.area_sq_km.toLocaleString()} km²</title>
                    </rect>
                    <text x="${(x + barW / 2).toFixed(1)}" y="${h - 3}" text-anchor="middle" font-size="9" fill="#685d4d">${s.start_year}</text>
                </g>
            `;
        }).join("");

        container.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="100%">${bars}</svg>`;
    }

    function renderDossierLineage(lineage) {
        const el = document.getElementById("dossier-lineage-list");
        if (!el) return;
        if (!Array.isArray(lineage) || lineage.length === 0) {
            el.innerHTML = `<span class="atlas-muted-note">No Neo4j lineage edges recorded for this entity.</span>`;
            return;
        }
        el.innerHTML = lineage.map(item => `
            <div class="dossier-lineage-item">
                <strong>${item.year || "?"}</strong> &mdash;
                ${item.from_name || item.from_id}
                <span style="color:#5a6c4c; font-weight:600;">[:${item.relationship}]</span>
                ${item.to_name || item.to_id}
                ${item.event_name ? `<div style="color:#6d6251; font-size:0.74rem;">${item.event_name}</div>` : ""}
            </div>
        `).join("");
    }

    function renderDossierChanges(snapshots, lineage) {
        const el = document.getElementById("dossier-changes-list");
        if (!el) return;
        const items = [];
        for (let i = 1; i < (snapshots || []).length; i += 1) {
            const prev = snapshots[i - 1];
            const curr = snapshots[i];
            if (prev.area_sq_km && curr.area_sq_km) {
                const pct = ((curr.area_sq_km - prev.area_sq_km) / prev.area_sq_km) * 100;
                const sign = pct >= 0 ? "+" : "";
                items.push(`<div class="dossier-lineage-item"><strong>${formatYearLabel(prev.start_year)} &rarr; ${formatYearLabel(curr.start_year)}</strong>: ${sign}${pct.toFixed(1)}% territorial area change</div>`);
            }
        }
        (lineage || []).forEach(l => {
            if (l.event_name) {
                items.push(`<div class="dossier-lineage-item" style="border-left-color:#a85744;"><strong>${l.year || "?"}</strong>: ${l.event_name}</div>`);
            }
        });
        el.innerHTML = items.length > 0
            ? `<div class="atlas-changes-list">${items.join("")}</div>`
            : `<span class="atlas-muted-note">No major territorial transitions recorded between snapshots.</span>`;
    }

    async function selectAtlasEntity(entityName, targetYear = selectedYear, fitCamera = false) {
        if (!entityName || entityName === "Unknown Territory") return;
        const requestedForYear = Number(targetYear);
        activeDossierEntity = entityName;

        // Re-style vector tiles immediately so the selected entity stands out without reloading tiles
        if (historicalTileLayer && historicalTileLayer._vectorTiles) {
            Object.values(historicalTileLayer._vectorTiles).forEach(tile => {
                if (tile && tile._layers) {
                    Object.values(tile._layers).forEach(layer => {
                        if (layer.properties && layer.setStyle) {
                            layer.setStyle(getFeatureStyle(layer.properties));
                        }
                    });
                }
            });
        }

        if (dossierAbortCtrl) dossierAbortCtrl.abort();
        dossierAbortCtrl = new AbortController();
        const { signal } = dossierAbortCtrl;
        const requestId = ++activeDossierRequestId;

        const titleEl = document.getElementById("dossier-entity-title");
        const subEl = document.getElementById("dossier-entity-subtitle");
        if (titleEl) titleEl.textContent = entityName;
        if (subEl) subEl.textContent = `Fetching dossier for ${formatYearLabel(requestedForYear)}...`;

        try {
            const [, metricsRes, historyRes] = await Promise.all([
                fetchDossierWikipediaSummary(entityName, signal, requestId),
                fetch(`/api/dossier/history/?entity=${encodeURIComponent(entityName)}&year=${encodeURIComponent(requestedForYear)}`, { signal }),
                fetch(`/api/dossier/entity-history/?entity_name=${encodeURIComponent(entityName)}&year=${encodeURIComponent(requestedForYear)}`, { signal }),
            ]);

            if (requestId !== activeDossierRequestId) return;

            if (!metricsRes.ok) {
                if (subEl) subEl.textContent = `Unable to load dossier for "${entityName}" (HTTP ${metricsRes.status}).`;
                return;
            }

            const data = await metricsRes.json();
            const historyData = historyRes.ok ? await historyRes.json() : null;
            if (requestId !== activeDossierRequestId) return;

            const snapshots = data.snapshots || [];
            const minYear = data.min_year;
            const maxYear = data.max_year;
            const snapStatus = data.snapshot_status || "exact";
            const selectedSnapYear = data.snapshot_year;
            const snapAge = data.snapshot_age;
            const entityPresentInYear = selectedSnapYear !== null && snapStatus !== "not_yet_formed";
            const activeSnap = entityPresentInYear
                ? (snapshots.find(s => s.start_year === selectedSnapYear) || snapshots[0])
                : null;

            const areas = snapshots.map(s => s.area_sq_km).filter(a => typeof a === "number");
            const maxExtent = areas.length ? Math.max(...areas) : null;

            const isModern = maxYear >= 2000;
            const classification = isModern ? "Sovereign Nation / Modern State" : "Historical Polity / Empire";
            const parentPolity = (data.lineage && data.lineage[0]?.from_name) ? data.lineage[0].from_name : "—";

            if (titleEl) titleEl.textContent = data.entity_name;
            if (subEl) {
                if (!entityPresentInYear) {
                    subEl.textContent = `${data.entity_name} was not present in ${formatYearLabel(requestedForYear)} (recorded span: ${formatYearLabel(minYear)} – ${formatYearLabel(maxYear)})`;
                } else if (snapAge && snapAge > 0) {
                    subEl.textContent = `Selected: ${formatYearLabel(requestedForYear)} • Geometry from ${formatYearLabel(selectedSnapYear)} (${snapAge}y prior)`;
                } else {
                    subEl.textContent = `Exact ${formatYearLabel(requestedForYear)} Snapshot • ${snapshots.length} recorded snapshots`;
                }
            }

            document.getElementById("dossier-classification").textContent = classification;
            document.getElementById("dossier-meta-year").textContent = `Selected: ${formatYearLabel(requestedForYear)}`;
            document.getElementById("dossier-meta-iso").textContent = `Code: ${data.iso3 || "—"}`;

            document.getElementById("dossier-ov-name").textContent = data.entity_name;
            document.getElementById("dossier-ov-class").textContent = classification;
            document.getElementById("dossier-ov-parent").textContent = parentPolity;
            document.getElementById("dossier-stat-span").textContent = `${formatYearLabel(minYear)} – ${formatYearLabel(maxYear)}`;
            document.getElementById("dossier-ov-year").textContent = entityPresentInYear && snapAge > 0
                ? `${formatYearLabel(requestedForYear)} (Snap: ${formatYearLabel(selectedSnapYear)})`
                : formatYearLabel(requestedForYear);

            document.getElementById("dossier-stat-snapshots").textContent = `${snapshots.length}`;
            document.getElementById("dossier-stat-area").textContent = !entityPresentInYear
                ? "Not present"
                : (activeSnap?.area_sq_km != null ? `${activeSnap.area_sq_km.toLocaleString()} km²` : "Unavailable");
            document.getElementById("dossier-stat-max-area").textContent = maxExtent != null
                ? `${maxExtent.toLocaleString()} km²`
                : "Unavailable";
            document.getElementById("dossier-stat-centroid").textContent = !entityPresentInYear
                ? "Not present"
                : (activeSnap?.centroid ? `${activeSnap.centroid[0]}°, ${activeSnap.centroid[1]}°` : "Unavailable");

            const unrestEl = document.getElementById("dossier-unrest-score");
            const unrestBar = document.getElementById("dossier-unrest-bar");
            if (unrestEl && unrestBar) {
                if (typeof data.unrest_score === "number") {
                    const uVal = Math.max(0, Math.min(100, Math.round(data.unrest_score)));
                    unrestEl.textContent = `${uVal} / 100`;
                    unrestBar.classList.remove("econ-bar-safe", "econ-bar-moderate", "econ-bar-warn");
                    unrestEl.classList.remove("warn-text");
                    if (uVal > 60) {
                        unrestBar.classList.add("econ-bar-warn");
                        unrestEl.classList.add("warn-text");
                    } else if (uVal > 35) {
                        unrestBar.classList.add("econ-bar-moderate");
                    } else {
                        unrestBar.classList.add("econ-bar-safe");
                    }
                    unrestBar.style.width = `${uVal}%`;
                } else {
                    unrestEl.textContent = "No GDELT obs.";
                    unrestBar.style.width = "0%";
                }
            }

            const histVol = data.historical_territorial_volatility;
            document.getElementById("dossier-ind-source").textContent = `${data.data_quality || "insufficient"} (${data.confidence || "low"})`;
            document.getElementById("dossier-ind-friction").textContent = histVol != null
                ? `Hist. Volatility ${histVol}/100 (${data.area_swing_pct ?? 0}% swing)`
                : "Unavailable";

            renderDossierAreaChart(snapshots, selectedSnapYear);
            renderDossierLineage(data.lineage);
            renderDossierChanges(snapshots, data.lineage);
            syncTerritorialChangeEntity(data.entity_name, snapshots, data.iso3);

            if (fitCamera && dossierMap && historyData?.features?.length) {
                const bounds = L.geoJSON(historyData).getBounds();
                if (bounds.isValid()) {
                    dossierMap.fitBounds(bounds, { padding: [50, 50], maxZoom: 6 });
                }
            }
        } catch (err) {
            if (err.name === "AbortError" || requestId !== activeDossierRequestId) return;
            console.warn("State Dossier fetch error:", err);
            if (subEl) subEl.textContent = "Database or network error while loading dossier.";
        }
    }

    function setSelectedYear(year, preserveCamera = true) {
        selectedYear = Number(year);
        syncYearUI(selectedYear);
        loadTemporalBorders(selectedYear, preserveCamera);
        if (activeDossierEntity) {
            selectAtlasEntity(activeDossierEntity, selectedYear, false);
        }
    }

    async function openStateDossierWorkspace() {
        initDossierLeafletMap();
        await ensureAvailableYearsLoaded();
        const targetEntity = state.activeCountryName || activeDossierEntity || "India";
        activeDossierEntity = targetEntity;
        setSelectedYear(selectedYear, true);
    }

    if (dossierSlider) {
        dossierSlider.addEventListener("input", (e) => {
            const val = Number(e.target.value);
            selectedYear = val;
            syncYearUI(val);
            if (sliderDebounceTimer) clearTimeout(sliderDebounceTimer);
            sliderDebounceTimer = setTimeout(() => {
                setSelectedYear(val, true);
            }, 200);
        });
        dossierSlider.addEventListener("change", (e) => {
            if (sliderDebounceTimer) clearTimeout(sliderDebounceTimer);
            setSelectedYear(Number(e.target.value), true);
        });
    }

    if (prevYearBtn) {
        prevYearBtn.addEventListener("click", () => {
            stopAtlasPlayback();
            const prev = [...availableEraYears].reverse().find(y => y < selectedYear);
            if (prev !== undefined) setSelectedYear(prev, true);
        });
    }

    if (nextYearBtn) {
        nextYearBtn.addEventListener("click", () => {
            stopAtlasPlayback();
            const next = availableEraYears.find(y => y > selectedYear);
            if (next !== undefined) setSelectedYear(next, true);
        });
    }

    if (playBtn) {
        playBtn.addEventListener("click", () => {
            if (atlasPlayTimer) {
                stopAtlasPlayback();
                return;
            }
            playBtn.innerHTML = "&#10074;&#10074;";
            atlasPlayTimer = setInterval(() => {
                const next = availableEraYears.find(y => y > selectedYear);
                if (next === undefined) {
                    stopAtlasPlayback();
                    return;
                }
                setSelectedYear(next, true);
            }, 1400);
        });
    }

    if (jumpForm && jumpInput) {
        jumpForm.addEventListener("submit", (e) => {
            e.preventDefault();
            stopAtlasPlayback();
            const val = parseInt(jumpInput.value, 10);
            if (!isNaN(val)) {
                setSelectedYear(val, true);
            }
        });
    }

    eraButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            stopAtlasPlayback();
            const eraVal = btn.getAttribute("data-era-year");
            if (eraVal === "selected") {
                const target = state.activeCountryName || activeDossierEntity || "India";
                selectAtlasEntity(target, selectedYear, true);
                return;
            }
            setSelectedYear(Number(eraVal), true);
        });
    });

    // =========================================================
    // TERRITORIAL CHANGE ANALYSIS (Phase 2 PostGIS Comparison)
    // =========================================================
    let tcAbortCtrl = null;
    const tcLayers = { gained: null, lost: null, retained: null, start: null, end: null };
    const comparisonState = {
        entity_id: null,
        entity_name: null,
        requested_start_year: null,
        actual_start_snapshot_year: null,
        requested_end_year: null,
        actual_end_snapshot_year: null,
        comparison_status: "idle",
        request_id: 0,
    };

    function clearTerritorialChangeLayers() {
        Object.keys(tcLayers).forEach(k => {
            if (tcLayers[k] && dossierMap) {
                dossierMap.removeLayer(tcLayers[k]);
            }
            tcLayers[k] = null;
        });
        const legend = document.getElementById("tc-map-legend");
        if (legend) legend.hidden = true;
    }

    function resetTerritorialChangeMetrics(message = "Select two years and click Compare.", placeholder = "—") {
        ["tc-val-start", "tc-val-end", "tc-val-gained", "tc-val-lost", "tc-val-retained", "tc-val-net"].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.textContent = placeholder;
        });
        const netEl = document.getElementById("tc-val-net");
        if (netEl) netEl.classList.remove("tc-pos", "tc-neg");
        const statusEl = document.getElementById("tc-status");
        if (statusEl) statusEl.textContent = message;
        ["tc-intelligence-box", "tc-validation-box", "tc-events-box"].forEach(id => {
            const box = document.getElementById(id);
            if (box) box.hidden = true;
        });
    }

    function syncComparisonInputsFromState(yrs = []) {
        const startSel = document.getElementById("tc-start-preset");
        const endSel = document.getElementById("tc-end-preset");
        const startInp = document.getElementById("tc-start-year");
        const endInp = document.getElementById("tc-end-year");
        if (startInp && comparisonState.requested_start_year !== null) {
            startInp.value = String(comparisonState.requested_start_year);
        }
        if (endInp && comparisonState.requested_end_year !== null) {
            endInp.value = String(comparisonState.requested_end_year);
        }
        if (startSel) {
            const val = comparisonState.requested_start_year;
            startSel.value = (val !== null && yrs.includes(val)) ? String(val) : "";
        }
        if (endSel) {
            const val = comparisonState.requested_end_year;
            endSel.value = (val !== null && yrs.includes(val)) ? String(val) : "";
        }
    }

    function syncTerritorialChangeEntity(entityName, snapshots, entityId = null) {
        const isSameEntity = comparisonState.entity_name === entityName;
        const yrs = (snapshots || []).map(s => s.start_year).filter(y => typeof y === "number");

        const startSel = document.getElementById("tc-start-preset");
        const endSel = document.getElementById("tc-end-preset");
        [startSel, endSel].forEach(sel => {
            if (!sel) return;
            sel.innerHTML = `<option value="">Custom / Snapshots...</option>` + yrs.map(y =>
                `<option value="${y}">${formatYearLabel(y)}</option>`
            ).join("");
        });

        if (!isSameEntity) {
            if (tcAbortCtrl) tcAbortCtrl.abort();
            comparisonState.request_id += 1;
            comparisonState.entity_id = entityId || null;
            comparisonState.entity_name = entityName || null;
            comparisonState.requested_start_year = yrs.length > 0 ? yrs[0] : null;
            comparisonState.actual_start_snapshot_year = null;
            comparisonState.requested_end_year = yrs.length > 0 ? yrs[yrs.length - 1] : null;
            comparisonState.actual_end_snapshot_year = null;
            comparisonState.comparison_status = "idle";
            clearTerritorialChangeLayers();
            resetTerritorialChangeMetrics("Click Compare or change a year to compute territorial change.");
        } else if (entityId) {
            comparisonState.entity_id = entityId;
        }

        const nameEl = document.getElementById("tc-entity-name");
        if (nameEl) nameEl.textContent = comparisonState.entity_name || "—";
        syncComparisonInputsFromState(yrs);
    }

    function applyTerritorialChangeToggle(key) {
        const layer = tcLayers[key];
        const chk = document.getElementById(`tc-toggle-${key}`);
        if (!dossierMap || !layer || !chk) return;
        if (chk.checked) {
            if (!dossierMap.hasLayer(layer)) layer.addTo(dossierMap);
        } else {
            if (dossierMap.hasLayer(layer)) dossierMap.removeLayer(layer);
        }
    }

    async function runTerritorialChangeComparison() {
        const entity = comparisonState.entity_name || activeDossierEntity;
        const startInp = document.getElementById("tc-start-year");
        const endInp = document.getElementById("tc-end-year");
        const statusEl = document.getElementById("tc-status");
        if (!entity) {
            comparisonState.comparison_status = "error";
            if (statusEl) statusEl.textContent = "Select a historical entity first.";
            return;
        }
        const y1 = parseInt(startInp?.value, 10);
        const y2 = parseInt(endInp?.value, 10);
        if (isNaN(y1) || isNaN(y2)) {
            comparisonState.comparison_status = "error";
            clearTerritorialChangeLayers();
            resetTerritorialChangeMetrics("Enter valid integer Start and End years.");
            return;
        }

        if (tcAbortCtrl) tcAbortCtrl.abort();
        tcAbortCtrl = new AbortController();
        const reqId = ++comparisonState.request_id;
        comparisonState.entity_name = entity;
        comparisonState.requested_start_year = y1;
        comparisonState.requested_end_year = y2;
        comparisonState.actual_start_snapshot_year = null;
        comparisonState.actual_end_snapshot_year = null;
        comparisonState.comparison_status = "loading";

        clearTerritorialChangeLayers();
        resetTerritorialChangeMetrics(`Computing PostGIS change (${formatYearLabel(y1)} → ${formatYearLabel(y2)})...`, "...");

        try {
            const url = `/api/dossier/territorial-change/?entity=${encodeURIComponent(entity)}&start_year=${encodeURIComponent(y1)}&end_year=${encodeURIComponent(y2)}`;
            const res = await fetch(url, { signal: tcAbortCtrl.signal });
            const data = await res.json();
            if (reqId !== comparisonState.request_id) return;

            if (!res.ok) {
                comparisonState.comparison_status = "error";
                resetTerritorialChangeMetrics(data.error || `Comparison failed (HTTP ${res.status}).`);
                return;
            }
            if (!data.available) {
                comparisonState.comparison_status = "unavailable";
                resetTerritorialChangeMetrics(
                    `${data.entity_name} has no valid snapshot for ${formatYearLabel(y1)} or ${formatYearLabel(y2)} (span: ${formatYearLabel(data.min_year)} – ${formatYearLabel(data.max_year)}).`
                );
                return;
            }

            const sSnapObj = data.start_snapshot || {};
            const eSnapObj = data.end_snapshot || {};
            const sSnap = sSnapObj.snapshot_year;
            const eSnap = eSnapObj.snapshot_year;
            comparisonState.entity_id = data.iso3 || comparisonState.entity_id;
            comparisonState.entity_name = data.entity_name;
            comparisonState.requested_start_year = data.requested_start_year;
            comparisonState.actual_start_snapshot_year = sSnap;
            comparisonState.requested_end_year = data.requested_end_year;
            comparisonState.actual_end_snapshot_year = eSnap;
            comparisonState.comparison_status = "ready";
            const startSel = document.getElementById("tc-start-preset");
            const endSel = document.getElementById("tc-end-preset");
            const availYrs = data.available_years || [];
            if (startSel) startSel.value = availYrs.includes(data.requested_start_year) ? String(data.requested_start_year) : "";
            if (endSel) endSel.value = availYrs.includes(data.requested_end_year) ? String(data.requested_end_year) : "";

            const m = data.metrics || {};
            const fmtKm = (v) => (typeof v === "number" ? `${v.toLocaleString(undefined, { maximumFractionDigits: 1 })} km²` : "—");
            document.getElementById("tc-val-start").textContent = fmtKm(m.start_area_km2);
            document.getElementById("tc-val-end").textContent = fmtKm(m.end_area_km2);
            document.getElementById("tc-val-gained").textContent = `+${fmtKm(m.gained_area_km2)}`;
            document.getElementById("tc-val-lost").textContent = `-${fmtKm(m.lost_area_km2)}`;
            document.getElementById("tc-val-retained").textContent = fmtKm(m.retained_area_km2);

            const netEl = document.getElementById("tc-val-net");
            if (netEl) {
                const sign = m.net_change_km2 > 0 ? "+" : "";
                const pctStr = typeof m.pct_change === "number" ? ` (${sign}${m.pct_change}%)` : "";
                netEl.textContent = `${sign}${fmtKm(m.net_change_km2)}${pctStr}`;
                netEl.classList.remove("tc-pos", "tc-neg");
                if (m.net_change_km2 > 0) netEl.classList.add("tc-pos");
                else if (m.net_change_km2 < 0) netEl.classList.add("tc-neg");
            }

            const fmtSnapMeta = (reqY, snapObj) => {
                const sY = snapObj.snapshot_year;
                const age = snapObj.snapshot_age || 0;
                return age > 0
                    ? `req ${formatYearLabel(reqY)} → snap ${formatYearLabel(sY)} (diff: ${age}y)`
                    : `${formatYearLabel(sY)} (exact)`;
            };
            const repairedNote = (sSnapObj.repaired_invalid_geometry || eSnapObj.repaired_invalid_geometry)
                ? " • ST_MakeValid applied"
                : "";
            if (statusEl) {
                statusEl.textContent = `${data.entity_name}: ${fmtSnapMeta(data.requested_start_year, sSnapObj)} to ${fmtSnapMeta(data.requested_end_year, eSnapObj)} • ${data.projection}${repairedNote}`;
            }

            // Phase 3: Render Intelligence Summary
            const intelBox = document.getElementById("tc-intelligence-box");
            if (intelBox && data.intelligence) {
                intelBox.hidden = false;
                const tagEl = document.getElementById("tc-regime-tag");
                const sumEl = document.getElementById("tc-intel-summary");
                if (tagEl) tagEl.textContent = data.intelligence.regime || "Analysis";
                if (sumEl) sumEl.textContent = data.intelligence.summary_text || "";
            }

            // Phase 3: Render Historical Data Validation & Reliability
            const valBox = document.getElementById("tc-validation-box");
            if (valBox && data.validation) {
                valBox.hidden = false;
                const badgeEl = document.getElementById("tc-reliability-badge");
                const metaEl = document.getElementById("tc-identity-meta");
                const warnEl = document.getElementById("tc-warning-list");
                const rel = data.validation.reliability_level || "moderate";
                if (badgeEl) {
                    badgeEl.textContent = rel;
                    badgeEl.className = `tc-reliability-badge tc-rel-${rel}`;
                }
                if (metaEl) {
                    const codes = (data.validation.iso3_values || []).join(", ") || "—";
                    const ds = (data.validation.source_datasets || []).join(", ") || "—";
                    metaEl.textContent = `${data.validation.classification || "Polity"} • Codes: ${codes} • Source: ${ds}`;
                }
                if (warnEl) {
                    const warns = data.validation.warnings || [];
                    warnEl.innerHTML = warns.length
                        ? warns.map(w => `<li class="tc-warning-item">${w.message}</li>`).join("")
                        : `<li class="tc-warning-item">All geometric and snapshot continuity checks passed.</li>`;
                }
                const auditKv = document.getElementById("tc-audit-kv");
                const audit = data.validation.calculation_audit;
                if (auditKv && audit) {
                    const maxRes = Math.max(audit.start_residual_km2 || 0, audit.end_residual_km2 || 0, audit.net_residual_km2 || 0);
                    const consText = audit.is_consistent
                        ? `PASS (max Δ ${maxRes.toFixed(2)} km² ≤ ${audit.tolerance_km2})`
                        : `INVALID (max Δ ${maxRes.toFixed(2)} km²)`;
                    auditKv.innerHTML = `
                        <div class="atlas-kv-row"><dt>Geometry Validity</dt><dd class="atlas-mono">${audit.geometry_validity}</dd></div>
                        <div class="atlas-kv-row"><dt>Coverage Status</dt><dd class="atlas-mono">${data.validation.geometry_coverage_status || "complete"}</dd></div>
                        <div class="atlas-kv-row"><dt>Snapshot Accuracy</dt><dd class="atlas-mono">${audit.snapshot_accuracy}</dd></div>
                        <div class="atlas-kv-row"><dt>Entity Matching</dt><dd class="atlas-mono">${audit.entity_matching_confidence}</dd></div>
                        <div class="atlas-kv-row"><dt>Math Consistency</dt><dd class="atlas-mono">${consText}</dd></div>
                    `;
                }
            }

            // Phase 3: Render Correlated Events & Lineage
            const evBox = document.getElementById("tc-events-box");
            const evList = document.getElementById("tc-events-list");
            if (evBox && evList) {
                evBox.hidden = false;
                const evs = data.correlated_events || [];
                if (evs.length === 0) {
                    evList.innerHTML = `<span class="atlas-muted-note">${data.event_correlation_note || "No verified historical event or Neo4j lineage records exist for this period."}</span>`;
                } else {
                    evList.innerHTML = evs.map(ev => {
                        const isApprox = ev.correlation_type !== "verified_lineage";
                        const badge = isApprox ? "Approx. Temporal (GDELT)" : "Verified Lineage (Neo4j)";
                        const ents = (ev.associated_entities || []).join(" • ");
                        return `
                            <div class="tc-event-item ${isApprox ? "tc-event-approx" : ""}">
                                <strong>${ev.year ?? "?"}</strong> &mdash; ${ev.event_name}
                                <div style="font-size:0.69rem; color:#6b5f4f;">
                                    [${badge}] ${ev.category || ""} ${ents ? "• " + ents : ""} • Source: ${ev.source}
                                </div>
                            </div>
                        `;
                    }).join("");
                }
            }

            if (dossierMap && data.geojson) {
                initDossierLeafletMap();
                const styles = {
                    retained: { pane: "changeOverlayPane", color: "#435666", weight: 1.1, fillColor: "#6e8599", fillOpacity: 0.34 },
                    lost: { pane: "changeOverlayPane", color: "#8f342b", weight: 1.4, fillColor: "#c25b50", fillOpacity: 0.44 },
                    gained: { pane: "changeOverlayPane", color: "#2b593a", weight: 1.4, fillColor: "#4f8a63", fillOpacity: 0.44 },
                    start: { pane: "changeOverlayPane", color: "#5d4f3c", weight: 2.0, dashArray: "6,4", fill: false },
                    end: { pane: "changeOverlayPane", color: "#24311f", weight: 2.2, fill: false },
                };
                const catLabels = {
                    retained: "Retained Territory",
                    lost: "Lost Territory",
                    gained: "Gained Territory",
                    start: "Start Boundary",
                    end: "End Boundary",
                };
                ["retained", "lost", "gained", "start", "end"].forEach(key => {
                    const fc = data.geojson[key];
                    if (fc && fc.features && fc.features.length > 0) {
                        tcLayers[key] = L.geoJSON(fc, {
                            pane: "changeOverlayPane",
                            style: () => styles[key],
                            onEachFeature: (feat, layer) => {
                                const areaVal = typeof feat.properties?.area_km2 === "number"
                                    ? `${feat.properties.area_km2.toLocaleString()} km²`
                                    : (key === "start" ? `${m.start_area_km2.toLocaleString()} km²` : `${m.end_area_km2.toLocaleString()} km²`);
                                const reqSpan = `${formatYearLabel(data.requested_start_year)} → ${formatYearLabel(data.requested_end_year)}`;
                                layer.bindTooltip(`<strong>${data.entity_name}</strong> (${catLabels[key]})<br><span style="font-size:0.76rem;">${areaVal}</span>`, { sticky: true });
                                layer.bindPopup(`
                                    <div style="font-size:0.8rem; line-height:1.4; min-width:190px;">
                                        <strong>${data.entity_name}</strong><br>
                                        <span style="color:#4c5d40; font-weight:600;">${catLabels[key]}</span><br>
                                        <span>Area: <strong>${areaVal}</strong></span><br>
                                        <span>Start Snapshot: <strong>${formatYearLabel(sSnap)}</strong></span><br>
                                        <span>End Snapshot: <strong>${formatYearLabel(eSnap)}</strong></span><br>
                                        <span style="color:#6b5f4f;">Requested: ${reqSpan}</span>
                                    </div>
                                `);
                            },
                        });
                        applyTerritorialChangeToggle(key);
                    }
                });

                const legend = document.getElementById("tc-map-legend");
                const legendTitle = document.getElementById("tc-legend-title");
                if (legend) legend.hidden = false;
                if (legendTitle) {
                    const sNote = sSnapObj.snapshot_age > 0 ? `${formatYearLabel(sSnap)} [req ${formatYearLabel(data.requested_start_year)}]` : formatYearLabel(sSnap);
                    const eNote = eSnapObj.snapshot_age > 0 ? `${formatYearLabel(eSnap)} [req ${formatYearLabel(data.requested_end_year)}]` : formatYearLabel(eSnap);
                    legendTitle.textContent = `${data.entity_name}: ${sNote} → ${eNote}`;
                }

                const bounds = L.featureGroup(Object.values(tcLayers).filter(Boolean)).getBounds();
                if (bounds.isValid()) {
                    dossierMap.fitBounds(bounds, { padding: [45, 45], maxZoom: 6 });
                }
            }
        } catch (err) {
            if (err.name === "AbortError" || reqId !== comparisonState.request_id) return;
            console.warn("Territorial change comparison error:", err);
            comparisonState.comparison_status = "error";
            resetTerritorialChangeMetrics("Network or server error during comparison.");
        }
    }

    document.getElementById("tc-compare-btn")?.addEventListener("click", runTerritorialChangeComparison);
    document.getElementById("tc-reset-btn")?.addEventListener("click", () => {
        if (tcAbortCtrl) tcAbortCtrl.abort();
        comparisonState.request_id += 1;
        comparisonState.actual_start_snapshot_year = null;
        comparisonState.actual_end_snapshot_year = null;
        comparisonState.comparison_status = "idle";
        clearTerritorialChangeLayers();
        resetTerritorialChangeMetrics("Comparison cleared.");
    });
    document.getElementById("tc-start-preset")?.addEventListener("change", (e) => {
        const inp = document.getElementById("tc-start-year");
        if (inp && e.target.value) {
            inp.value = e.target.value;
            runTerritorialChangeComparison();
        }
    });
    document.getElementById("tc-end-preset")?.addEventListener("change", (e) => {
        const inp = document.getElementById("tc-end-year");
        if (inp && e.target.value) {
            inp.value = e.target.value;
            runTerritorialChangeComparison();
        }
    });
    document.getElementById("tc-start-year")?.addEventListener("change", () => {
        if (comparisonState.entity_name) runTerritorialChangeComparison();
    });
    document.getElementById("tc-end-year")?.addEventListener("change", () => {
        if (comparisonState.entity_name) runTerritorialChangeComparison();
    });
    document.getElementById("tc-jump-start-btn")?.addEventListener("click", () => {
        const v = parseInt(document.getElementById("tc-start-year")?.value, 10);
        if (!isNaN(v)) setSelectedYear(v, true);
    });
    document.getElementById("tc-jump-end-btn")?.addEventListener("click", () => {
        const v = parseInt(document.getElementById("tc-end-year")?.value, 10);
        if (!isNaN(v)) setSelectedYear(v, true);
    });
    ["gained", "lost", "retained", "start", "end"].forEach(key => {
        document.getElementById(`tc-toggle-${key}`)?.addEventListener("change", () => applyTerritorialChangeToggle(key));
    });

    loadAllSovereignNations();
    initGlobe();

    if (new URLSearchParams(window.location.search).get("view") === "dossier") {
        switchWorkspaceView("dossier");
    }
});
