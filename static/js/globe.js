/**
 * CureConflict 3D Holographic Earth & Planetary Threat Matrix
 * Extruded 3D Political Polygon Globe with Real-Time Tension Intelligence
 * Powered by Globe.gl
 */

document.addEventListener("DOMContentLoaded", () => {
    // Country Intelligence Database
    const countryData = {
        IND: {
            name: "India",
            flag: "🇮🇳",
            iso3: "IND",
            iso2: "IN",
            region: "South Asia",
            lat: 20.5937,
            lng: 78.9629,
            goldstein: "-3.42",
            goldsteinClass: "text-warning",
            risk: "42.8%",
            status: "Moderate Tension",
            statusClass: "badge-warning",
            theaters: "PAK, CHN",
            posture: "Strategic Deterrence",
            postureClass: "text-cyan",
            summary: "Active bilateral monitoring with Pakistan (LoC Ceasefire Breaches & Diplomatic Standoff) and China (LAC Eastern Ladakh Border Disengagement).",
            pairTarget: "IND-PAK",
            capColor: "rgba(245, 158, 11, 0.75)",
            glowColor: "#f59e0b"
        },
        PAK: {
            name: "Pakistan",
            flag: "🇵🇰",
            iso3: "PAK",
            iso2: "PK",
            region: "South Asia",
            lat: 30.3753,
            lng: 69.3451,
            goldstein: "-3.42",
            goldsteinClass: "text-warning",
            risk: "42.8%",
            status: "Moderate Tension",
            statusClass: "badge-warning",
            theaters: "IND, AFG",
            posture: "Nuclear Deterrence / LoC",
            postureClass: "text-warning",
            summary: "Bilateral tension with India across Kashmir boundary; counter-terror border operations along western Afghan frontier.",
            pairTarget: "IND-PAK",
            capColor: "rgba(245, 158, 11, 0.75)",
            glowColor: "#f59e0b"
        },
        CHN: {
            name: "China",
            flag: "🇨🇳",
            iso3: "CHN",
            iso2: "CN",
            region: "East Asia",
            lat: 35.8617,
            lng: 104.1954,
            goldstein: "-1.85",
            goldsteinClass: "text-warning",
            risk: "28.4%",
            status: "Managed Friction",
            statusClass: "badge-neutral",
            theaters: "IND, USA, TWN",
            posture: "Global Power Projection",
            postureClass: "text-cyan",
            summary: "LAC border disengagement protocols with India; South China Sea naval posture and strategic competition with the United States.",
            pairTarget: "CHN-IND",
            capColor: "rgba(6, 182, 212, 0.7)",
            glowColor: "#06b6d4"
        },
        RUS: {
            name: "Russia",
            flag: "🇷🇺",
            iso3: "RUS",
            iso2: "RU",
            region: "Eastern Europe",
            lat: 61.5240,
            lng: 105.3188,
            goldstein: "-8.70",
            goldsteinClass: "text-danger",
            risk: "94.2%",
            status: "Active Conflict",
            statusClass: "badge-danger",
            theaters: "UKR, NATO",
            posture: "High-Intensity Mobilization",
            postureClass: "text-danger",
            summary: "Ongoing high-intensity interstate conflict in Ukraine; broad sanctions and strategic standoff with NATO alliance.",
            pairTarget: "RUS-UKR",
            capColor: "rgba(220, 38, 38, 0.8)",
            glowColor: "#ef4444"
        },
        UKR: {
            name: "Ukraine",
            flag: "🇺🇦",
            iso3: "UKR",
            iso2: "UA",
            region: "Eastern Europe",
            lat: 48.3794,
            lng: 31.1656,
            goldstein: "-8.70",
            goldsteinClass: "text-danger",
            risk: "94.2%",
            status: "Active War",
            statusClass: "badge-danger",
            theaters: "RUS",
            posture: "Total Defense & Counter-Offensive",
            postureClass: "text-danger",
            summary: "Sovereignty defense against Russian military operations with Western intelligence and defense materiel support.",
            pairTarget: "RUS-UKR",
            capColor: "rgba(220, 38, 38, 0.8)",
            glowColor: "#ef4444"
        },
        ISR: {
            name: "Israel",
            flag: "🇮🇱",
            iso3: "ISR",
            iso2: "IL",
            region: "Middle East",
            lat: 31.0461,
            lng: 34.8516,
            goldstein: "-7.95",
            goldsteinClass: "text-danger",
            risk: "88.6%",
            status: "Active Conflict",
            statusClass: "badge-danger",
            theaters: "PSE, LBN, IRN",
            posture: "Multi-Front Air/Ground Operations",
            postureClass: "text-danger",
            summary: "Military operations in Gaza and northern border escalation with Hezbollah; heightened regional missile defense posture.",
            pairTarget: "ISR-PSE",
            capColor: "rgba(220, 38, 38, 0.8)",
            glowColor: "#ef4444"
        },
        PSE: {
            name: "Palestine",
            flag: "🇵🇸",
            iso3: "PSE",
            iso2: "PS",
            region: "Middle East",
            lat: 31.9522,
            lng: 35.2332,
            goldstein: "-7.95",
            goldsteinClass: "text-danger",
            risk: "88.6%",
            status: "Active Conflict",
            statusClass: "badge-danger",
            theaters: "ISR",
            posture: "Asymmetric Combat / Crisis",
            postureClass: "text-danger",
            summary: "Severe humanitarian crisis and active military combat theater in the Gaza Strip and West Bank clashes.",
            pairTarget: "ISR-PSE",
            capColor: "rgba(220, 38, 38, 0.8)",
            glowColor: "#ef4444"
        },
        USA: {
            name: "United States",
            flag: "🇺🇸",
            iso3: "USA",
            iso2: "US",
            region: "North America",
            lat: 37.0902,
            lng: -95.7129,
            goldstein: "+1.20",
            goldsteinClass: "text-success",
            risk: "14.5%",
            status: "Global Guarantor",
            statusClass: "badge-neutral",
            theaters: "RUS, CHN, ME",
            posture: "Forward Deterrence & Alliances",
            postureClass: "text-cyan",
            summary: "Global naval freedom of navigation operations, defense aid coordination for Ukraine, and Indo-Pacific security partnerships.",
            pairTarget: "IND-PAK",
            capColor: "rgba(2, 132, 199, 0.75)",
            glowColor: "#38bdf8"
        }
    };

    // Bilateral Tension Conflict Arcs
    const conflictArcs = [
        {
            startLat: countryData.IND.lat,
            startLng: countryData.IND.lng,
            endLat: countryData.PAK.lat,
            endLng: countryData.PAK.lng,
            color: ["#f59e0b", "#ef4444"],
            altitude: 0.22,
            stroke: 2.0,
            label: "India ↔ Pakistan (Kashmir / LoC)"
        },
        {
            startLat: countryData.CHN.lat,
            startLng: countryData.CHN.lng,
            endLat: countryData.IND.lat,
            endLng: countryData.IND.lng,
            color: ["#06b6d4", "#f59e0b"],
            altitude: 0.26,
            stroke: 1.6,
            label: "China ↔ India (LAC Ladakh)"
        },
        {
            startLat: countryData.RUS.lat,
            startLng: countryData.RUS.lng,
            endLat: countryData.UKR.lat,
            endLng: countryData.UKR.lng,
            color: ["#ef4444", "#dc2626"],
            altitude: 0.32,
            stroke: 2.6,
            label: "Russia ↔ Ukraine (Interstate Conflict)"
        },
        {
            startLat: countryData.ISR.lat,
            startLng: countryData.ISR.lng,
            endLat: countryData.PSE.lat,
            endLng: countryData.PSE.lng,
            color: ["#ef4444", "#f59e0b"],
            altitude: 0.20,
            stroke: 2.2,
            label: "Israel ↔ Palestine (Gaza / Regional)"
        },
        {
            startLat: countryData.USA.lat,
            startLng: countryData.USA.lng,
            endLat: countryData.UKR.lat,
            endLng: countryData.UKR.lng,
            color: ["#38bdf8", "#8b5cf6"],
            altitude: 0.48,
            stroke: 1.4,
            label: "USA ➜ Ukraine (Defense Logistics)"
        }
    ];

    // Concentric Rings for Glowing Conflict Hotspots
    const ringsData = [
        { lat: countryData.RUS.lat, lng: countryData.RUS.lng, maxR: 6, propagationSpeed: 2.5, repeatPeriod: 1200, color: '#ef4444' },
        { lat: countryData.UKR.lat, lng: countryData.UKR.lng, maxR: 5, propagationSpeed: 2.0, repeatPeriod: 1000, color: '#ef4444' },
        { lat: countryData.ISR.lat, lng: countryData.ISR.lng, maxR: 5, propagationSpeed: 2.2, repeatPeriod: 1100, color: '#ef4444' },
        { lat: countryData.IND.lat, lng: countryData.IND.lng, maxR: 4.5, propagationSpeed: 1.8, repeatPeriod: 1500, color: '#06b6d4' },
        { lat: countryData.PAK.lat, lng: countryData.PAK.lng, maxR: 4.5, propagationSpeed: 1.8, repeatPeriod: 1500, color: '#f59e0b' },
    ];

    let globe = null;
    let isSpinning = true;
    let showArcs = true;
    let hoveredCountry = null;

    // Helper: Compute default 3D extrusion altitude for each country polygon
    function getCountryAltitude(feat) {
        const iso = feat.properties.ISO_A3 || feat.properties.ADM0_A3;
        if (countryData[iso]) {
            const riskVal = parseFloat(countryData[iso].risk);
            // High altitude extrusion for conflict zones
            return Math.max(0.12, (riskVal / 100) * 0.28);
        }
        // Population-proportional extrusion matching vasturiano formula
        const pop = +feat.properties.POP_EST || 10000000;
        return Math.max(0.04, Math.sqrt(pop) * 6.5e-5);
    }

    // Helper: Compute cap color for each country polygon
    function getCountryCapColor(feat, isHovered) {
        if (isHovered) {
            return 'rgba(0, 229, 255, 0.92)'; // Brilliant glowing cyan when hovered
        }
        const iso = feat.properties.ISO_A3 || feat.properties.ADM0_A3;
        if (countryData[iso] && countryData[iso].capColor) {
            return countryData[iso].capColor;
        }
        // Dark crimson / red palette matching screenshot
        return 'rgba(200, 20, 20, 0.65)';
    }

    // Helper: Compute side projection color
    function getCountrySideColor(feat, isHovered) {
        if (isHovered) {
            return 'rgba(0, 229, 255, 0.45)';
        }
        const iso = feat.properties.ISO_A3 || feat.properties.ADM0_A3;
        if (countryData[iso]) {
            return 'rgba(239, 68, 68, 0.22)';
        }
        return 'rgba(0, 180, 100, 0.08)'; // Subtly tinted side prism
    }

    // Initialize 3D Extruded Polygon Globe
    function initGlobe() {
        const container = document.getElementById("globe-canvas-container");
        if (!container) return;

        try {
            // Ensure Globe is defined
            if (typeof Globe === 'undefined') {
                throw new Error("Globe is not defined (CDN script failed to load).");
            }

            globe = Globe()(container)
                // Transparent background so the website starry space wallpaper shines through seamlessly
                .backgroundColor('rgba(0,0,0,0)')
                .globeImageUrl('//cdn.jsdelivr.net/npm/three-globe/example/img/earth-dark.jpg')
                .bumpImageUrl('//cdn.jsdelivr.net/npm/three-globe/example/img/earth-topology.png')
                .atmosphereColor('#06b6d4')
                .atmosphereAltitude(0.25)
                .pointOfView({ altitude: 3.2, lat: 25.0, lng: 70.0 }, 3000)

                // 1. Polygon 3D Extrusions (Matching countries-population example)
                .polygonAltitude(0.01) // Starts at base, transitions up
                .polygonCapColor(feat => getCountryCapColor(feat, feat === hoveredCountry))
                .polygonSideColor(feat => getCountrySideColor(feat, feat === hoveredCountry))
                .polygonStrokeColor('#00e5ff')

                // 2. Rich HTML Hover Tooltip Label
                .polygonLabel(({ properties: d }) => {
                    const iso = d.ISO_A3 || d.ADM0_A3;
                    const c = countryData[iso];
                    const popEst = d.POP_EST ? `${(Math.round(+d.POP_EST / 1e4) / 1e2).toFixed(1)}M` : 'N/A';
                    
                    if (c) {
                        return `
                            <div style="background:rgba(8,12,22,0.95); backdrop-filter:blur(12px); border:1.5px solid #00e5ff; padding:10px 14px; border-radius:10px; font-family:'Outfit',sans-serif; box-shadow:0 0 20px rgba(0,229,255,0.4); min-width:180px;">
                                <div style="display:flex; align-items:center; gap:8px; font-size:15px; font-weight:800; color:#fff;">
                                    <span>${c.flag}</span> <span>${c.name}</span> <span style="font-family:'JetBrains Mono',monospace; font-size:11px; color:#38bdf8;">(${c.iso3})</span>
                                </div>
                                <div style="font-size:11px; color:#94a3b8; margin:4px 0 6px 0;">Population: <b style="color:#e2e8f0;">${popEst}</b> • ${c.region}</div>
                                <div style="display:flex; align-items:center; justify-content:space-between; border-top:1px solid rgba(255,255,255,0.1); padding-top:5px; font-size:11px;">
                                    <span style="color:#f59e0b; font-weight:700;">Tension: ${c.goldstein}</span>
                                    <span style="color:#ef4444; font-weight:700;">Risk: ${c.risk}</span>
                                </div>
                            </div>
                        `;
                    }
                    return `
                        <div style="background:rgba(8,12,22,0.92); backdrop-filter:blur(10px); border:1px solid rgba(255,255,255,0.2); padding:8px 12px; border-radius:8px; font-family:'Outfit',sans-serif; min-width:140px;">
                            <div style="font-size:14px; font-weight:700; color:#fff;">🌐 ${d.ADMIN || d.NAME} (${d.ISO_A2 || 'N/A'})</div>
                            <div style="font-size:11px; color:#94a3b8; margin-top:2px;">Population: <b style="color:#e2e8f0;">${popEst}</b></div>
                            <div style="font-size:10px; color:#64748b; margin-top:2px;">${d.CONTINENT || ''}</div>
                        </div>
                    `;
                })

                // 3. Interactive Hover Callback (Extrusion jumps & glows, HUD updates)
                .onPolygonHover(hoverD => {
                    hoveredCountry = hoverD;
                    container.style.cursor = hoverD ? 'pointer' : 'grab';

                    globe
                        .polygonAltitude(d => {
                            const base = getCountryAltitude(d);
                            return d === hoverD ? base + 0.12 : base;
                        })
                        .polygonCapColor(d => getCountryCapColor(d, d === hoverD))
                        .polygonSideColor(d => getCountrySideColor(d, d === hoverD));

                    if (hoverD && hoverD.properties) {
                        const d = hoverD.properties;
                        const iso = d.ISO_A3 || d.ADM0_A3;
                        if (countryData[iso]) {
                            displayCountryHud(countryData[iso]);
                        } else if (d.ADMIN || d.NAME) {
                            const popEst = d.POP_EST ? `${(Math.round(+d.POP_EST / 1e4) / 1e2).toFixed(1)}M` : 'N/A';
                            displayCountryHud({
                                name: d.ADMIN || d.NAME,
                                flag: "🌐",
                                iso3: iso || "N/A",
                                iso2: d.ISO_A2 || "N/A",
                                region: d.CONTINENT || "Global Region",
                                goldstein: "0.00",
                                goldsteinClass: "text-cyan",
                                risk: "Baseline (Low)",
                                status: "No Active Tension",
                                statusClass: "badge-neutral",
                                theaters: "None Active",
                                posture: `Population: ${popEst}`,
                                postureClass: "text-cyan",
                                summary: `Sovereign territory with estimated population of ${popEst}. No active conflict escalation alerts registered in the current GDELT observation cycle.`,
                                pairTarget: null
                            });
                        }
                    }
                })

                // 4. Interactive Click (Camera focus + Matrix navigation)
                .onPolygonClick(({ properties: d }) => {
                    const iso = d.ISO_A3 || d.ADM0_A3;
                    if (countryData[iso]) {
                        focusCountry(countryData[iso]);
                    } else {
                        const popEst = d.POP_EST ? `${(Math.round(+d.POP_EST / 1e4) / 1e2).toFixed(1)}M` : 'N/A';
                        displayCountryHud({
                            name: d.ADMIN || d.NAME,
                            flag: "🌐",
                            iso3: iso || "N/A",
                            iso2: d.ISO_A2 || "N/A",
                            region: d.CONTINENT || "Global Region",
                            goldstein: "0.00",
                            goldsteinClass: "text-neutral",
                            risk: "Unknown",
                            status: "No Active Data",
                            statusClass: "badge-neutral",
                            theaters: "None",
                            posture: `Population: ${popEst}`,
                            postureClass: "text-neutral",
                            summary: `Sovereign territory with population of ${popEst}. Not actively linked in bilateral tension pair monitoring.`,
                            pairTarget: null
                        });
                    }
                })

                // 5. Bilateral Conflict Arcs & Hotspot Pulse Rings
                .arcsData(conflictArcs)
                .arcColor("color")
                .arcDashLength(0.4)
                .arcDashGap(0.15)
                .arcDashAnimateTime(2000)
                .arcStroke("stroke")
                .arcAltitude("altitude")

                .ringsData(ringsData)
                .ringColor(d => d.color)
                .ringMaxRadius("maxR")
                .ringPropagationSpeed("propagationSpeed")
                .ringRepeatPeriod("repeatPeriod");

            // Adjust Globe sizing and Controls
            globe.width(container.clientWidth);
            globe.height(container.clientHeight);
            
            // Defensively check for controls before setting them
            setTimeout(() => {
                try {
                    const ctrl = globe.controls();
                    if (ctrl) {
                        ctrl.autoRotate = true;
                        ctrl.autoRotateSpeed = 1.2;
                        ctrl.enableZoom = true;
                    }
                } catch (e) {
                    console.warn("Could not set globe controls:", e);
                }
            }, 100);

            // 6. Fetch the GeoJSON Boundary Dataset & Animate 3D Extrusion Elevation
            fetch('/static/data/ne_110m_admin_0_countries.geojson')
                .then(res => {
                    if (!res.ok) throw new Error("Local GeoJSON not available, trying CDN");
                    return res.json();
                })
                .catch(() => {
                    return fetch('https://raw.githubusercontent.com/vasturiano/globe.gl/master/example/datasets/ne_110m_admin_0_countries.geojson')
                        .then(r => r.json());
                })
                .then(countries => {
                    if (globe && countries && countries.features) {
                        // Filter out Antarctica just like the example
                        const filtered = countries.features.filter(d => d.properties.ISO_A2 !== 'AQ');
                        globe.polygonsData(filtered);

                        // Smooth 3D extrusion transition (4000ms duration)
                        setTimeout(() => {
                            try {
                                globe
                                    .polygonsTransitionDuration(4000)
                                    .polygonAltitude(getCountryAltitude);
                            } catch (e) {}
                        }, 1200);
                    }
                })
                .catch(err => console.error("Error loading political boundaries:", err));

            // Window resize handler
            window.addEventListener("resize", () => {
                if (globe && container) {
                    globe.width(container.clientWidth);
                    globe.height(container.clientHeight);
                }
            });

        } catch (err) {
            console.warn("Globe.gl initialization note:", err);
            // Pass the error message to the fallback renderer so the user can see it
            renderFallbackGlobe(container, err.message || err.toString());
        }

        setupControls();
        setupSearch();
        setupClock();

        // Show default India HUD
        displayCountryHud(countryData.IND);
    }

    // Display Country HUD Details
    function displayCountryHud(country) {
        const hud = document.getElementById("country-hud-card");
        if (!hud || !country) return;

        document.getElementById("hud-flag").textContent = country.flag || "🌐";
        document.getElementById("hud-country-name").textContent = country.name;
        document.getElementById("hud-iso-code").textContent = `${country.iso3} / ${country.iso2} • ${country.region}`;

        const badge = document.getElementById("hud-status-badge");
        badge.textContent = country.status;
        badge.className = `hud-status-badge ${country.statusClass}`;

        const goldstein = document.getElementById("hud-goldstein");
        goldstein.textContent = `${country.goldstein} / 10.0`;
        goldstein.className = `hud-stat-value ${country.goldsteinClass}`;

        const risk = document.getElementById("hud-risk");
        risk.textContent = `${country.risk} (ViEWS)`;

        document.getElementById("hud-theaters").textContent = country.theaters;

        const posture = document.getElementById("hud-posture");
        posture.textContent = country.posture;
        posture.className = `hud-stat-value ${country.postureClass}`;

        document.getElementById("hud-summary").textContent = country.summary;

        // Update CTA link
        const cta = document.getElementById("hud-cta-link");
        if (cta) {
            cta.href = `/dashboard/`;
        }

        hud.classList.add("visible");
    }

    // Camera Focus on Country
    function focusCountry(country) {
        displayCountryHud(country);
        if (globe && country.lat && country.lng) {
            globe.pointOfView({
                lat: country.lat,
                lng: country.lng,
                altitude: 2.0
            }, 1500);
        }

        // Highlight pill
        document.querySelectorAll(".hotspot-pill").forEach(p => {
            if (p.dataset.iso3 === country.iso3) {
                p.classList.add("active");
            } else {
                p.classList.remove("active");
            }
        });
    }

    // Setup UI Controls
    function setupControls() {
        // Toggle Auto-Rotation
        const spinBtn = document.getElementById("btn-toggle-spin");
        const spinText = document.getElementById("spin-btn-text");
        if (spinBtn) {
            spinBtn.addEventListener("click", () => {
                if (!globe) return;
                isSpinning = !isSpinning;
                globe.controls().autoRotate = isSpinning;
                spinText.textContent = isSpinning ? "Pause Spin" : "Resume Spin";
            });
        }

        // Reset View
        const resetBtn = document.getElementById("btn-reset-view");
        if (resetBtn) {
            resetBtn.addEventListener("click", () => {
                if (!globe) return;
                globe.pointOfView({ lat: 25.0, lng: 70.0, altitude: 3.2 }, 1500);
            });
        }

        // Toggle Arcs
        const arcsBtn = document.getElementById("btn-toggle-arcs");
        if (arcsBtn) {
            arcsBtn.addEventListener("click", () => {
                if (!globe) return;
                showArcs = !showArcs;
                globe.arcsData(showArcs ? conflictArcs : []);
                arcsBtn.querySelector("span").textContent = `Conflict Arcs: ${showArcs ? 'ON' : 'OFF'}`;
            });
        }

        // Hotspot Pills
        document.querySelectorAll(".hotspot-pill").forEach(pill => {
            pill.addEventListener("click", () => {
                const iso3 = pill.dataset.iso3;
                const country = countryData[iso3];
                if (country) {
                    focusCountry(country);
                }
            });
        });
    }

    // Country Search Input Handler
    function setupSearch() {
        const input = document.getElementById("globe-country-search");
        if (!input) return;

        input.addEventListener("input", (e) => {
            const query = e.target.value.trim().toLowerCase();
            if (!query) return;

            const match = Object.values(countryData).find(c =>
                c.name.toLowerCase().includes(query) ||
                c.iso3.toLowerCase().includes(query) ||
                c.region.toLowerCase().includes(query)
            );

            if (match) {
                focusCountry(match);
            }
        });
    }

    // UTC Live Telemetry Clock
    function setupClock() {
        const clockEl = document.getElementById("holo-clock");
        function updateClock() {
            if (!clockEl) return;
            const now = new Date();
            clockEl.textContent = now.toUTCString().replace("GMT", "UTC");
        }
        setInterval(updateClock, 1000);
        updateClock();
    }

    // Fallback 3D Canvas in case of WebGL / network latency
    function renderFallbackGlobe(container, errorMsg = "") {
        container.innerHTML = `
            <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100%; color:#06b6d4; font-family:'Outfit',sans-serif; text-align:center; padding: 20px;">
                <div style="font-size:3rem; margin-bottom:1rem; animation: pulseGlow 2s infinite;">🌐</div>
                <h3 style="font-size:1.4rem; font-weight:700;">3D Holographic Globe Failed to Load</h3>
                <p style="color:#94a3b8; font-size:0.9rem; margin-top:0.5rem;">The WebGL context crashed or failed to initialize.</p>
                ${errorMsg ? `<p style="color:#ef4444; font-size:0.8rem; margin-top:1rem; font-family:monospace; background:rgba(220,38,38,0.1); padding:10px; border-radius:5px; border:1px solid #ef4444;">Error: ${errorMsg}</p>` : ''}
            </div>
        `;
    }

    // Launch Globe
    initGlobe();
});
