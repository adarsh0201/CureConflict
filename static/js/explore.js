/**
 * WESTPHALIA World Observatory & State Dossier Controller
 * Deterministic 3D Globe + Nation Profile, Editorial Live News & Historical State Dossier.
 */
document.addEventListener("DOMContentLoaded", () => {
    // Deterministic, colour-vision-accessible 12-colour cartographic palettes (display choice only)
    const GLOBE_PALETTE_LIGHT = [
        "#4E79A7", "#D97B48", "#59A14F", "#B07AA1",
        "#3E8E8A", "#C79A3B", "#8C5A4C", "#6B8E5E",
        "#C85A53", "#5A6E8C", "#A68A5B", "#7A6A9B",
    ];
    const GLOBE_PALETTE_DARK = [
        "#3B6EA5", "#B86238", "#3F8254", "#8E5E82",
        "#2F7B78", "#A67E2E", "#7A4C3E", "#527A4E",
        "#A84642", "#4B5F82", "#8A7146", "#66568A",
    ];

    // Deterministic neighbour-separated indices across major regions (South Asia, East Asia,
    // Europe, Middle East, Africa, North America, South America) — purely visual, non-political.
    const COUNTRY_COLOR_INDEX = {
        // South Asia
        IND: 0, PAK: 1, CHN: 5, BGD: 2, NPL: 3, LKA: 4, AFG: 6, MMR: 8, BTN: 7,
        // East & Southeast Asia
        JPN: 0, KOR: 1, PRK: 8, MNG: 2, TWN: 4, VNM: 3, THA: 6, IDN: 7, PHL: 9, MYS: 10,
        // Europe
        FRA: 0, DEU: 1, POL: 2, UKR: 4, ITA: 3, ESP: 5, GBR: 6, ROU: 7, RUS: 9,
        BLR: 8, SWE: 10, NOR: 0, FIN: 1, TUR: 11, GRC: 4, AUT: 11, CHE: 8, NLD: 9, BEL: 5,
        // Middle East
        IRN: 0, IRQ: 2, SYR: 3, SAU: 5, ISR: 4, EGY: 1, JOR: 6, YEM: 8, ARE: 9, OMN: 10,
        // Africa
        SDN: 0, ETH: 2, KEN: 4, NGA: 1, ZAF: 0, COD: 3, DZA: 5, MAR: 6, LBY: 7,
        TZA: 8, AGO: 9, NAM: 10, BWA: 2, ZWE: 11, SOM: 6, TCD: 8, NER: 9, MLI: 10,
        // North America
        USA: 0, CAN: 2, MEX: 1, CUB: 4, GTM: 3,
        // South America
        BRA: 2, ARG: 0, COL: 1, PER: 3, VEN: 4, CHL: 5, BOL: 6, ECU: 7, PRY: 8, URY: 9,
    };

    function getCountryColorSlot(feat) {
        const props = (feat && feat.properties) || {};
        const iso3 = (props.ISO_A3 && props.ISO_A3 !== "-99" ? props.ISO_A3 : (props.ADM0_A3 || "")).toUpperCase();
        if (iso3 && Object.prototype.hasOwnProperty.call(COUNTRY_COLOR_INDEX, iso3)) {
            return COUNTRY_COLOR_INDEX[iso3];
        }
        const key = iso3 || String(props.ADMIN || props.NAME || "UNK");
        let hash = 2166136261;
        for (let i = 0; i < key.length; i++) {
            hash ^= key.charCodeAt(i);
            hash = Math.imul(hash, 16777619);
        }
        return Math.abs(hash) % GLOBE_PALETTE_LIGHT.length;
    }

    function getCountryFillColor(feat, isDark, isHighlighted) {
        if (isHighlighted) {
            return isDark ? "#6897D4" : "#1B365D";
        }
        const slot = getCountryColorSlot(feat);
        return (isDark ? GLOBE_PALETTE_DARK : GLOBE_PALETTE_LIGHT)[slot];
    }

    function escapeHtml(str) {
        return String(str == null ? "" : str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    const state = {
        globe: null,
        countriesGeo: [],
        allNations: [],
        selectedCountry: null,
        hoveredCountry: null,
        newsMode: "country", // 'country' or 'global'
        cachedRiskScores: [],
        cachedMatrices: [],
        cachedEvents: []
    };

    const drawer = document.getElementById("nation-drawer");
    const closeBtn = document.getElementById("drawer-close-btn");
    const searchInput = document.getElementById("country-search-input");

    const tooltipEl = document.getElementById("globe-hover-tooltip");

    function renderHoverTooltip(name, iso3 = "", region = "") {
        if (!tooltipEl) return;
        const meta = [iso3, region].filter(Boolean).join(" · ");
        tooltipEl.innerHTML = `
            <span class="tooltip-country-name">${escapeHtml(name)}</span>
            ${meta ? `<span class="tooltip-country-meta">${escapeHtml(meta)}</span>` : ""}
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

        function getEffectiveTheme() {
            return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
        }

        function applyGlobeTheme(worldInst, theme) {
            if (!worldInst) return;
            const isDark = theme === "dark";
            worldInst
                .globeImageUrl(
                    isDark
                        ? "//cdn.jsdelivr.net/npm/three-globe/example/img/earth-night.jpg"
                        : "//cdn.jsdelivr.net/npm/three-globe/example/img/earth-blue-marble.jpg"
                )
                .backgroundImageUrl(
                    isDark
                        ? "//cdn.jsdelivr.net/npm/three-globe/example/img/night-sky.png"
                        : null
                )
                .backgroundColor(isDark ? "#0B0D10" : "rgba(0,0,0,0)")
                .atmosphereColor(isDark ? "#6897D4" : "#1B365D")
                .polygonCapColor(d => getCountryFillColor(d, isDark, d === state.hoveredCountry || d === state.selectedCountry))
                .polygonSideColor(() => (isDark ? "rgba(104, 151, 212, 0.22)" : "rgba(27, 54, 93, 0.22)"))
                .polygonStrokeColor(() => (isDark ? "rgba(243, 244, 246, 0.52)" : "rgba(20, 22, 25, 0.72)"));
        }

        const world = Globe()(container)
            .lineHoverPrecision(0)
            .polygonAltitude(0.055)
            .polygonCapColor(feat => getCountryFillColor(feat, getEffectiveTheme() === "dark", feat === state.selectedCountry))
            .polygonSideColor(() => "rgba(27, 54, 93, 0.22)")
            .polygonLabel(() => "")
            .onPolygonHover(hoverD => {
                state.hoveredCountry = hoverD;
                const isDark = getEffectiveTheme() === "dark";
                world
                    .polygonAltitude(d => d === hoverD || d === state.selectedCountry ? 0.11 : 0.055)
                    .polygonCapColor(d => getCountryFillColor(d, isDark, d === hoverD || d === state.selectedCountry));

                if (!hoverD) {
                    if (tooltipEl) {
                        tooltipEl.classList.remove("visible");
                        tooltipEl.setAttribute("aria-hidden", "true");
                    }
                    return;
                }

                const props = hoverD.properties || {};
                const name = props.ADMIN || props.NAME || "Unknown";
                const iso3 = props.ISO_A3 !== "-99" ? props.ISO_A3 : (props.ADM0_A3 || "");
                const region = props.SUBREGION || props.CONTINENT || "";
                renderHoverTooltip(name, iso3, region);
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
                state.countriesGeo = filtered;
                world.polygonsData(filtered);
            });

        applyGlobeTheme(world, getEffectiveTheme());
        window.addEventListener("westphalia:themechange", (ev) => {
            const eff = (ev && ev.detail && ev.detail.effective) || getEffectiveTheme();
            applyGlobeTheme(state.globe, eff);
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
        loadCountryUnrestScore(nation.iso3, nation.name);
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

        // Load Nation Profile, Unrest Score & Live News concurrently
        loadNationProfile(iso3, name);
        loadCountryUnrestScore(iso3, name);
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
            const statesEl = document.getElementById("profile-states");
            if (statesEl) {
                const rawStates = data.total_states;
                const isMissing = !rawStates || /^(data unavailable|unavailable|n\/a|unknown|-|—)$/i.test(String(rawStates).trim());
                statesEl.textContent = isMissing ? "Not reported by source" : String(rawStates);
                statesEl.classList.toggle("stat-value-muted", isMissing);
            }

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

    // 4. Audited, Evidence-Transparent Unrest Score (Country Profile Only)
    function renderCountryUnrestScore(data, countryName) {
        const bodyEl = document.getElementById("wp-unrest-body");
        const tierEl = document.getElementById("wp-unrest-tier");
        if (!bodyEl || !tierEl) return;

        const renderUnavailable = (reason) => {
            tierEl.textContent = "Unavailable";
            tierEl.className = "wp-unrest-tier-badge";
            bodyEl.innerHTML = `
                <p class="wp-unrest-unavailable"><strong>Unrest Score unavailable</strong></p>
                <p class="wp-unrest-reason">${escapeHtml(reason)}</p>
            `;
        };

        if (!data || typeof data !== "object") {
            renderUnavailable("Unable to retrieve unrest activity records for this country right now.");
            return;
        }

        const sig = data.signals || data.components || {};
        const quality = String(data.data_quality || "").toLowerCase();
        const rawScore = data.unrest_score;
        const gdeltCount = Number(sig.gdelt_30d_event_count || 0);
        const procCount = Number(sig.processed_event_30d_count || 0);
        const neo4jHasData = Boolean(sig.neo4j_has_data);

        // Strict honesty guard: never present synthetic regional fallbacks or invalid numbers as live scores
        if (
            quality === "insufficient_observations" ||
            typeof rawScore !== "number" ||
            Number.isNaN(rawScore) ||
            rawScore < 0 ||
            rawScore > 100 ||
            (gdeltCount === 0 && procCount === 0 && !neo4jHasData)
        ) {
            renderUnavailable(
                `Insufficient observed event coverage for ${countryName || "this country"} over the rolling ${Number(data.observation_window_days || 30)}-day window and no structural Neo4j baseline. Westphalia does not substitute zero or synthetic priors as a live score.`
            );
            return;
        }

        const score = Math.round(rawScore);
        let tierLabel = "Low Activity";
        let tierClass = "tier-low";
        if (score > 75) {
            tierLabel = "High Activity";
            tierClass = "tier-high";
        } else if (score > 50) {
            tierLabel = "Elevated Activity";
            tierClass = "tier-elevated";
        } else if (score > 25) {
            tierLabel = "Moderate Activity";
            tierClass = "tier-moderate";
        }

        tierEl.textContent = quality === "partial" ? `${tierLabel} • Partial` : tierLabel;
        tierEl.className = `wp-unrest-tier-badge ${tierClass}`;

        const windowDays = Number(data.observation_window_days || 30);
        const lastRefresh = data.last_data_refresh ? String(data.last_data_refresh).slice(0, 10) : null;
        let freshnessLabel = lastRefresh || "Timestamp unavailable";
        if (lastRefresh) {
            const ageDays = Math.floor((Date.now() - new Date(lastRefresh).getTime()) / (1000 * 60 * 60 * 24));
            if (!Number.isNaN(ageDays) && ageDays > 14) {
                freshnessLabel = `${lastRefresh} (Stale: ${ageDays}d old)`;
            }
        }

        const sourceCats = [];
        if (gdeltCount > 0) sourceCats.push(`GDELT (${gdeltCount} events)`);
        if (procCount > 0) sourceCats.push(`Processed RSS/News (${procCount} events)`);
        if (neo4jHasData) sourceCats.push("Neo4j Structural Context");

        const coverageSummary =
            quality === "available"
                ? `Observed events + structural baseline (${data.confidence || "medium"} coverage)`
                : `Partial coverage (${data.confidence || "medium"}; one signal component uses fallback)`;

        bodyEl.innerHTML = `
            <div class="wp-unrest-score-row">
                <span class="wp-unrest-score-num">${score}</span>
                <span class="wp-unrest-score-scale">out of 100 &middot; ${escapeHtml(data.methodology_version || "unrest-v2.1-audited")}</span>
            </div>
            <div class="wp-unrest-bar-track" role="progressbar" aria-valuenow="${score}" aria-valuemin="0" aria-valuemax="100" aria-label="Descriptive unrest activity indicator">
                <div class="wp-unrest-bar-fill" style="width:${Math.max(4, score)}%;"></div>
            </div>
            <dl class="wp-unrest-meta-list">
                <div class="wp-unrest-meta-row"><dt>Observation Period</dt><dd>Rolling ${windowDays}-day window</dd></div>
                <div class="wp-unrest-meta-row"><dt>Last Updated</dt><dd>${escapeHtml(freshnessLabel)}</dd></div>
                <div class="wp-unrest-meta-row"><dt>Data Coverage</dt><dd>${escapeHtml(coverageSummary)}</dd></div>
                <div class="wp-unrest-meta-row"><dt>Source Categories</dt><dd>${escapeHtml(sourceCats.join(" · ") || "Limited")}</dd></div>
            </dl>
            <p class="wp-unrest-explain">
                Rule-based descriptive indicator combining rolling ${windowDays}-day deduplicated Goldstein event intensity with read-only Neo4j structural friction. Not a forecast of war, regime collapse, or political stability.
            </p>
        `;
    }

    async function loadCountryUnrestScore(iso3, countryName) {
        const bodyEl = document.getElementById("wp-unrest-body");
        const tierEl = document.getElementById("wp-unrest-tier");
        if (bodyEl) bodyEl.innerHTML = `<p class="wp-unrest-reason">Loading unrest activity coverage...</p>`;
        if (tierEl) {
            tierEl.textContent = "Loading";
            tierEl.className = "wp-unrest-tier-badge";
        }
        try {
            const code = (iso3 && iso3 !== "-99") ? iso3 : countryName;
            const res = await fetch(`/api/unrest-score/${encodeURIComponent(code)}/`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            renderCountryUnrestScore(data, countryName);
        } catch (err) {
            console.warn("Unrest score fetch failed:", err);
            renderCountryUnrestScore(null, countryName);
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

    function formatShortDate(dateString) {
        if (!dateString) return "";
        const dt = new Date(dateString);
        if (isNaN(dt.getTime())) return "";
        return dt.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
    }

    function renderNewsCard(ev) {
        const isStructured = (ev.record_kind || "").toUpperCase() === "STRUCTURED_EVENT";
        const headline = (ev.display_headline || ev.headline || ev.title || ev.raw_event_title || "").trim() || "Untitled Record";
        const publisher = (ev.publisher_name || ev.source || ev.source_name || "Source Unavailable").trim();
        const articleUrl = (ev.article_url || ev.url || ev.raw_event_url || "").trim();
        const excerpt = (ev.summary || ev.excerpt || ev.description || "").trim();
        const category = (ev.category || ev.event_category || "").trim();
        const cameoCode = (ev.cameo_code || "").trim();
        const actors = Array.isArray(ev.actors) ? ev.actors.filter(Boolean) : [];
        const territories = Array.isArray(ev.territories) ? ev.territories.filter(Boolean) : [];
        const dupCount = Number(ev.duplicate_count || 1);
        const indStatus = (ev.independence_status || "").toUpperCase();
        const indNote = (ev.independence_note || "").trim();
        const attrNote = (ev.attribution_note || "").trim();

        let timeLabel = "";
        let secondaryTimeLabel = "";
        if (isStructured) {
            const eventDate = formatShortDate(ev.event_occurred_at);
            timeLabel = eventDate ? `Event date: ${eventDate}` : "Event date unavailable";
            if (ev.ingested_at) {
                secondaryTimeLabel = `Ingested ${formatTimeAgo(ev.ingested_at)}`;
            }
        } else {
            const pubTs = ev.published_at || ev.timestamp || "";
            timeLabel = pubTs ? `Published ${formatTimeAgo(pubTs)}` : "Publication time unavailable";
            if (ev.event_occurred_at) {
                const evDate = formatShortDate(ev.event_occurred_at);
                if (evDate) secondaryTimeLabel = `Event date: ${evDate}`;
            }
        }

        const contextTags = [];
        territories.forEach(t => contextTags.push(t));
        actors.forEach(a => {
            if (!contextTags.some(x => x.toLowerCase() === a.toLowerCase())) {
                contextTags.push(a);
            }
        });

        const kindBadge = isStructured
            ? `<span class="wp-news-kind-badge is-structured">${articleUrl ? "Structured Event · Source Link" : "Structured Event · No Linked Article"}</span>`
            : `<span class="wp-news-kind-badge is-article">Published Article</span>`;

        const headlineHtml = articleUrl
            ? `<a href="${escapeHtml(articleUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(headline)}</a>`
            : `<span>${escapeHtml(headline)}</span>`;

        const showIndNotice = (indStatus === "LIKELY_SYNDICATED" || indStatus === "SAME_EVENT_RELATED") && indNote;

        return `
            <article class="wp-news-card ${isStructured ? "is-structured-event" : "is-published-article"}" data-record-kind="${escapeHtml(ev.record_kind || "ARTICLE")}" data-quality-tier="${escapeHtml(ev.quality_tier || "")}">
                <div class="wp-news-meta">
                    <span class="wp-news-source">${escapeHtml(publisher)}</span>
                    <span class="wp-news-time">${escapeHtml(timeLabel)}</span>
                </div>
                <div class="wp-news-kind-row">
                    ${kindBadge}
                    ${secondaryTimeLabel ? `<span class="wp-news-subtime">${escapeHtml(secondaryTimeLabel)}</span>` : ""}
                </div>
                <h4 class="wp-news-headline">${headlineHtml}</h4>
                ${excerpt ? `<p class="wp-news-excerpt">${escapeHtml(excerpt.slice(0, 240))}${excerpt.length > 240 ? "…" : ""}</p>` : ""}
                ${isStructured && attrNote ? `<p class="wp-news-attr-note">${escapeHtml(attrNote)}</p>` : ""}
                ${!isStructured && !articleUrl && attrNote ? `<p class="wp-news-attr-note">${escapeHtml(attrNote)}</p>` : ""}
                ${showIndNotice ? `<p class="wp-news-ind-note">${escapeHtml(indNote)}</p>` : ""}
                <div class="wp-news-footer">
                    ${category ? `<span class="wp-news-category">${escapeHtml(category)}</span>` : ""}
                    ${isStructured && cameoCode ? `<span class="wp-news-cameo-pill">CAMEO ${escapeHtml(cameoCode)}</span>` : ""}
                    ${contextTags.slice(0, 3).map(tag => `<span class="wp-news-entity-pill">${escapeHtml(tag)}</span>`).join("")}
                    ${dupCount > 1 ? `<span class="wp-news-dup-pill">${dupCount} matching records</span>` : ""}
                    ${articleUrl ? `<a class="wp-news-ext-link" href="${escapeHtml(articleUrl)}" target="_blank" rel="noopener noreferrer">${isStructured ? "Source reference ↗" : "Original article ↗"}</a>` : ""}
                </div>
            </article>
        `;
    }

    function populateNewsFeed(articles, countryName = "") {
        const container = document.getElementById("news-feed-container");
        if (!container) return;

        const items = Array.isArray(articles) ? articles : (articles?.results || []);

        if (items.length === 0) {
            container.innerHTML = `
                <div class="context-card" style="text-align:center; padding:1.25rem;">
                    <p style="font-size:0.88rem; color:var(--wp-text-secondary); margin:0;">
                        No verifiable news articles or structured event records found for <strong>${escapeHtml(countryName || "this nation")}</strong>.
                        Switch to <strong>Global Headlines</strong> above to inspect worldwide reporting.
                    </p>
                </div>`;
            return;
        }

        const publishedArticles = items.filter(ev => (ev.record_kind || "ARTICLE").toUpperCase() !== "STRUCTURED_EVENT");
        const structuredEvents = items.filter(ev => (ev.record_kind || "").toUpperCase() === "STRUCTURED_EVENT");

        const sections = [];

        if (publishedArticles.length > 0) {
            sections.push(`
                <div class="wp-news-section">
                    <div class="wp-news-section-header">
                        <span class="wp-news-section-title">Published Articles</span>
                        <span class="wp-news-section-count">${publishedArticles.length}</span>
                    </div>
                    <div class="wp-news-list">
                        ${publishedArticles.slice(0, 12).map(renderNewsCard).join("")}
                    </div>
                </div>
            `);
        } else if (structuredEvents.length > 0 && countryName) {
            sections.push(`
                <div class="wp-news-empty-articles-note">
                    No directly linked news articles matched <strong>${escapeHtml(countryName)}</strong> in the current feed window. Structured geopolitical event records are listed below.
                </div>
            `);
        }

        if (structuredEvents.length > 0) {
            sections.push(`
                <div class="wp-news-section">
                    <div class="wp-news-section-header">
                        <span class="wp-news-section-title">Structured Event Records</span>
                        <span class="wp-news-section-count">${structuredEvents.length}</span>
                    </div>
                    <p class="wp-news-section-subtitle">
                        Automated dataset entries (GDELT) — not directly linked publisher articles.
                    </p>
                    <div class="wp-news-list">
                        ${structuredEvents.slice(0, 10).map(renderNewsCard).join("")}
                    </div>
                </div>
            `);
        }

        container.innerHTML = sections.join("");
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

            // Theme-compatible Esri Light/Dark Gray basemap (single-world, attribution preserved)
            const ESRI_TILES = {
                light: {
                    base: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
                    ref: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
                },
                dark: {
                    base: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
                    ref: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
                },
            };
            let appliedAtlasTheme = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
            const initTiles = ESRI_TILES[appliedAtlasTheme];

            const baseLayer = L.tileLayer(
                initTiles.base,
                { attribution: "Tiles &copy; Esri", maxZoom: 16, zIndex: 1, noWrap: true, bounds: worldBounds }
            ).addTo(dossierMap);

            const modernLabelsLayer = L.tileLayer(
                initTiles.ref,
                { attribution: "Tiles &copy; Esri", maxZoom: 16, opacity: 0.55, zIndex: 2, noWrap: true, bounds: worldBounds }
            ).addTo(dossierMap);

            window.addEventListener("westphalia:themechange", (ev) => {
                const nextTheme = (ev && ev.detail && ev.detail.effective) === "dark" ? "dark" : "light";
                if (nextTheme === appliedAtlasTheme) return;
                appliedAtlasTheme = nextTheme;
                const nextTiles = ESRI_TILES[nextTheme];
                baseLayer.setUrl(nextTiles.base);
                modernLabelsLayer.setUrl(nextTiles.ref);
            });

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

    const wikiSummaryClientCache = new Map();
    const WIKI_SUMMARY_CACHE_MAX = 30;
    let activeWikiRequestId = 0;

    function putWikiSummaryCache(normKey, data) {
        if (!normKey || !data || !data.extract) return;
        if (wikiSummaryClientCache.size >= WIKI_SUMMARY_CACHE_MAX) {
            const oldestKey = wikiSummaryClientCache.keys().next().value;
            if (oldestKey !== undefined) wikiSummaryClientCache.delete(oldestKey);
        }
        wikiSummaryClientCache.set(normKey, data);
    }

    async function fetchDossierWikipediaSummary(entityName, signal, requestId, force = false) {
        const wikiEl = document.getElementById("dossier-wiki-content");
        const descEl = document.getElementById("dossier-ov-desc");
        const flagEl = document.getElementById("dossier-flag");
        if (!wikiEl || !entityName) return;

        const normKey = entityName.trim().toLowerCase();
        const wikiReqId = ++activeWikiRequestId;
        const isCurrent = () =>
            wikiReqId === activeWikiRequestId &&
            requestId === activeDossierRequestId &&
            (!activeDossierEntity || activeDossierEntity.trim().toLowerCase() === normKey);

        const applyWiki = (data) => {
            if (!isCurrent()) return;
            const thumbUrl = typeof data.thumbnail?.source === "string" && /^https?:\/\//i.test(data.thumbnail.source)
                ? data.thumbnail.source
                : "";
            const rawExtract = data.extract || "No summary text available.";
            const safeTitle = escapeDossierHtml(data.title || entityName);
            const safeExtract = escapeDossierHtml(rawExtract);
            const rawUrl = data.content_urls?.desktop?.page || `https://en.wikipedia.org/wiki/${encodeURIComponent(entityName)}`;
            const safeUrl = /^https?:\/\//i.test(rawUrl)
                ? escapeDossierHtml(rawUrl)
                : `https://en.wikipedia.org/wiki/${encodeURIComponent(entityName)}`;

            if (flagEl && thumbUrl) {
                flagEl.src = thumbUrl;
                flagEl.style.display = "block";
            }
            if (descEl) {
                const snippet = rawExtract.length > 260 ? `${rawExtract.slice(0, 257)}...` : rawExtract;
                descEl.innerHTML = `<strong>External summary &mdash; Wikipedia (unverified):</strong> ${escapeDossierHtml(snippet)}`;
            }
            wikiEl.innerHTML = `
                <div class="wp-wiki-summary-card">
                    <div class="wp-wiki-unverified-banner">
                        <strong>External summary &mdash; Wikipedia (unverified)</strong>
                        Crowdsourced external reference only; not independently verified or part of Westphalia&rsquo;s curated historical evidence.
                    </div>
                    ${thumbUrl ? `<img src="${escapeDossierHtml(thumbUrl)}" alt="${safeTitle}" class="dossier-wiki-thumb">` : ""}
                    <strong class="wp-wiki-title">${safeTitle}</strong>
                    <p class="wp-wiki-body">${safeExtract}</p>
                    <a href="${safeUrl}" target="_blank" rel="noopener noreferrer" class="dossier-wiki-link">Read full article on Wikipedia &rarr;</a>
                </div>
            `;
        };

        if (!force && wikiSummaryClientCache.has(normKey)) {
            applyWiki(wikiSummaryClientCache.get(normKey));
            return;
        }

        wikiEl.innerHTML = `<span class="atlas-muted-note">Loading external Wikipedia summary for <strong>${escapeDossierHtml(entityName)}</strong>...</span>`;
        if (flagEl) {
            flagEl.style.display = "none";
            flagEl.removeAttribute("src");
        }

        const renderWikiError = (msg) => {
            if (!isCurrent()) return;
            wikiEl.innerHTML = `<span class="atlas-muted-note">${escapeDossierHtml(msg)} <button type="button" class="atlas-tl-btn tc-jump-btn" id="wiki-retry-btn">Retry</button></span>`;
            if (descEl) {
                descEl.textContent = "External summary (Wikipedia — unverified): Unavailable right now.";
            }
            document.getElementById("wiki-retry-btn")?.addEventListener("click", () => {
                const curEntity = activeDossierEntity;
                if (!curEntity) return;
                fetchDossierWikipediaSummary(curEntity, dossierAbortCtrl?.signal, activeDossierRequestId, true);
            });
        };

        try {
            const directRes = await fetch(
                `https://en.wikipedia.org/api/rest_v1/page/summary/${encodeURIComponent(entityName.replace(/ /g, "_"))}`,
                { signal }
            );
            if (!isCurrent()) return;
            if (directRes.ok) {
                const directData = await directRes.json();
                if (!isCurrent()) return;
                if (directData && directData.extract) {
                    putWikiSummaryCache(normKey, directData);
                    applyWiki(directData);
                    return;
                }
            }
            const searchRes = await fetch(
                `https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=${encodeURIComponent(entityName)}&format=json&origin=*&srlimit=1`,
                { signal }
            );
            if (!isCurrent()) return;
            if (searchRes.ok) {
                const searchData = await searchRes.json();
                if (!isCurrent()) return;
                const bestTitle = searchData?.query?.search?.[0]?.title;
                if (bestTitle) {
                    const retryRes = await fetch(
                        `https://en.wikipedia.org/api/rest_v1/page/summary/${encodeURIComponent(bestTitle.replace(/ /g, "_"))}`,
                        { signal }
                    );
                    if (!isCurrent()) return;
                    if (retryRes.ok) {
                        const retryData = await retryRes.json();
                        if (!isCurrent()) return;
                        if (retryData && retryData.extract) {
                            putWikiSummaryCache(normKey, retryData);
                            applyWiki(retryData);
                            return;
                        }
                    }
                }
            }
            if (isCurrent()) {
                wikiEl.innerHTML = `<span class="atlas-muted-note">No external Wikipedia summary found for &ldquo;${escapeDossierHtml(entityName)}&rdquo;.</span>`;
                if (descEl) {
                    descEl.textContent = "External summary (Wikipedia — unverified): No external description available for this entity.";
                }
            }
        } catch (err) {
            if (err.name === "AbortError" || !isCurrent()) return;
            renderWikiError("External Wikipedia summary unavailable right now.");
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

    function renderDossierLineage(lineage, lineageGraph = null, canonicalEntity = null, snapshots = []) {
        const el = document.getElementById("dossier-lineage-list");
        if (!el) return;

        const preds = lineageGraph?.predecessors || [];
        const succs = lineageGraph?.successors || [];
        const edges = (lineageGraph?.timeline && lineageGraph.timeline.length > 0) ? lineageGraph.timeline : (lineage || []);

        if (!canonicalEntity && preds.length === 0 && succs.length === 0 && edges.length === 0) {
            el.innerHTML = `<span class="atlas-muted-note">No Neo4j lineage edges recorded for this entity.</span>`;
            return;
        }

        let html = "";
        if (canonicalEntity) {
            const spanEnd = canonicalEntity.end_year != null ? formatYearLabel(canonicalEntity.end_year) : "Present";
            const spanStart = canonicalEntity.start_year != null ? formatYearLabel(canonicalEntity.start_year) : "?";
            html += `
                <div class="lineage-canon-card">
                    <div class="lineage-canon-top">
                        <strong class="atlas-mono">${canonicalEntity.canonical_id}</strong>
                        <span class="tc-reliability-badge tc-rel-${canonicalEntity.identity_confidence || "moderate"}">${canonicalEntity.verification_status} (${canonicalEntity.identity_confidence})</span>
                    </div>
                    <div class="lineage-canon-meta">
                        ${canonicalEntity.classification} &bull; Lifespan: ${spanStart} &ndash; ${spanEnd} &bull; Snapshots: ${(snapshots || []).length}
                    </div>
                    <div class="lineage-canon-meta">Source: ${canonicalEntity.source_reference || "—"}</div>
                </div>
            `;
        }

        const lineageTargetMetaMap = new Map();
        const registerTargetMeta = (name, meta) => {
            if (name && meta) lineageTargetMetaMap.set(name, meta);
        };

        const renderNavGroup = (label, items, isPred) => {
            if (!items.length) return "";
            const chips = items.map(it => {
                const targetName = isPred ? (it.from_name || it.from_id) : (it.to_name || it.to_id);
                if (it.target_meta) registerTargetMeta(targetName, it.target_meta);
                return `<button type="button" class="lineage-nav-chip" data-lineage-entity="${targetName}" title="${it.relationship} (${it.year || "?"})">${targetName} <span class="lineage-rel-mini">${it.relationship}</span></button>`;
            }).join("");
            return `<div class="lineage-nav-group"><span class="dossier-stat-label">${label}</span><div class="lineage-chip-row">${chips}</div></div>`;
        };

        html += renderNavGroup("Predecessor Entities", preds, true);
        html += renderNavGroup("Successor Entities", succs, false);

        if (edges.length > 0) {
            html += `<div class="lineage-nav-group"><span class="dossier-stat-label">Political Transformations</span>`;
            html += edges.map(item => {
                const fromName = item.from_name || item.from_id;
                const toName = item.to_name || item.to_id;
                if (item.from_meta) registerTargetMeta(fromName, item.from_meta);
                if (item.to_meta) registerTargetMeta(toName, item.to_meta);
                return `
                <div class="dossier-lineage-item">
                    <strong>${item.valid_period || item.year || "?"}</strong> &mdash;
                    <button type="button" class="lineage-inline-link" data-lineage-entity="${fromName}">${fromName}</button>
                    <span class="lineage-rel-badge">${item.relationship}</span>
                    <button type="button" class="lineage-inline-link" data-lineage-entity="${toName}">${toName}</button>
                    ${item.explanation || item.event_name ? `<div class="lineage-expl">${item.explanation || item.event_name}</div>` : ""}
                    <div class="lineage-src-line">${item.verification_status || "verified"} &bull; ${item.source_reference || "Neo4j Lineage"}</div>
                </div>
            `;
            }).join("");
            html += `</div>`;
        }

        el.innerHTML = html;
        el.querySelectorAll("[data-lineage-entity]").forEach(btn => {
            btn.addEventListener("click", () => {
                const target = btn.getAttribute("data-lineage-entity");
                if (target) {
                    const meta = lineageTargetMetaMap.get(target) || null;
                    navigateToAtlasEntity(target, meta, { fitCamera: meta ? Boolean(meta.has_geometry) : true });
                }
            });
        });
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

    let allEntityHistoricalEvents = [];
    let eventMarkerLayer = null;
    let lastEventFilterKey = null;

    function clearEventMarker() {
        if (eventMarkerLayer && dossierMap) {
            dossierMap.removeLayer(eventMarkerLayer);
        }
        eventMarkerLayer = null;
    }

    function applyHistoricalEventFilters(force = false) {
        const q = (document.getElementById("dossier-ev-search")?.value || "").trim().toLowerCase();
        const cat = (document.getElementById("dossier-ev-category")?.value || "").trim();
        const yMinRaw = document.getElementById("dossier-ev-year-min")?.value;
        const yMaxRaw = document.getElementById("dossier-ev-year-max")?.value;
        const yMin = yMinRaw !== "" && yMinRaw != null ? parseInt(yMinRaw, 10) : null;
        const yMax = yMaxRaw !== "" && yMaxRaw != null ? parseInt(yMaxRaw, 10) : null;
        const filterKey = `${q}|${cat}|${yMin ?? ""}|${yMax ?? ""}`;
        if (!force && filterKey === lastEventFilterKey) return;
        lastEventFilterKey = filterKey;

        const filtered = allEntityHistoricalEvents.filter(ev => {
            if (cat && ev.category !== cat) return false;
            if (yMin !== null && !isNaN(yMin) && ev.start_year < yMin) return false;
            if (yMax !== null && !isNaN(yMax) && ev.start_year > yMax) return false;
            if (q) {
                const hay = `${ev.name} ${ev.description} ${ev.location_name || ""}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });
        renderFilteredHistoricalEvents(filtered);
    }

    function renderDossierHistoricalEvents(events) {
        allEntityHistoricalEvents = Array.isArray(events) ? events : [];
        clearEventMarker();
        applyHistoricalEventFilters(true);
    }

    function renderFilteredHistoricalEvents(events) {
        const listEl = document.getElementById("dossier-events-list");
        const detailEl = document.getElementById("dossier-event-detail");
        if (!listEl) return;
        if (detailEl) {
            detailEl.hidden = true;
            detailEl.innerHTML = "";
        }
        if (!Array.isArray(events) || events.length === 0) {
            listEl.innerHTML = `<span class="atlas-muted-note">No documented historical events match the current filter.</span>`;
            return;
        }
        listEl.innerHTML = events.map((ev, idx) => {
            const yrSpan = ev.end_year && ev.end_year !== ev.start_year
                ? `${formatYearLabel(ev.start_year)}–${formatYearLabel(ev.end_year)}`
                : formatYearLabel(ev.start_year);
            const assoc = ev.entity_association_type || "directly_documented";
            const isGeo = assoc !== "directly_documented";
            return `
                <div class="tc-event-item ${isGeo ? "tc-event-approx" : ""}" data-ev-idx="${idx}" style="cursor:pointer;">
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:0.35rem;">
                        <strong>${yrSpan} &mdash; ${ev.name}</strong>
                        <span class="lineage-rel-badge">${ev.category}</span>
                    </div>
                    <div style="font-size:0.7rem; color:#6b5f4f; margin-top:0.12rem;">
                        ${ev.verification_status} &bull; ${assoc.replace("_", " ")} ${ev.date_precision ? `&bull; ${ev.date_precision}` : ""} ${ev.location_name ? `&bull; ${ev.location_name}` : ""}
                    </div>
                </div>
            `;
        }).join("");

        listEl.querySelectorAll("[data-ev-idx]").forEach(card => {
            card.addEventListener("click", () => {
                const ev = events[Number(card.getAttribute("data-ev-idx"))];
                if (!ev || !detailEl) return;
                detailEl.hidden = false;
                const chips = (ev.entities || []).map(ent =>
                    `<button type="button" class="lineage-nav-chip" data-ev-entity="${ent.primary_name}">${ent.primary_name} <span class="lineage-rel-mini">${ent.relationship_type || ent.association_type}</span></button>`
                ).join("");
                const snapText = ev.associated_snapshot
                    ? `PostGIS Snapshot: ${ev.associated_snapshot.entity_name} (${formatYearLabel(ev.associated_snapshot.start_year)})`
                    : "No containing PostGIS snapshot linked";
                const mapBtn = ev.coordinates
                    ? `<button type="button" class="atlas-tl-btn tc-jump-btn" id="ev-show-on-map-btn">Show on Map</button>`
                    : "";
                detailEl.innerHTML = `
                    <div class="tc-intel-head">
                        <strong>${ev.name}</strong>
                        <span class="tc-reliability-badge tc-rel-high">${ev.verification_status}</span>
                    </div>
                    <p class="tc-intel-summary" style="margin-bottom:0.35rem;">${ev.description}</p>
                    <div class="lineage-canon-meta" style="margin-bottom:0.25rem;">${ev.historical_period ? ev.historical_period + " • " : ""}${snapText}</div>
                    <div class="lineage-canon-meta" style="margin-bottom:0.35rem;">Source: ${ev.source?.secondary_ref || ev.source?.primary_title || "Wikidata"}</div>
                    <div class="lineage-chip-row" style="margin-bottom:0.35rem;">${chips}</div>
                    ${mapBtn}
                `;
                detailEl.querySelectorAll("[data-ev-entity]").forEach(btn => {
                    btn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        const target = btn.getAttribute("data-ev-entity");
                        if (target) navigateToAtlasEntity(target, null, { fitCamera: true });
                    });
                });
                document.getElementById("ev-show-on-map-btn")?.addEventListener("click", (e) => {
                    e.stopPropagation();
                    if (!dossierMap || !ev.coordinates) return;
                    clearEventMarker();
                    const [lon, lat] = ev.coordinates;
                    eventMarkerLayer = L.circleMarker([lat, lon], {
                        pane: "changeOverlayPane",
                        radius: 8,
                        color: "#7a231c",
                        weight: 2.5,
                        fillColor: "#d96b38",
                        fillOpacity: 0.85,
                    }).addTo(dossierMap);
                    eventMarkerLayer.bindPopup(`<strong>${ev.name}</strong> (${formatYearLabel(ev.start_year)})<br><span style="font-size:0.76rem;">${ev.location_name || ""}</span>`).openPopup();
                    dossierMap.setView([lat, lon], Math.max(dossierMap.getZoom(), 4), { animate: true });
                });
            });
        });
    }

    ["dossier-ev-search", "dossier-ev-category", "dossier-ev-year-min", "dossier-ev-year-max"].forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            el.addEventListener("input", applyHistoricalEventFilters);
            el.addEventListener("change", applyHistoricalEventFilters);
        }
    });
    document.getElementById("dossier-ev-clear-btn")?.addEventListener("click", () => {
        ["dossier-ev-search", "dossier-ev-category", "dossier-ev-year-min", "dossier-ev-year-max"].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.value = "";
        });
        applyHistoricalEventFilters();
    });

    function resetDossierPanels(entityName = "", statusMessage = "Loading dossier...", isError = false) {
        const setTxt = (id, val) => {
            const el = document.getElementById(id);
            if (el) el.textContent = val;
        };
        const setHtml = (id, html) => {
            const el = document.getElementById(id);
            if (el) el.innerHTML = html;
        };

        // Abort dependent sub-requests so stale responses cannot overwrite the new entity
        if (tcAbortCtrl) tcAbortCtrl.abort();
        comparisonState.request_id += 1;
        if (hiAbortCtrl) hiAbortCtrl.abort();
        activeIntelligenceRequestId += 1;

        // 1. Header & Entity Overview
        setTxt("dossier-entity-title", entityName || "Select a State");
        setTxt("dossier-entity-subtitle", statusMessage);
        setTxt("dossier-classification", "—");
        setTxt("dossier-meta-year", "Selected: —");
        setTxt("dossier-meta-iso", "Code: —");
        const geomPill = document.getElementById("dossier-meta-geom");
        if (geomPill) {
            geomPill.textContent = "Geometry: —";
            geomPill.classList.remove("is-unavailable");
        }
        const relPill = document.getElementById("dossier-meta-reliability");
        if (relPill) {
            relPill.textContent = "Reliability: —";
            relPill.classList.remove("is-high", "is-caution", "is-low");
        }
        setTxt("dossier-ov-name", entityName || "—");
        setTxt("dossier-ov-class", "—");
        setTxt("dossier-ov-parent", "—");
        setTxt("dossier-stat-span", "—");
        setTxt("dossier-ov-year", "—");
        setTxt("dossier-ov-geom", "—");
        setTxt("dossier-ov-snap", "—");
        setTxt("dossier-ov-rel-summary", "—");
        setTxt(
            "dossier-ov-desc",
            isError
                ? "Historical overview unavailable for this selection."
                : "Loading historical description..."
        );
        const flagEl = document.getElementById("dossier-flag");
        if (flagEl) {
            flagEl.hidden = true;
            flagEl.removeAttribute("src");
        }

        // 2. Maps & Territory
        setTxt("dossier-stat-snapshots", "—");
        setTxt("dossier-stat-area", "—");
        setTxt("dossier-stat-max-area", "—");
        setTxt("dossier-stat-centroid", "—");
        setHtml(
            "dossier-area-chart",
            `<span class="atlas-muted-note">${isError ? "Territorial area data unavailable." : "Loading snapshot series..."}</span>`
        );

        // 3. Territorial Change Analysis
        clearTerritorialChangeLayers();
        comparisonState.entity_id = null;
        comparisonState.entity_name = entityName || null;
        comparisonState.requested_start_year = null;
        comparisonState.actual_start_snapshot_year = null;
        comparisonState.requested_end_year = null;
        comparisonState.actual_end_snapshot_year = null;
        comparisonState.comparison_status = isError ? "error" : "idle";
        setTxt("tc-entity-name", entityName || "—");
        ["tc-start-year", "tc-end-year"].forEach(id => {
            const inp = document.getElementById(id);
            if (inp) {
                inp.value = "";
                inp.disabled = isError;
            }
        });
        ["tc-start-preset", "tc-end-preset"].forEach(id => {
            const sel = document.getElementById(id);
            if (sel) {
                sel.innerHTML = `<option value="">Custom / Snapshots...</option>`;
                sel.disabled = isError;
            }
        });
        const tcCompareBtn = document.getElementById("tc-compare-btn");
        if (tcCompareBtn) tcCompareBtn.disabled = isError;
        resetTerritorialChangeMetrics(
            isError ? statusMessage : "Loading entity snapshots..."
        );

        // 4. Changes, Lineage & Historical Events
        setHtml(
            "dossier-changes-list",
            `<span class="atlas-muted-note">${isError ? "Territorial change history unavailable." : "Loading territorial changes..."}</span>`
        );
        setHtml(
            "dossier-lineage-list",
            `<span class="atlas-muted-note">${isError ? "Historical lineage unavailable." : "Loading lineage..."}</span>`
        );
        allEntityHistoricalEvents = [];
        clearEventMarker();
        setHtml(
            "dossier-events-list",
            `<span class="atlas-muted-note">${isError ? "Historical events unavailable." : "Loading documented historical events..."}</span>`
        );
        const evDetailEl = document.getElementById("dossier-event-detail");
        if (evDetailEl) {
            evDetailEl.hidden = true;
            evDetailEl.innerHTML = "";
        }

        // 5. External Sources
        setHtml(
            "dossier-wiki-content",
            `<span class="atlas-muted-note">${isError ? "External references unavailable." : "Loading external references..."}</span>`
        );

        // 6. Historical Data Reliability
        setTxt("rel-entity-name", entityName || "—");
        const relBadge = document.getElementById("rel-overall-badge");
        if (relBadge) {
            relBadge.textContent = "—";
            relBadge.className = "tc-reliability-badge";
        }
        const relNotice = document.getElementById("rel-snapshot-notice");
        if (relNotice) {
            relNotice.textContent = isError ? statusMessage : "";
            relNotice.classList.remove("rel-notice-approx", "rel-notice-exact");
        }
        setTxt("rel-req-year", "—");
        setTxt("rel-snap-year", "—");
        setTxt("rel-diff-years", "—");
        setTxt("rel-availability", "—");
        setHtml("rel-dimensions-list", "");
        setTxt("rel-limitations-note", "");

        // 7. Historical Intelligence
        setHtml(
            "hi-findings-list",
            `<span class="atlas-muted-note">${isError ? "Historical intelligence unavailable." : "Loading traceable findings..."}</span>`
        );
        setTxt("hi-sample-warning", "");
        setHtml("hi-evidence-list", "");
    }

    const dossierHistoryClientCache = new Map();
    const DOSSIER_HISTORY_CACHE_MAX = 30;
    let lastWikipediaEntity = null;
    let intelligenceLoadedForEntity = null;
    const dossierIntelligenceCache = new Map();
    const DOSSIER_INTELLIGENCE_CACHE_MAX = 25;

    function getDossierHistoryCacheKey(entityName, year) {
        return `${String(entityName || "").trim().toLowerCase()}::${Number(year)}`;
    }

    function putDossierHistoryCache(key, payload) {
        if (dossierHistoryClientCache.size >= DOSSIER_HISTORY_CACHE_MAX) {
            const oldestKey = dossierHistoryClientCache.keys().next().value;
            if (oldestKey !== undefined) dossierHistoryClientCache.delete(oldestKey);
        }
        dossierHistoryClientCache.set(key, payload);
    }

    async function selectAtlasEntity(entityName, targetYear = selectedYear, fitCamera = false) {
        if (!entityName || entityName === "Unknown Territory") return;
        const requestedForYear = Number(targetYear);
        const prevEntity = activeDossierEntity;
        const isSameEntity = prevEntity && prevEntity.toLowerCase() === entityName.toLowerCase();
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
        const cacheKey = getDossierHistoryCacheKey(entityName, requestedForYear);
        const cachedData = dossierHistoryClientCache.get(cacheKey) || null;

        if (!isSameEntity) {
            intelligenceLoadedForEntity = null;
            resetDossierPanels(entityName, `Fetching dossier for ${formatYearLabel(requestedForYear)}...`, false);
        } else if (!cachedData) {
            if (subEl) subEl.textContent = `Fetching dossier for ${formatYearLabel(requestedForYear)}...`;
        }

        try {
            const shouldFetchWiki = !lastWikipediaEntity || lastWikipediaEntity.toLowerCase() !== entityName.toLowerCase();
            if (shouldFetchWiki) {
                lastWikipediaEntity = entityName;
                fetchDossierWikipediaSummary(entityName, signal, requestId);
            }

            let data = cachedData;
            if (!data) {
                const metricsRes = await fetch(
                    `/api/dossier/history/?entity=${encodeURIComponent(entityName)}&year=${encodeURIComponent(requestedForYear)}`,
                    { signal }
                );
                if (requestId !== activeDossierRequestId) return;

                if (!metricsRes.ok) {
                    let errDetail = `Unable to load dossier for "${entityName}" (HTTP ${metricsRes.status}).`;
                    try {
                        const errBody = await metricsRes.json();
                        if (errBody?.error) errDetail = `${errBody.error} (HTTP ${metricsRes.status})`;
                    } catch (_) { /* ignore non-JSON error body */ }
                    lastWikipediaEntity = null;
                    resetDossierPanels(entityName, errDetail, true);
                    return;
                }

                data = await metricsRes.json();
                if (requestId !== activeDossierRequestId) return;
                putDossierHistoryCache(cacheKey, data);
            }

            const hasGeometry = data.has_geometry !== false;
            const snapshots = data.snapshots || [];
            const minYear = data.min_year;
            const maxYear = data.max_year;
            const snapStatus = data.snapshot_status || (hasGeometry ? "exact" : "no_geometry");
            const selectedSnapYear = data.snapshot_year;
            const snapAge = data.snapshot_age;
            const entityPresentInYear = hasGeometry && selectedSnapYear !== null && snapStatus !== "not_yet_formed";
            const activeSnap = entityPresentInYear
                ? (snapshots.find(s => s.start_year === selectedSnapYear) || snapshots[0])
                : null;

            const areas = snapshots.map(s => s.area_sq_km).filter(a => typeof a === "number");
            const maxExtent = areas.length ? Math.max(...areas) : null;

            const classification = data.canonical_entity?.classification
                || "Unclassified (No Canonical Record)";
            const parentPolity = (data.lineage && data.lineage[0]?.from_name) ? data.lineage[0].from_name : "—";

            if (titleEl) titleEl.textContent = data.entity_name;
            if (subEl) {
                if (!hasGeometry) {
                    const noticeParts = [
                        data.pre_entity_start_warning,
                        data.post_dissolution_warning,
                        data.geometry_notice || `No historical boundary geometry is recorded in PostGIS for ${data.entity_name}.`,
                    ].filter(Boolean);
                    subEl.textContent = noticeParts.join(" • ");
                } else if (snapStatus === "entity_dissolved") {
                    const succs = (data.suggested_successors || []).map(s => {
                        const yr = s.year ?? s.transition_year;
                        return yr != null ? `${s.to_name} (${yr})` : s.to_name;
                    }).join(", ");
                    subEl.textContent = (data.post_dissolution_warning || `${data.entity_name} was no longer active in ${formatYearLabel(requestedForYear)}.`)
                        + (succs ? ` Successors: ${succs}.` : "");
                } else if (snapStatus === "pre_entity" || (snapStatus === "unavailable" && data.pre_entity_start_warning)) {
                    const rawNote = data.nearest_raw_preceding_year ? `Nearest raw source record: ${formatYearLabel(data.nearest_raw_preceding_year)} (invalid/pre-establishment)` : "";
                    const validNote = data.nearest_following_year ? `Nearest historically valid snapshot: ${formatYearLabel(data.nearest_following_year)}` : "";
                    const parts = [data.pre_entity_start_warning, rawNote, validNote].filter(Boolean);
                    subEl.textContent = parts.join(" • ") || `${data.entity_name} was not yet established in ${formatYearLabel(requestedForYear)}.`;
                } else if (!entityPresentInYear) {
                    subEl.textContent = `${data.entity_name} was not present in ${formatYearLabel(requestedForYear)} (recorded span: ${formatYearLabel(minYear)} – ${formatYearLabel(maxYear)})`;
                } else if (snapAge && snapAge > 0) {
                    subEl.textContent = `Selected: ${formatYearLabel(requestedForYear)} • Geometry from ${formatYearLabel(selectedSnapYear)} (${snapAge}y prior)`
                        + (data.pre_entity_start_warning ? ` • ${data.pre_entity_start_warning}` : "");
                } else {
                    subEl.textContent = `Exact ${formatYearLabel(requestedForYear)} Snapshot • ${snapshots.length} recorded snapshots`;
                }
            }

            const spanStartStr = minYear != null ? formatYearLabel(minYear) : "?";
            const spanEndStr = maxYear != null ? formatYearLabel(maxYear) : (minYear != null ? "Present" : "?");

            document.getElementById("dossier-classification").textContent = classification;
            document.getElementById("dossier-meta-year").textContent = `Selected: ${formatYearLabel(requestedForYear)}`;
            document.getElementById("dossier-meta-iso").textContent = `Code: ${data.iso3 || "—"}`;

            const geomPill = document.getElementById("dossier-meta-geom");
            const geomSummaryTxt = hasGeometry
                ? `Available (${snapshots.length} snap${snapshots.length === 1 ? "" : "s"})`
                : "No Geometry";
            if (geomPill) {
                geomPill.textContent = hasGeometry ? "Geometry: Available" : "No Geometry";
                geomPill.classList.toggle("is-unavailable", !hasGeometry);
            }
            const relCls = data.reliability_assessment?.overall_classification || "LIMITED DATA";
            const relPill = document.getElementById("dossier-meta-reliability");
            if (relPill) {
                relPill.textContent = relCls;
                relPill.classList.remove("is-high", "is-caution", "is-low");
                if (relCls === "HIGH CONFIDENCE") relPill.classList.add("is-high");
                else if (relCls === "INSUFFICIENT EVIDENCE") relPill.classList.add("is-low");
                else relPill.classList.add("is-caution");
            }

            document.getElementById("dossier-ov-name").textContent = data.entity_name;
            document.getElementById("dossier-ov-class").textContent = classification;
            document.getElementById("dossier-ov-parent").textContent = parentPolity;
            document.getElementById("dossier-stat-span").textContent = `${spanStartStr} – ${spanEndStr}`;
            document.getElementById("dossier-ov-year").textContent = entityPresentInYear && snapAge > 0
                ? `${formatYearLabel(requestedForYear)} (Snap: ${formatYearLabel(selectedSnapYear)})`
                : formatYearLabel(requestedForYear);
            const ovGeomEl = document.getElementById("dossier-ov-geom");
            if (ovGeomEl) ovGeomEl.textContent = geomSummaryTxt;
            const ovSnapEl = document.getElementById("dossier-ov-snap");
            if (ovSnapEl) {
                ovSnapEl.textContent = !hasGeometry
                    ? "Unavailable (no PostGIS boundary)"
                    : (entityPresentInYear
                        ? (snapAge > 0 ? `Preceding (${formatYearLabel(selectedSnapYear)}, -${snapAge}y)` : `Exact (${formatYearLabel(selectedSnapYear)})`)
                        : snapStatus.replace(/_/g, " "));
            }
            const ovRelEl = document.getElementById("dossier-ov-rel-summary");
            if (ovRelEl) ovRelEl.textContent = relCls;

            document.getElementById("dossier-stat-snapshots").textContent = `${snapshots.length}`;
            document.getElementById("dossier-stat-area").textContent = !hasGeometry
                ? "No geometry"
                : (!entityPresentInYear
                    ? "Not present"
                    : (activeSnap?.area_sq_km != null ? `${activeSnap.area_sq_km.toLocaleString()} km²` : "Unavailable"));
            document.getElementById("dossier-stat-max-area").textContent = !hasGeometry
                ? "No geometry"
                : (maxExtent != null ? `${maxExtent.toLocaleString()} km²` : "Unavailable");
            document.getElementById("dossier-stat-centroid").textContent = !hasGeometry
                ? "No geometry"
                : (!entityPresentInYear
                    ? "Not present"
                    : (activeSnap?.centroid ? `${activeSnap.centroid[0]}°, ${activeSnap.centroid[1]}°` : "Unavailable"));

            if (!hasGeometry) {
                const chartEl = document.getElementById("dossier-area-chart");
                if (chartEl) {
                    chartEl.innerHTML = `<span class="atlas-muted-note">Map boundaries and territorial area are unavailable: no HistoricalBoundary geometry records exist in PostGIS for ${data.entity_name}.</span>`;
                }
            } else {
                renderDossierAreaChart(snapshots, selectedSnapYear);
            }
            renderDossierLineage(data.lineage, data.lineage_graph, data.canonical_entity, snapshots);
            renderDossierChanges(snapshots, data.lineage);
            renderDossierHistoricalEvents(data.historical_events || []);
            renderDossierReliability(data.reliability_assessment);
            const hiSection = document.getElementById("dossier-intelligence-section");
            if (hiSection && hiSection.open) {
                loadEntityIntelligence(data.entity_name);
            } else {
                const findingsEl = document.getElementById("hi-findings-list");
                if (findingsEl) {
                    findingsEl.innerHTML = `<span class="atlas-muted-note">Open Historical Intelligence to compute traceable findings for ${escapeDossierHtml(data.entity_name)}.</span>`;
                }
            }
            syncTerritorialChangeEntity(data.entity_name, snapshots, data.iso3, hasGeometry);

            if (fitCamera && hasGeometry && dossierMap && data.geojson?.features?.length) {
                const bounds = L.geoJSON(data.geojson).getBounds();
                if (bounds.isValid()) {
                    dossierMap.fitBounds(bounds, { padding: [50, 50], maxZoom: 6 });
                }
            }
        } catch (err) {
            if (err.name === "AbortError" || requestId !== activeDossierRequestId) return;
            console.warn("State Dossier fetch error:", err);
            lastWikipediaEntity = null;
            resetDossierPanels(entityName, "Database or network error while loading dossier.", true);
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

    let qualityOverviewLoaded = false;
    const dqDrillState = { metric: null, page: 1, total: 0, pageSize: 10, query: "" };

    function renderDossierReliability(rel) {
        if (!rel) return;
        const nameEl = document.getElementById("rel-entity-name");
        const badgeEl = document.getElementById("rel-overall-badge");
        const noticeEl = document.getElementById("rel-snapshot-notice");
        const reqEl = document.getElementById("rel-req-year");
        const snapEl = document.getElementById("rel-snap-year");
        const diffEl = document.getElementById("rel-diff-years");
        const availEl = document.getElementById("rel-availability");
        const dimsEl = document.getElementById("rel-dimensions-list");
        const limEl = document.getElementById("rel-limitations-note");

        if (nameEl) nameEl.textContent = rel.entity_name || "—";
        const cls = rel.overall_classification || "LIMITED DATA";
        const clsMap = {
            "HIGH CONFIDENCE": "high",
            "MODERATE CONFIDENCE": "moderate",
            "LIMITED DATA": "caution",
            "INSUFFICIENT EVIDENCE": "invalid",
        };
        if (badgeEl) {
            badgeEl.textContent = cls;
            badgeEl.className = `tc-reliability-badge tc-rel-${clsMap[cls] || "moderate"}`;
        }
        if (noticeEl) {
            noticeEl.textContent = rel.snapshot_notice || "";
            noticeEl.classList.remove("rel-notice-approx", "rel-notice-exact");
            if (rel.snapshot_direction === "exact") noticeEl.classList.add("rel-notice-exact");
            else noticeEl.classList.add("rel-notice-approx");
        }
        if (reqEl) reqEl.textContent = rel.requested_year != null ? formatYearLabel(rel.requested_year) : "—";
        if (snapEl) snapEl.textContent = rel.actual_snapshot_year != null ? formatYearLabel(rel.actual_snapshot_year) : "Unavailable";
        if (diffEl) diffEl.textContent = rel.snapshot_difference_years != null ? `${rel.snapshot_difference_years}y (${rel.snapshot_direction})` : "—";
        if (availEl) availEl.textContent = rel.snapshot_available ? (rel.selection_method || "available") : "unavailable";

        if (dimsEl && rel.dimensions) {
            const d = rel.dimensions;
            const tcEarliest = d.temporal_coverage?.earliest_snapshot != null ? formatYearLabel(d.temporal_coverage.earliest_snapshot) : "—";
            const tcLatest = d.temporal_coverage?.latest_snapshot != null ? formatYearLabel(d.temporal_coverage.latest_snapshot) : "—";
            const dimRows = [
                [
                    "Temporal Coverage",
                    d.temporal_coverage?.status,
                    d.temporal_coverage?.snapshot_count > 0
                        ? `${d.temporal_coverage.snapshot_count} snapshots (${tcEarliest} – ${tcLatest})`
                        : "0 snapshots (no boundary geometry recorded)",
                ],
                [
                    "Spatial Integrity",
                    d.spatial_integrity?.status,
                    d.spatial_integrity?.status === "unavailable"
                        ? "No boundary geometry in PostGIS to validate"
                        : (d.spatial_integrity?.repair_required ? `ST_MakeValid needed on ${d.spatial_integrity.invalid_snapshot_years.join(", ")}` : "All snapshot geometries pass ST_IsValid"),
                ],
                ["Source Provenance", d.source_provenance?.status, (d.source_provenance?.sources || []).map(s => `${s.title} (${s.verification_status})`).join("; ") || "No traceable source"],
                ["Entity Identity", d.entity_identity?.status, `Canonical: ${d.entity_identity?.canonical_id || "Unmapped"} • Codes: ${(d.entity_identity?.iso3_variants || []).join(", ") || "None"}`],
                ["Lineage Evidence", d.lineage_evidence?.status, `${d.lineage_evidence?.predecessor_count || 0} predecessors, ${d.lineage_evidence?.successor_count || 0} successors (${d.lineage_evidence?.verified_edge_count || 0} verified)`],
            ];
            dimsEl.innerHTML = dimRows.map(([title, status, detail]) => `
                <details class="rel-dim-details">
                    <summary><span>${title}</span><span class="atlas-mono">${status || "—"}</span></summary>
                    <div class="lineage-canon-meta" style="margin-top:0.2rem;">${detail}</div>
                </details>
            `).join("");
        }
        if (limEl) {
            const baseNotes = `${rel.classification_rules || ""} ${rel.limitations_note || ""}`.trim();
            const methodClarification = "Methodological note: Geometry validity (ST_IsValid) is a technical check, not historical border validation. Source registration and provenance do not establish independent corroboration; historical accuracy requires independent, date-appropriate evidence.";
            limEl.textContent = baseNotes ? `${baseNotes} ${methodClarification}` : methodClarification;
        }
    }

    async function loadQualityDrilldown(metric, page = 1, query = "") {
        const box = document.getElementById("dq-drilldown-box");
        const titleEl = document.getElementById("dq-drilldown-title");
        const listEl = document.getElementById("dq-drilldown-list");
        const pageInfo = document.getElementById("dq-drilldown-page-info");
        if (!box || !listEl) return;

        dqDrillState.metric = metric;
        dqDrillState.page = page;
        dqDrillState.query = query;
        box.hidden = false;
        if (titleEl) titleEl.textContent = metric.replace(/_/g, " ").toUpperCase();
        listEl.innerHTML = `<span class="atlas-muted-note">Loading records...</span>`;

        try {
            const url = `/api/quality/records/?metric=${encodeURIComponent(metric)}&page=${page}&page_size=${dqDrillState.pageSize}&q=${encodeURIComponent(query)}`;
            const res = await fetch(url);
            const d = await res.json();
            if (!res.ok) {
                listEl.innerHTML = `<span class="atlas-muted-note">${escapeDossierHtml(d.error || "Failed to load records.")} <button type="button" class="atlas-tl-btn tc-jump-btn" id="dq-drilldown-retry">Retry</button></span>`;
                document.getElementById("dq-drilldown-retry")?.addEventListener("click", () => loadQualityDrilldown(dqDrillState.metric, dqDrillState.page, dqDrillState.query));
                return;
            }
            dqDrillState.total = d.total || 0;
            const totalPages = Math.max(1, Math.ceil(dqDrillState.total / dqDrillState.pageSize));
            if (pageInfo) pageInfo.textContent = `Page ${d.page} / ${totalPages} (${dqDrillState.total})`;

            const rows = d.results || [];
            if (rows.length === 0) {
                listEl.innerHTML = `<span class="atlas-muted-note">No matching records.</span>`;
                return;
            }

            listEl.innerHTML = rows.map(r => {
                if (metric === "invalid_geometries") {
                    return `<div class="tc-event-item tc-event-approx"><strong>${r.entity_name}</strong> (${formatYearLabel(r.start_year)})<div class="lineage-canon-meta">${r.reason}</div></div>`;
                }
                if (metric === "multi_code_entities") {
                    return `<div class="tc-event-item"><strong>${r.entity_name}</strong> (${r.snapshot_count} snaps)<div class="lineage-canon-meta">Codes: ${(r.iso3_variants || []).join(", ")}</div></div>`;
                }
                if (metric === "canonical_registry") {
                    return `<div class="tc-event-item"><strong>${r.primary_name}</strong> (${r.canonical_id})<div class="lineage-canon-meta">${r.classification} • ${r.verification_status} • ${r.alias_count} aliases</div></div>`;
                }
                if (metric === "boundary_snapshots") {
                    return `<div class="tc-event-item"><strong>${r.entity_name}</strong> — ${r.snapshot_count} snapshots<div class="lineage-canon-meta">${formatYearLabel(r.min_year)} to ${formatYearLabel(r.max_year)}</div></div>`;
                }
                if (metric === "lineage_verified") {
                    return `<div class="tc-event-item"><strong>${r.transition_year}</strong>: ${r.source_name || r.source_entity_id} [${r.relationship_type}] ${r.target_name || r.target_entity_id}<div class="lineage-canon-meta">${r.verification_status} • ${r.source_reference || "No ref"}</div></div>`;
                }
                return `<div class="tc-event-item"><strong>${r.source_dataset}</strong> (${r.record_count.toLocaleString()} rows)<div class="lineage-canon-meta">${r.provenance?.title || "Unregistered"} • ${r.provenance?.verification_status || "unverified"}</div></div>`;
            }).join("");
        } catch (err) {
            listEl.innerHTML = `<span class="atlas-muted-note">Error loading drill-down records. <button type="button" class="atlas-tl-btn tc-jump-btn" id="dq-drilldown-retry">Retry</button></span>`;
            document.getElementById("dq-drilldown-retry")?.addEventListener("click", () => loadQualityDrilldown(dqDrillState.metric, dqDrillState.page, dqDrillState.query));
        }
    }

    document.querySelectorAll("[data-dq-metric]").forEach(btn => {
        btn.addEventListener("click", () => {
            const m = btn.getAttribute("data-dq-metric");
            const inp = document.getElementById("dq-drilldown-filter");
            if (inp) inp.value = "";
            if (m) loadQualityDrilldown(m, 1, "");
        });
    });
    document.getElementById("dq-drilldown-close")?.addEventListener("click", () => {
        const box = document.getElementById("dq-drilldown-box");
        if (box) box.hidden = true;
    });
    document.getElementById("dq-drilldown-search-btn")?.addEventListener("click", () => {
        const q = document.getElementById("dq-drilldown-filter")?.value || "";
        if (dqDrillState.metric) loadQualityDrilldown(dqDrillState.metric, 1, q);
    });
    document.getElementById("dq-drilldown-prev")?.addEventListener("click", () => {
        if (dqDrillState.metric && dqDrillState.page > 1) {
            loadQualityDrilldown(dqDrillState.metric, dqDrillState.page - 1, dqDrillState.query);
        }
    });
    document.getElementById("dq-drilldown-next")?.addEventListener("click", () => {
        const totalPages = Math.max(1, Math.ceil(dqDrillState.total / dqDrillState.pageSize));
        if (dqDrillState.metric && dqDrillState.page < totalPages) {
            loadQualityDrilldown(dqDrillState.metric, dqDrillState.page + 1, dqDrillState.query);
        }
    });

    let qualityOverviewLoading = false;
    async function loadHistoricalDataQuality(force = false) {
        if (qualityOverviewLoaded && !force) return;
        if (qualityOverviewLoading) return;
        qualityOverviewLoading = true;
        const warnEl = document.getElementById("dq-warnings-list");
        if (warnEl) warnEl.innerHTML = `<li class="tc-warning-item">Loading dataset quality diagnostics...</li>`;
        try {
            const res = await fetch("/api/quality/overview/");
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}`);
            }
            const dq = await res.json();
            qualityOverviewLoaded = true;
            const setTxt = (id, val) => {
                const el = document.getElementById(id);
                if (el) el.textContent = val;
            };
            setTxt("dq-total-entities", (dq.total_historical_entities ?? 0).toLocaleString());
            setTxt("dq-canonical-cov", `${dq.canonical_entity_count ?? 0} (${dq.canonical_coverage_pct ?? 0}%)`);
            setTxt("dq-total-snapshots", (dq.total_boundary_records ?? 0).toLocaleString());
            setTxt("dq-provenance-cov", `${dq.source_provenance_coverage_pct ?? 0}%`);
            setTxt("dq-snapshot-years", `${dq.distinct_snapshot_years ?? 0} eras`);
            const lv = dq.lineage_verification_summary || {};
            setTxt("dq-lineage-verified", `${lv.verified ?? 0} ver / ${lv.partially_verified ?? 0} part / ${lv.unverified ?? 0} unv / ${lv.conflicting ?? 0} conf`);
            setTxt("dq-invalid-geoms", `${dq.invalid_geometry_count ?? 0}`);
            setTxt("dq-multi-codes", `${dq.multi_code_entities_count ?? 0}`);
            setTxt("dq-insufficient-snaps", `${dq.insufficient_snapshot_entities_count ?? 0} entities`);
            const esd = dq.event_source_distribution || {};
            setTxt("dq-event-sources", Object.entries(esd).map(([k, v]) => `${k}: ${v}`).join(", ") || "—");
            const evd = dq.event_verification_distribution || {};
            setTxt("dq-event-evidence", Object.entries(evd).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(", ") || "—");
            const eac = dq.entity_event_association_coverage || {};
            const byType = eac.by_association_type || {};
            setTxt("dq-event-assocs", `${eac.total_links ?? 0} links (${byType.directly_documented ?? 0} direct, ${byType.geographically_correlated ?? 0} geo)`);
            const hpc = (dq.historical_period_coverage || {}).events || {};
            setTxt("dq-period-coverage", Object.entries(hpc).map(([k, v]) => `${k}: ${v}`).join(" | ") || "—");
            if (warnEl) {
                const warns = dq.data_quality_warnings || [];
                warnEl.innerHTML = warns.length
                    ? warns.map(w => `<li class="tc-warning-item">${w}</li>`).join("")
                    : `<li class="tc-warning-item">No dataset quality warnings.</li>`;
            }
        } catch (err) {
            console.warn("Data quality overview load failed:", err);
            if (warnEl) {
                warnEl.innerHTML = `<li class="tc-warning-item">Failed to load data quality overview. <button type="button" class="atlas-tl-btn tc-jump-btn" id="dq-retry-btn">Retry</button></li>`;
                document.getElementById("dq-retry-btn")?.addEventListener("click", () => loadHistoricalDataQuality(true));
            }
        } finally {
            qualityOverviewLoading = false;
        }
    }

    let continuityAuditLoaded = false;
    let continuityAuditLoading = false;
    async function loadContinuityAudit(force = false) {
        if (continuityAuditLoaded && !force) return;
        if (continuityAuditLoading && !force) return;
        continuityAuditLoading = true;
        const listEl = document.getElementById("ca-findings-list");
        const sevEl = document.getElementById("ca-filter-severity");
        const clsEl = document.getElementById("ca-filter-classification");
        if (listEl) listEl.innerHTML = `<span class="atlas-muted-note">Loading historical continuity audit...</span>`;
        const params = new URLSearchParams();
        if (sevEl && sevEl.value) params.set("severity", sevEl.value);
        if (clsEl && clsEl.value) params.set("classification", clsEl.value);
        try {
            const url = "/api/quality/continuity-audit/" + (params.toString() ? `?${params.toString()}` : "");
            const res = await fetch(url);
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}`);
            }
            const data = await res.json();
            continuityAuditLoaded = true;
            const setTxt = (id, val) => {
                const el = document.getElementById(id);
                if (el) el.textContent = val;
            };
            const sum = data.summary || {};
            const sev = sum.severity || {};
            const counts = sum.counts || {};
            const srcCov = sum.source_verification_coverage || {};
            setTxt("ca-total-entities", String(data.total_entities_audited ?? 0));
            setTxt("ca-date-ranges", `${data.entities_with_populated_date_ranges ?? 0} / ${data.entities_with_evidence_supported_date_ranges ?? 0}`);
            setTxt("ca-total-findings", `${counts.findings ?? sum.total_findings ?? 0} (${sev.confirmed ?? 0} / ${sev.suspected ?? 0})`);
            setTxt("ca-affected-records", String(counts.affected_records ?? 0));
            setTxt("ca-affected-entities", String(counts.affected_entities ?? 0));
            setTxt("ca-boundary-mapping", `${sum.mapped_boundary_records ?? 0} / ${sum.unmapped_polity_labels_count ?? 0}`);
            setTxt("ca-pre-post-snaps", `${sum.pre_establishment_snapshots ?? 0} / ${sum.post_dissolution_snapshots ?? 0}`);
            setTxt("ca-unresolved-attr", String(sum.unresolved_boundary_attribution_count ?? 0));
            setTxt("ca-lineage-issues", `${sum.unverified_lineage_relationships ?? 0} / ${sum.missing_historical_transitions ?? 0}`);
            setTxt("ca-source-coverage", `${srcCov.verified_sources ?? 0}/${srcCov.total_sources ?? 0} (${srcCov.coverage_pct ?? 0}%)`);

            if (listEl) {
                const items = (data.findings || []).slice(0, 40);
                listEl.innerHTML = items.length
                    ? items.map(f => {
                        const badgeClass = f.severity === "confirmed" ? "badge-disputed" : "badge-provisional";
                        return `<div class="tc-event-item">
                            <div style="display:flex;justify-content:space-between;gap:0.4rem;align-items:center;">
                                <strong>${escapeHtml(f.entity_name)}</strong>
                                <span class="status-badge ${badgeClass}">${escapeHtml(f.classification)} · ${escapeHtml(f.severity)}</span>
                            </div>
                            <div class="lineage-canon-meta" style="margin-top:0.15rem;">${escapeHtml(f.summary)}</div>
                            <div class="lineage-canon-meta" style="opacity:0.8;">${escapeHtml(f.evidence)}</div>
                        </div>`;
                    }).join("")
                    : `<span class="atlas-muted-note">No continuity findings match the current filter.</span>`;
            }
        } catch (err) {
            console.warn("Continuity audit load failed:", err);
            if (listEl) {
                listEl.innerHTML = `<span class="atlas-muted-note">Failed to load continuity audit. <button type="button" class="atlas-tl-btn tc-jump-btn" id="ca-retry-btn">Retry</button></span>`;
                document.getElementById("ca-retry-btn")?.addEventListener("click", () => loadContinuityAudit(true));
            }
        } finally {
            continuityAuditLoading = false;
        }
    }

    let dossierGroupTabsBound = false;
    function activateDossierGroup(groupName) {
        const tabs = Array.from(document.querySelectorAll("[data-dossier-group]"));
        const panels = Array.from(document.querySelectorAll(".dossier-group-panel"));
        tabs.forEach(tab => {
            const isAct = tab.getAttribute("data-dossier-group") === groupName;
            tab.classList.toggle("active", isAct);
            tab.setAttribute("aria-selected", String(isAct));
            tab.setAttribute("tabindex", isAct ? "0" : "-1");
        });
        panels.forEach(panel => {
            panel.hidden = (panel.id !== `dossier-group-${groupName}`);
        });
        if (groupName === "intelligence") {
            const hiSection = document.getElementById("dossier-intelligence-section");
            if (hiSection && !hiSection.open) {
                hiSection.open = true;
            }
            if (activeDossierEntity) {
                loadEntityIntelligence(activeDossierEntity);
            }
        }
    }

    function initDossierGroupTabs() {
        if (dossierGroupTabsBound) return;
        const tablist = document.getElementById("dossier-group-tabs");
        if (!tablist) return;
        dossierGroupTabsBound = true;
        const tabs = Array.from(tablist.querySelectorAll("[data-dossier-group]"));
        tabs.forEach((tab, idx) => {
            tab.addEventListener("click", () => {
                const grp = tab.getAttribute("data-dossier-group");
                if (grp) activateDossierGroup(grp);
            });
            tab.addEventListener("keydown", (e) => {
                let nextIdx = null;
                if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
                else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
                else if (e.key === "Home") nextIdx = 0;
                else if (e.key === "End") nextIdx = tabs.length - 1;
                if (nextIdx !== null) {
                    e.preventDefault();
                    const nextTab = tabs[nextIdx];
                    const grp = nextTab.getAttribute("data-dossier-group");
                    if (grp) activateDossierGroup(grp);
                    nextTab.focus();
                }
            });
        });
    }
    initDossierGroupTabs();

    let dossierLazyListenersBound = false;
    function bindDossierLazyPanelListeners() {
        if (dossierLazyListenersBound) return;
        dossierLazyListenersBound = true;
        document.getElementById("dossier-quality-section")?.addEventListener("toggle", (e) => {
            if (e.target.open) loadHistoricalDataQuality();
        });
        document.getElementById("dossier-continuity-section")?.addEventListener("toggle", (e) => {
            if (e.target.open) loadContinuityAudit();
        });
        document.getElementById("dossier-intelligence-section")?.addEventListener("toggle", (e) => {
            if (e.target.open && activeDossierEntity) {
                loadEntityIntelligence(activeDossierEntity);
            }
        });
    }
    bindDossierLazyPanelListeners();

    const caSevSelect = document.getElementById("ca-filter-severity");
    const caClsSelect = document.getElementById("ca-filter-classification");
    const caRefreshBtn = document.getElementById("ca-refresh-btn");
    if (caSevSelect) caSevSelect.addEventListener("change", () => loadContinuityAudit(true));
    if (caClsSelect) caClsSelect.addEventListener("change", () => loadContinuityAudit(true));
    if (caRefreshBtn) caRefreshBtn.addEventListener("click", () => loadContinuityAudit(true));

    async function openStateDossierWorkspace() {
        initDossierLeafletMap();
        await ensureAvailableYearsLoaded();
        const targetEntity = state.activeCountryName || activeDossierEntity || "India";
        activeDossierEntity = targetEntity;
        setSelectedYear(selectedYear, true);
    }

    // =========================================================
    // STATE DOSSIER P0-2: ENTITY SEARCH & QUICK SELECTION
    // =========================================================
    let dossierSearchInitialized = false;
    let dossierSearchDebounceTimer = null;
    let dossierSearchAbortCtrl = null;
    let dossierSearchRequestId = 0;
    let dossierSearchResults = [];
    let dossierSearchActiveIndex = -1;

    function escapeDossierHtml(str) {
        return String(str ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    let activeNavigationRequestId = 0;
    let navigationAbortCtrl = null;

    function chooseTargetYearForEntity(item, currentYear) {
        const cur = Number(currentYear);
        const startY = typeof item?.start_year === "number" ? item.start_year : null;
        const endY = typeof item?.end_year === "number" ? item.end_year : null;
        const earlySnap = typeof item?.earliest_snapshot_year === "number" ? item.earliest_snapshot_year : null;
        const lateSnap = typeof item?.latest_snapshot_year === "number" ? item.latest_snapshot_year : null;
        const hasGeom = item?.has_geometry !== false;

        // Build sorted historically valid snapshots strictly inside [start_year, end_year]
        const rawSnaps = Array.isArray(item?.snapshot_years)
            ? item.snapshot_years.filter(y => typeof y === "number")
            : [earlySnap, lateSnap].filter(y => typeof y === "number");
        const validSnaps = [...new Set(rawSnaps)]
            .filter(y => (startY === null || y >= startY) && (endY === null || y <= endY))
            .sort((a, b) => a - b);

        // 1. Geometry-less canonical entities: respect canonical existence interval [start_year, end_year]
        if (!hasGeom) {
            const withinStart = startY === null || cur >= startY;
            const withinEnd = endY === null || cur <= endY;
            if (!Number.isNaN(cur) && withinStart && withinEnd) {
                return cur;
            }
            if (!Number.isNaN(cur) && endY !== null && cur > endY) {
                return startY !== null ? startY : endY;
            }
            if (startY !== null) return startY;
            if (endY !== null) return endY;
            return cur;
        }

        // 2. Geometry-backed entities: check valid existence interval
        const effStart = startY !== null ? startY : (validSnaps.length ? validSnaps[0] : earlySnap);
        const effEnd = endY !== null ? endY : (startY !== null ? null : (validSnaps.length ? validSnaps[validSnaps.length - 1] : lateSnap));

        const withinLifespan =
            !Number.isNaN(cur) &&
            (effStart === null || cur >= effStart) &&
            (effEnd === null || cur <= effEnd);

        // Preserve current year when it is already inside the target entity's valid existence interval.
        // The backend snapshot policy guarantees exact or preceding snapshot (never a future snapshot)
        // and returns an honest no-snapshot state if currentYear precedes the earliest valid snapshot.
        if (withinLifespan) {
            return cur;
        }

        // Current year is BEFORE target entity's existence -> jump forward to earliest valid snapshot (or start_year)
        if (!Number.isNaN(cur) && effStart !== null && cur < effStart) {
            if (validSnaps.length > 0) return validSnaps[0];
            return effStart;
        }

        // Current year is AFTER target entity's dissolution -> jump backward to latest valid snapshot (or end_year)
        if (!Number.isNaN(cur) && effEnd !== null && cur > effEnd) {
            if (validSnaps.length > 0) return validSnaps[validSnaps.length - 1];
            return effEnd;
        }

        if (validSnaps.length > 0) return validSnaps[validSnaps.length - 1];
        if (startY !== null) return startY;
        if (endY !== null) return endY;
        return cur;
    }

    function chooseTargetYearForSearchResult(item, currentYear) {
        return chooseTargetYearForEntity(item, currentYear);
    }

    async function navigateToAtlasEntity(entityName, targetMeta = null, options = {}) {
        if (!entityName || entityName === "Unknown Territory") return;
        const navReqId = ++activeNavigationRequestId;
        if (navigationAbortCtrl) navigationAbortCtrl.abort();
        navigationAbortCtrl = new AbortController();

        stopAtlasPlayback();

        let meta = targetMeta;
        if (!meta) {
            try {
                const res = await fetch(
                    `/api/lineage/entities/?q=${encodeURIComponent(entityName)}&limit=10&include_boundaries=1`,
                    { signal: navigationAbortCtrl.signal }
                );
                if (navReqId !== activeNavigationRequestId) return;
                if (res.ok) {
                    const payload = await res.json();
                    if (navReqId !== activeNavigationRequestId) return;
                    const items = payload.results || [];
                    const needle = entityName.toLowerCase();
                    meta = items.find(
                        it =>
                            (it.primary_name && it.primary_name.toLowerCase() === needle) ||
                            (it.canonical_id && it.canonical_id.toLowerCase() === needle)
                    ) || items[0] || null;
                }
            } catch (err) {
                if (err.name === "AbortError" || navReqId !== activeNavigationRequestId) return;
            }
        }

        if (navReqId !== activeNavigationRequestId) return;

        const resolvedName = meta?.primary_name || entityName;
        const targetYear = meta ? chooseTargetYearForEntity(meta, selectedYear) : selectedYear;
        const shouldFit = options.fitCamera !== undefined
            ? Boolean(options.fitCamera && (meta ? meta.has_geometry !== false : true))
            : Boolean(meta ? meta.has_geometry !== false : true);

        activeDossierEntity = resolvedName;

        if (typeof targetYear === "number" && !Number.isNaN(targetYear) && targetYear !== selectedYear) {
            selectedYear = targetYear;
            syncYearUI(selectedYear);
            loadTemporalBorders(selectedYear, true);
        }

        selectAtlasEntity(resolvedName, targetYear, shouldFit);
    }

    function formatSearchLifespan(item) {
        const startY = typeof item?.start_year === "number" ? item.start_year : item?.earliest_snapshot_year;
        const endY = typeof item?.end_year === "number"
            ? item.end_year
            : (item?.is_canonical && item?.start_year != null ? null : item?.latest_snapshot_year);
        if (startY == null && endY == null) return "";
        const sLbl = startY != null ? formatYearLabel(startY) : "?";
        const eLbl = endY != null ? formatYearLabel(endY) : "Present";
        return `${sLbl} – ${eLbl}`;
    }

    function initDossierEntitySearch() {
        if (dossierSearchInitialized) return;
        const wrapEl = document.getElementById("dossier-search-wrap");
        const inputEl = document.getElementById("dossier-entity-search");
        const clearBtn = document.getElementById("dossier-search-clear");
        const spinnerEl = document.getElementById("dossier-search-spinner");
        const listEl = document.getElementById("dossier-search-results");
        if (!wrapEl || !inputEl || !listEl) return;
        dossierSearchInitialized = true;

        const setLoading = (isLoading) => {
            if (spinnerEl) spinnerEl.hidden = !isLoading;
        };

        const updateClearVisibility = () => {
            if (clearBtn) clearBtn.hidden = inputEl.value.length === 0;
        };

        const closeResults = () => {
            listEl.hidden = true;
            inputEl.setAttribute("aria-expanded", "false");
            inputEl.removeAttribute("aria-activedescendant");
            dossierSearchActiveIndex = -1;
        };

        const openResults = () => {
            listEl.hidden = false;
            inputEl.setAttribute("aria-expanded", "true");
        };

        const setActiveIndex = (nextIdx) => {
            const buttons = listEl.querySelectorAll(".dossier-search-item");
            if (!buttons.length) {
                dossierSearchActiveIndex = -1;
                inputEl.removeAttribute("aria-activedescendant");
                return;
            }
            const bounded = ((nextIdx % buttons.length) + buttons.length) % buttons.length;
            dossierSearchActiveIndex = bounded;
            buttons.forEach((btn, idx) => {
                const isAct = idx === bounded;
                btn.classList.toggle("is-active", isAct);
                btn.setAttribute("aria-selected", String(isAct));
                if (isAct) {
                    inputEl.setAttribute("aria-activedescendant", btn.id);
                    if (typeof btn.scrollIntoView === "function") {
                        btn.scrollIntoView({ block: "nearest" });
                    }
                }
            });
        };

        const selectSearchResult = (item) => {
            if (!item || !item.primary_name) return;
            const targetName = item.primary_name;

            if (dossierSearchDebounceTimer) clearTimeout(dossierSearchDebounceTimer);
            if (dossierSearchAbortCtrl) dossierSearchAbortCtrl.abort();
            dossierSearchRequestId += 1;
            setLoading(false);

            inputEl.value = targetName;
            updateClearVisibility();
            closeResults();

            navigateToAtlasEntity(targetName, item, { fitCamera: Boolean(item.has_geometry) });
        };

        const renderSearchResults = (items, query) => {
            dossierSearchResults = Array.isArray(items) ? items : [];
            dossierSearchActiveIndex = -1;
            inputEl.removeAttribute("aria-activedescendant");

            if (dossierSearchResults.length === 0) {
                listEl.innerHTML = `<div class="dossier-search-status" role="status">No matching states or historical polities found for &ldquo;${escapeDossierHtml(query)}&rdquo;.</div>`;
                openResults();
                return;
            }

            listEl.innerHTML = dossierSearchResults.map((item, idx) => {
                const spanStr = formatSearchLifespan(item);
                const clsLabel = item.classification || (item.is_canonical ? "Historical Polity" : "Boundary Record");
                const geomBadge = item.has_geometry === false
                    ? `<span class="dossier-search-badge dossier-search-badge-nogeom">No historical geometry</span>`
                    : `<span class="dossier-search-badge">${item.snapshot_count || 0} snap${item.snapshot_count === 1 ? "" : "s"}</span>`;
                const aliasNote = item.matched_alias
                    ? `<span>Matched: ${escapeDossierHtml(item.matched_alias)}</span>`
                    : "";
                return `
                    <button
                        type="button"
                        id="dossier-search-opt-${idx}"
                        class="dossier-search-item"
                        role="option"
                        aria-selected="false"
                        data-search-idx="${idx}"
                    >
                        <div class="dossier-search-item-top">
                            <span class="dossier-search-item-name">${escapeDossierHtml(item.primary_name)}</span>
                            ${spanStr ? `<span class="dossier-search-item-span atlas-mono">${escapeDossierHtml(spanStr)}</span>` : ""}
                        </div>
                        <div class="dossier-search-item-meta">
                            <span>${escapeDossierHtml(clsLabel)}</span>
                            ${geomBadge}
                            ${aliasNote}
                        </div>
                    </button>
                `;
            }).join("");

            listEl.querySelectorAll(".dossier-search-item").forEach(btn => {
                btn.addEventListener("mousedown", (e) => {
                    e.preventDefault();
                });
                btn.addEventListener("click", () => {
                    const idx = Number(btn.getAttribute("data-search-idx"));
                    if (!Number.isNaN(idx) && dossierSearchResults[idx]) {
                        selectSearchResult(dossierSearchResults[idx]);
                    }
                });
            });

            openResults();
        };

        const runSearch = async (rawQuery) => {
            const q = rawQuery.trim();
            if (!q) {
                if (dossierSearchAbortCtrl) dossierSearchAbortCtrl.abort();
                dossierSearchRequestId += 1;
                dossierSearchResults = [];
                setLoading(false);
                closeResults();
                return;
            }

            if (dossierSearchAbortCtrl) dossierSearchAbortCtrl.abort();
            dossierSearchAbortCtrl = new AbortController();
            const reqId = ++dossierSearchRequestId;
            setLoading(true);

            try {
                const url = `/api/lineage/entities/?q=${encodeURIComponent(q)}&limit=15&include_boundaries=1`;
                const res = await fetch(url, { signal: dossierSearchAbortCtrl.signal });
                if (reqId !== dossierSearchRequestId) return;

                if (!res.ok) {
                    setLoading(false);
                    dossierSearchResults = [];
                    listEl.innerHTML = `<div class="dossier-search-status dossier-search-status-error" role="alert">Unable to search entities (HTTP ${res.status}).</div>`;
                    openResults();
                    return;
                }

                const payload = await res.json();
                if (reqId !== dossierSearchRequestId) return;
                setLoading(false);
                renderSearchResults(payload.results || [], q);
            } catch (err) {
                if (err.name === "AbortError" || reqId !== dossierSearchRequestId) return;
                setLoading(false);
                dossierSearchResults = [];
                listEl.innerHTML = `<div class="dossier-search-status dossier-search-status-error" role="alert">Network error while searching entities.</div>`;
                openResults();
            }
        };

        inputEl.addEventListener("input", () => {
            updateClearVisibility();
            if (dossierSearchDebounceTimer) clearTimeout(dossierSearchDebounceTimer);
            const q = inputEl.value.trim();
            if (!q) {
                runSearch("");
                return;
            }
            dossierSearchDebounceTimer = setTimeout(() => {
                runSearch(inputEl.value);
            }, 220);
        });

        inputEl.addEventListener("keydown", (e) => {
            if (e.key === "ArrowDown") {
                if (!listEl.hidden && dossierSearchResults.length > 0) {
                    e.preventDefault();
                    setActiveIndex(dossierSearchActiveIndex + 1);
                }
            } else if (e.key === "ArrowUp") {
                if (!listEl.hidden && dossierSearchResults.length > 0) {
                    e.preventDefault();
                    setActiveIndex(dossierSearchActiveIndex <= 0 ? dossierSearchResults.length - 1 : dossierSearchActiveIndex - 1);
                }
            } else if (e.key === "Enter") {
                if (!listEl.hidden && dossierSearchResults.length > 0) {
                    e.preventDefault();
                    const pickIdx = dossierSearchActiveIndex >= 0 ? dossierSearchActiveIndex : 0;
                    selectSearchResult(dossierSearchResults[pickIdx]);
                }
            } else if (e.key === "Escape") {
                if (!listEl.hidden) {
                    e.preventDefault();
                    closeResults();
                }
            }
        });

        if (clearBtn) {
            clearBtn.addEventListener("click", () => {
                if (dossierSearchDebounceTimer) clearTimeout(dossierSearchDebounceTimer);
                if (dossierSearchAbortCtrl) dossierSearchAbortCtrl.abort();
                dossierSearchRequestId += 1;
                dossierSearchResults = [];
                inputEl.value = "";
                setLoading(false);
                updateClearVisibility();
                closeResults();
                inputEl.focus();
            });
        }

        document.addEventListener("click", (e) => {
            if (!wrapEl.contains(e.target)) {
                closeResults();
            }
        });
    }

    initDossierEntitySearch();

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

    function syncTerritorialChangeEntity(entityName, snapshots, entityId = null, hasGeometry = true) {
        const isSameEntity = comparisonState.entity_name === entityName && comparisonState.comparison_status !== "idle";
        const yrs = (snapshots || []).map(s => s.start_year).filter(y => typeof y === "number");
        const canCompare = Boolean(hasGeometry && yrs.length > 0);

        const startSel = document.getElementById("tc-start-preset");
        const endSel = document.getElementById("tc-end-preset");
        const startInp = document.getElementById("tc-start-year");
        const endInp = document.getElementById("tc-end-year");
        const compareBtn = document.getElementById("tc-compare-btn");
        [startSel, endSel].forEach(sel => {
            if (!sel) return;
            sel.innerHTML = `<option value="">Custom / Snapshots...</option>` + yrs.map(y =>
                `<option value="${y}">${formatYearLabel(y)}</option>`
            ).join("");
            sel.disabled = !canCompare;
        });
        [startInp, endInp].forEach(inp => {
            if (inp) inp.disabled = !canCompare;
        });
        if (compareBtn) compareBtn.disabled = !canCompare;

        if (!canCompare) {
            if (tcAbortCtrl) tcAbortCtrl.abort();
            comparisonState.request_id += 1;
            comparisonState.entity_id = entityId || null;
            comparisonState.entity_name = entityName || null;
            comparisonState.requested_start_year = null;
            comparisonState.actual_start_snapshot_year = null;
            comparisonState.requested_end_year = null;
            comparisonState.actual_end_snapshot_year = null;
            comparisonState.comparison_status = "unavailable";
            if (startInp) startInp.value = "";
            if (endInp) endInp.value = "";
            clearTerritorialChangeLayers();
            resetTerritorialChangeMetrics(
                `Territorial change comparison is unavailable for ${entityName || "this entity"} because no HistoricalBoundary geometry records exist in PostGIS.`
            );
        } else if (!isSameEntity) {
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
        if (canCompare) syncComparisonInputsFromState(yrs);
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
                const succNames = (data.suggested_successors || []).map(s => s.to_name).join(", ");
                const msg = data.reason === "no_historical_geometry"
                    ? (data.warning || `Territorial change comparison is unavailable for ${data.entity_name} because no HistoricalBoundary geometry exists.`)
                    : data.reason === "entity_dissolved"
                        ? `${data.warning}${succNames ? ` Successors: ${succNames}.` : ""}`
                        : `${data.entity_name} has no valid snapshot for ${formatYearLabel(y1)} or ${formatYearLabel(y2)} (span: ${formatYearLabel(data.min_year)} – ${formatYearLabel(data.max_year)}).`;
                resetTerritorialChangeMetrics(msg);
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

    // =========================================================
    // PHASE 8: HISTORICAL INTELLIGENCE ENGINE UI
    // =========================================================
    let hiAbortCtrl = null;
    let activeIntelligenceRequestId = 0;

    async function loadEntityIntelligence(entityName, force = false) {
        const findingsEl = document.getElementById("hi-findings-list");
        const warnEl = document.getElementById("hi-sample-warning");
        const evEl = document.getElementById("hi-evidence-list");
        if (!findingsEl || !entityName) return;

        const normKey = entityName.trim().toLowerCase();
        if (!force && intelligenceLoadedForEntity === normKey) return;

        const renderIntelPayload = (d) => {
            intelligenceLoadedForEntity = normKey;
            if (warnEl) warnEl.textContent = d.geometry_notice || d.sample_size_warning || "";

            const findings = d.findings || [];
            if (findings.length === 0) {
                findingsEl.innerHTML = `<span class="atlas-muted-note">Insufficient snapshot or event data for analytical findings.</span>`;
            } else {
                findingsEl.innerHTML = findings.map(f => `
                    <details class="rel-dim-details" open>
                        <summary><span>${f.title}</span><span class="lineage-rel-badge">${f.classification}</span></summary>
                        <p class="tc-intel-summary" style="margin:0.25rem 0;">${f.description}</p>
                        <div class="lineage-canon-meta">Period: ${f.period} &bull; Method: ${f.methodology}</div>
                        <div class="lineage-canon-meta">Sources: ${(f.source_references || []).join(", ")} &bull; Coverage: ${f.data_coverage}</div>
                    </details>
                `).join("");
            }

            if ((d.historical_events || []).length === 0) {
                findingsEl.innerHTML += `<div class="rel-notice-box rel-notice-approx" style="margin-top:0.35rem;">No documented historical events recorded for ${escapeDossierHtml(entityName)} in the 19-event registry.</div>`;
            }

            if (evEl) {
                const ser = d.territorial_evolution || [];
                const evoSummary = ser.length ? `${ser.length} EPSG:6933 snapshots (${ser[0].year}–${ser[ser.length - 1].year})` : "None";
                evEl.innerHTML = `
                    <div class="tc-event-item"><strong>Territorial Series</strong><div class="lineage-canon-meta">${evoSummary}</div></div>
                    <div class="tc-event-item"><strong>Reliability Classification</strong><div class="lineage-canon-meta">${d.reliability?.overall_classification || "—"}: ${d.reliability?.classification_rules || ""}</div></div>
                    <div class="tc-event-item"><strong>Sample Coverage</strong><div class="lineage-canon-meta">${d.sample_size_warning || ""}</div></div>
                `;
            }
        };

        if (!force && dossierIntelligenceCache.has(normKey)) {
            renderIntelPayload(dossierIntelligenceCache.get(normKey));
            return;
        }

        if (hiAbortCtrl) hiAbortCtrl.abort();
        hiAbortCtrl = new AbortController();
        const reqId = ++activeIntelligenceRequestId;
        findingsEl.innerHTML = `<span class="atlas-muted-note">Computing traceable findings for ${escapeDossierHtml(entityName)}...</span>`;

        try {
            const res = await fetch(`/api/intelligence/entity/${encodeURIComponent(entityName)}/`, { signal: hiAbortCtrl.signal });
            if (reqId !== activeIntelligenceRequestId) return;
            if (!res.ok) {
                findingsEl.innerHTML = `<span class="atlas-muted-note">No intelligence profile available (HTTP ${res.status}). <button type="button" class="atlas-tl-btn tc-jump-btn" id="hi-retry-btn">Retry</button></span>`;
                document.getElementById("hi-retry-btn")?.addEventListener("click", () => loadEntityIntelligence(entityName, true));
                if (warnEl) warnEl.textContent = "";
                if (evEl) evEl.innerHTML = "";
                return;
            }
            const d = await res.json();
            if (reqId !== activeIntelligenceRequestId) return;
            if (dossierIntelligenceCache.size >= DOSSIER_INTELLIGENCE_CACHE_MAX) {
                const oldestKey = dossierIntelligenceCache.keys().next().value;
                if (oldestKey !== undefined) dossierIntelligenceCache.delete(oldestKey);
            }
            dossierIntelligenceCache.set(normKey, d);
            renderIntelPayload(d);
        } catch (err) {
            if (err.name !== "AbortError" && reqId === activeIntelligenceRequestId) {
                findingsEl.innerHTML = `<span class="atlas-muted-note">Error loading historical intelligence. <button type="button" class="atlas-tl-btn tc-jump-btn" id="hi-retry-btn">Retry</button></span>`;
                document.getElementById("hi-retry-btn")?.addEventListener("click", () => loadEntityIntelligence(entityName, true));
            }
        }
    }

    const hiEventPatternsCache = new Map();
    let patternsAbortCtrl = null;
    let activePatternsRequestId = 0;

    async function loadEventPatterns(force = false) {
        const outEl = document.getElementById("hi-patterns-summary");
        const gb = document.getElementById("hi-pattern-groupby")?.value || "era";
        if (!outEl) return;

        const renderPatterns = (d, groupByVal) => {
            const catRows = Object.entries(d.by_category || {}).map(([k, v]) => `${escapeDossierHtml(k)}: ${v}`).join(" • ");
            const perRows = Object.entries(d.by_period || {}).map(([k, v]) => `${escapeDossierHtml(k)}: ${v}`).join(" • ");
            outEl.innerHTML = `
                <div class="rel-notice-box rel-notice-approx">${escapeDossierHtml(d.sample_size_warning || "")}</div>
                <div class="tc-event-item"><strong>Total Curated Events: ${d.total_events}</strong><div class="lineage-canon-meta">${escapeDossierHtml(d.dataset || "")}</div></div>
                <div class="tc-event-item"><strong>By Period (${escapeDossierHtml(groupByVal)})</strong><div class="lineage-canon-meta">${perRows || "None"}</div></div>
                <div class="tc-event-item"><strong>By Category</strong><div class="lineage-canon-meta">${catRows || "None"}</div></div>
            `;
        };

        if (!force && hiEventPatternsCache.has(gb)) {
            activePatternsRequestId += 1;
            if (patternsAbortCtrl) patternsAbortCtrl.abort();
            renderPatterns(hiEventPatternsCache.get(gb), gb);
            return;
        }

        if (patternsAbortCtrl) patternsAbortCtrl.abort();
        patternsAbortCtrl = new AbortController();
        const reqId = ++activePatternsRequestId;
        outEl.innerHTML = `<span class="atlas-muted-note">Loading event patterns...</span>`;
        try {
            const res = await fetch(`/api/intelligence/event-patterns/?group_by=${encodeURIComponent(gb)}`, { signal: patternsAbortCtrl.signal });
            if (reqId !== activePatternsRequestId) return;
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}`);
            }
            const d = await res.json();
            if (reqId !== activePatternsRequestId) return;
            hiEventPatternsCache.set(gb, d);
            renderPatterns(d, gb);
        } catch (err) {
            if (err.name === "AbortError" || reqId !== activePatternsRequestId) return;
            outEl.innerHTML = `<span class="atlas-muted-note">Failed to load event patterns. <button type="button" class="atlas-tl-btn tc-jump-btn" id="hi-patterns-retry">Retry</button></span>`;
            document.getElementById("hi-patterns-retry")?.addEventListener("click", () => loadEventPatterns(true));
        }
    }

    const hiCompareCache = new Map();
    const HI_COMPARE_CACHE_MAX = 20;
    let compareAbortCtrl = null;
    let activeCompareRequestId = 0;

    async function runComparativeIntelligence(force = false) {
        const a = document.getElementById("hi-compare-a")?.value?.trim();
        const b = document.getElementById("hi-compare-b")?.value?.trim();
        const outEl = document.getElementById("hi-compare-result");
        if (!outEl || !a || !b) return;

        const cacheKey = `${a.toLowerCase()}::${b.toLowerCase()}`;
        const renderComparison = (d) => {
            const ea = d.entity_a;
            const eb = d.entity_b;
            const cp = d.comparable_period || {};
            const cpA = cp.entity_a || {};
            const cpB = cp.entity_b || {};
            const fmtYrs = (yrs) => {
                if (!yrs || !yrs.length) return "—";
                return yrs.length <= 6 ? yrs.join(", ") : `${yrs[0]}, ${yrs[1]}, … ${yrs[yrs.length - 1]} (${yrs.length})`;
            };
            const assocA = ea.event_counts_by_association || {};
            const assocB = eb.event_counts_by_association || {};
            outEl.innerHTML = `
                <table style="width:100%; border-collapse:collapse; font-size:0.72rem; margin-bottom:0.35rem;">
                    <thead><tr><th style="text-align:left;">Metric</th><th style="text-align:right;">${escapeDossierHtml(ea.entity_name)}</th><th style="text-align:right;">${escapeDossierHtml(eb.entity_name)}</th></tr></thead>
                    <tbody>
                        <tr><td>Observation Period</td><td style="text-align:right;">${ea.year_span.join("–")}</td><td style="text-align:right;">${eb.year_span.join("–")}</td></tr>
                        <tr><td>Snapshot Count</td><td style="text-align:right;">${ea.snapshot_count}</td><td style="text-align:right;">${eb.snapshot_count}</td></tr>
                        <tr><td>Snapshot Years</td><td style="text-align:right;">${fmtYrs(ea.snapshot_years)}</td><td style="text-align:right;">${fmtYrs(eb.snapshot_years)}</td></tr>
                        <tr><td>Max Temporal Gap</td><td style="text-align:right;">${ea.max_gap_years ?? 0} yrs</td><td style="text-align:right;">${eb.max_gap_years ?? 0} yrs</td></tr>
                        <tr><td>Comparable Period</td><td colspan="2" style="text-align:right;">${cp.available ? `${cp.overlap_span.join("–")} (${cpA.snapshot_count ?? 0} vs ${cpB.snapshot_count ?? 0} snaps)` : "Unavailable"}</td></tr>
                        ${cp.available ? `<tr><td>Overlap Peak Area</td><td style="text-align:right;">${cpA.peak_area_km2?.toLocaleString() || "—"} km²</td><td style="text-align:right;">${cpB.peak_area_km2?.toLocaleString() || "—"} km²</td></tr>` : ""}
                        <tr><td>Full Peak Area</td><td style="text-align:right;">${ea.peak_area_km2?.toLocaleString() || "—"} km²</td><td style="text-align:right;">${eb.peak_area_km2?.toLocaleString() || "—"} km²</td></tr>
                        <tr><td>Events (Direct/Geo)</td><td style="text-align:right;">${ea.event_count} (${assocA.directly_documented ?? 0}/${assocA.geographically_correlated ?? 0})</td><td style="text-align:right;">${eb.event_count} (${assocB.directly_documented ?? 0}/${assocB.geographically_correlated ?? 0})</td></tr>
                        <tr><td>Lineage Edges</td><td style="text-align:right;">${ea.lineage_edge_count}</td><td style="text-align:right;">${eb.lineage_edge_count}</td></tr>
                        <tr><td>Source Coverage</td><td style="text-align:right;">${escapeDossierHtml(ea.source_coverage?.status || "—")}</td><td style="text-align:right;">${escapeDossierHtml(eb.source_coverage?.status || "—")}</td></tr>
                        <tr><td>Reliability</td><td style="text-align:right;">${escapeDossierHtml(ea.reliability_classification)}</td><td style="text-align:right;">${escapeDossierHtml(eb.reliability_classification)}</td></tr>
                    </tbody>
                </table>
                ${d.peak_area_note ? `<div class="atlas-muted-note" style="font-size:0.7rem; margin-bottom:0.25rem;">${escapeDossierHtml(d.peak_area_note)}</div>` : ""}
                ${d.event_counting_methodology ? `<div class="atlas-muted-note" style="font-size:0.7rem; margin-bottom:0.25rem;">${escapeDossierHtml(d.event_counting_methodology)}</div>` : ""}
                ${(d.comparative_warnings || []).map(w => `<div class="rel-notice-box rel-notice-approx" style="margin-bottom:0.25rem;">${escapeDossierHtml(w)}</div>`).join("")}
            `;
        };

        if (!force && hiCompareCache.has(cacheKey)) {
            activeCompareRequestId += 1;
            if (compareAbortCtrl) compareAbortCtrl.abort();
            renderComparison(hiCompareCache.get(cacheKey));
            return;
        }

        if (compareAbortCtrl) compareAbortCtrl.abort();
        compareAbortCtrl = new AbortController();
        const reqId = ++activeCompareRequestId;
        outEl.innerHTML = `<span class="atlas-muted-note">Comparing ${escapeDossierHtml(a)} vs ${escapeDossierHtml(b)}...</span>`;
        try {
            const res = await fetch(
                `/api/intelligence/compare/?entity_a=${encodeURIComponent(a)}&entity_b=${encodeURIComponent(b)}`,
                { signal: compareAbortCtrl.signal }
            );
            if (reqId !== activeCompareRequestId) return;
            const d = await res.json();
            if (reqId !== activeCompareRequestId) return;
            if (!res.ok) {
                outEl.innerHTML = `<span class="atlas-muted-note">${escapeDossierHtml(d.error || "Comparison failed.")} <button type="button" class="atlas-tl-btn tc-jump-btn" id="hi-compare-retry">Retry</button></span>`;
                document.getElementById("hi-compare-retry")?.addEventListener("click", () => runComparativeIntelligence(true));
                return;
            }
            if (hiCompareCache.size >= HI_COMPARE_CACHE_MAX) {
                const oldestKey = hiCompareCache.keys().next().value;
                if (oldestKey !== undefined) hiCompareCache.delete(oldestKey);
            }
            hiCompareCache.set(cacheKey, d);
            renderComparison(d);
        } catch (err) {
            if (err.name === "AbortError" || reqId !== activeCompareRequestId) return;
            outEl.innerHTML = `<span class="atlas-muted-note">Error running comparison. <button type="button" class="atlas-tl-btn tc-jump-btn" id="hi-compare-retry">Retry</button></span>`;
            document.getElementById("hi-compare-retry")?.addEventListener("click", () => runComparativeIntelligence(true));
        }
    }

    document.querySelectorAll("[data-hi-tab]").forEach(btn => {
        btn.addEventListener("click", () => {
            const tab = btn.getAttribute("data-hi-tab");
            document.querySelectorAll("[data-hi-tab]").forEach(b => b.classList.toggle("active", b === btn));
            document.querySelectorAll(".hi-tab-panel").forEach(p => { p.hidden = (p.id !== `hi-panel-${tab}`); });
            if (tab === "patterns") loadEventPatterns(false);
            if (tab === "compare") runComparativeIntelligence(false);
        });
    });
    document.getElementById("hi-pattern-refresh")?.addEventListener("click", () => loadEventPatterns(true));
    document.getElementById("hi-pattern-groupby")?.addEventListener("change", () => loadEventPatterns(false));
    document.getElementById("hi-compare-btn")?.addEventListener("click", () => runComparativeIntelligence(true));

    let trackbEvalLoaded = false;
    let trackbEvalLoading = false;
    async function loadTrackBEvaluationStatus(force = false) {
        if (trackbEvalLoaded && !force) return;
        if (trackbEvalLoading) return;
        trackbEvalLoading = true;
        const discEl = document.getElementById("tb-disclosure");
        if (discEl && !trackbEvalLoaded) discEl.textContent = "Loading Track B evaluation status...";
        try {
            const [res, resHealth] = await Promise.all([
                fetch("/api/prediction/evaluation-status/"),
                fetch("/api/ingestion/health/?days=30"),
            ]);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const d = await res.json();
            trackbEvalLoaded = true;
            const obs = d.track_b_modern_observed || {};
            const exp = d.experimental_evaluation || {};
            const reg = d.model_registry || {};
            const prod = d.production_forecasts || {};
            const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
            setTxt("tb-events", `${(obs.processed_event_count ?? 0).toLocaleString()} (${(obs.territory_attributed_count ?? 0).toLocaleString()} attr.)`);
            setTxt("tb-bilateral", `${(obs.bilateral_resolved_count ?? 0).toLocaleString()} distinct (${obs.pair_tracked_bilateral_count ?? 0} in 4 pairs)`);
            setTxt("tb-days", `${obs.distinct_active_observation_days ?? 0} / ${obs.minimum_gate_days ?? 30} min`);
            setTxt("tb-elig-terrs", `${exp.eligible_territories_count ?? 0} / ${exp.total_territories_count ?? 249}`);
            setTxt("tb-elig-pairs", `${exp.eligible_pairs_count ?? 0} / ${exp.total_pairs_count ?? 4}`);
            const pairTxt = (exp.pair_eligibility || []).map(p => `${p.pair}: ${p.distinct_observation_days}d/${p.resolved_event_count}ev`).join(" | ");
            setTxt("tb-pair-reasons", pairTxt || "None eligible");
            setTxt("tb-reg-models", `${reg.registered_count ?? 0} reg / ${reg.approved_count ?? 0} approved`);
            setTxt("tb-eval-runs", `${(exp.recent_runs || []).length} recorded`);
            setTxt("tb-cal-status", reg.approved_count > 0 ? "Available" : "Unavailable (no approved model)");
            setTxt("tb-prod-status", (prod.status || "INSUFFICIENT_DATA").toUpperCase());
            setTxt("tb-disclosure", prod.disclosure || "Insufficient empirical data.");

            if (resHealth && resHealth.ok) {
                const h = await resHealth.json();
                const ih = h.ingestion_health || {};
                const tc = h.temporal_coverage || {};
                setTxt("tb-latest-ing", ih.latest_successful_ingestion_at ? ih.latest_successful_ingestion_at.slice(0, 19).replace("T", " ") + " UTC" : "No tracked runs yet");
                const srcTxt = (ih.sources || []).map(s => `${s.source_type}: ${s.latest_run_status}`).join(" | ");
                setTxt("tb-src-health", srcTxt || "—");
                setTxt("tb-ing-failures", `${(ih.recent_failures || []).length} in recent runs`);
                setTxt("tb-day-streak", `${tc.consecutive_day_streak ?? 0} consecutive UTC days`);
                setTxt("tb-missing-days", `${tc.missing_dates_count ?? 0} of ${tc.lookback_days ?? 30} days`);
            }
        } catch (err) {
            console.warn("Track B evaluation status failed:", err);
            if (discEl) {
                discEl.innerHTML = `Failed to load Track B evaluation status. <button type="button" class="atlas-tl-btn tc-jump-btn" id="tb-retry-btn">Retry</button>`;
                document.getElementById("tb-retry-btn")?.addEventListener("click", () => loadTrackBEvaluationStatus(true));
            }
        } finally {
            trackbEvalLoading = false;
        }
    }
    document.getElementById("dossier-trackb-section")?.addEventListener("toggle", (e) => {
        if (e.target.open) loadTrackBEvaluationStatus();
    });

    // Accessible Plain-Language Term Tooltips (Westphalia UI-A4)
    function initWestphaliaTermTooltips() {
        const pop = document.getElementById("wp-term-tooltip");
        if (!pop) return;
        let activeAnchor = null;

        function showTip(anchor) {
            const text = anchor.getAttribute("data-wp-tip");
            if (!text) return;
            activeAnchor = anchor;
            pop.textContent = text;
            pop.hidden = false;
            const rect = anchor.getBoundingClientRect();
            const left = Math.min(Math.max(12, rect.left - 20), Math.max(12, window.innerWidth - 296));
            const top = rect.bottom + 8 + 80 > window.innerHeight ? Math.max(12, rect.top - pop.offsetHeight - 8) : rect.bottom + 8;
            pop.style.left = `${left}px`;
            pop.style.top = `${top}px`;
        }

        function hideTip() {
            activeAnchor = null;
            pop.hidden = true;
        }

        document.querySelectorAll(".wp-info-tip[data-wp-tip]").forEach((el) => {
            el.addEventListener("mouseenter", () => showTip(el));
            el.addEventListener("focus", () => showTip(el));
            el.addEventListener("mouseleave", hideTip);
            el.addEventListener("blur", hideTip);
            el.addEventListener("click", (ev) => {
                ev.preventDefault();
                ev.stopPropagation();
                if (activeAnchor === el && !pop.hidden) hideTip();
                else showTip(el);
            });
        });

        document.addEventListener("keydown", (ev) => {
            if (ev.key === "Escape" && !pop.hidden) hideTip();
        });
        document.addEventListener("click", (ev) => {
            if (!pop.hidden && !ev.target.closest(".wp-info-tip")) hideTip();
        });
    }

    initWestphaliaTermTooltips();
    loadAllSovereignNations();
    initGlobe();

    if (new URLSearchParams(window.location.search).get("view") === "dossier") {
        switchWorkspaceView("dossier");
    }
});
