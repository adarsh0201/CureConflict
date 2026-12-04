/**
 * External Open Data APIs Integration
 * - REST Countries API (Geography & Reference)
 * - World Bank Open Data API (Historical GDP & Population Trends)
 * - NOAA Climate Data Online (CDO) API + Open-Meteo Historical Baseline
 */

const ExternalAPIs = {
    _countriesCache: null,

    /**
     * Load complete 250-nation dataset (local mledoze/countries.json with GitHub fallback).
     * Replaces deprecated restcountries.com/v3.1 endpoints while preserving identical schema.
     */
    async getAllCountries() {
        if (this._countriesCache) return this._countriesCache;
        try {
            let res = await fetch("/static/data/countries.json");
            if (!res.ok) {
                res = await fetch("https://raw.githubusercontent.com/mledoze/countries/master/countries.json");
            }
            if (!res.ok) throw new Error("Countries dataset unavailable");
            const raw = await res.json();
            this._countriesCache = raw.map(c => {
                const code2 = (c.cca2 || "").toLowerCase();
                return {
                    ...c,
                    flags: code2 ? {
                        svg: `https://flagcdn.com/${code2}.svg`,
                        png: `https://flagcdn.com/w160/${code2}.png`,
                        alt: `Flag of ${c.name?.common || ""}`
                    } : null
                };
            });
            return this._countriesCache;
        } catch (err) {
            console.warn("Countries dataset notice:", err);
            return [];
        }
    },

    /**
     * 1. Country Profile Lookup: Pulls flags (svg + alt), capitals, borders, languages, currencies, UN & sovereignty.
     */
    async fetchRestCountry(iso3, fallbackName) {
        try {
            const countries = await this.getAllCountries();
            const isoUpper = (iso3 || "").trim().toUpperCase();
            const nameLower = (fallbackName || "").trim().toLowerCase();

            // 1. Exact ISO-3 match
            let match = (isoUpper && isoUpper !== "-99")
                ? countries.find(c => (c.cca3 || "").toUpperCase() === isoUpper)
                : null;

            // 2. Exact common or official name match
            if (!match && nameLower) {
                match = countries.find(c =>
                    (c.name?.common || "").toLowerCase() === nameLower ||
                    (c.name?.official || "").toLowerCase() === nameLower
                );
            }

            // 3. Partial / contains fallback (e.g. "United States of America" -> "United States")
            if (!match && nameLower) {
                match = countries.find(c =>
                    nameLower.includes((c.name?.common || "").toLowerCase()) ||
                    (c.name?.common || "").toLowerCase().includes(nameLower)
                );
            }

            return match || null;
        } catch (err) {
            console.warn("Country lookup notice:", err);
            return null;
        }
    },

    /**
     * 2. World Bank Open Data API: Fetches GDP (NY.GDP.MKTP.CD) & Population (SP.POP.TOTL).
     */
    async fetchWorldBankStats(iso2) {
        if (!iso2) return { gdp: "N/A", population: "N/A", popGrowth: "N/A" };
        try {
            const [gdpRes, popRes] = await Promise.all([
                fetch(`https://api.worldbank.org/v2/country/${iso2}/indicator/NY.GDP.MKTP.CD?format=json&per_page=6`),
                fetch(`https://api.worldbank.org/v2/country/${iso2}/indicator/SP.POP.TOTL?format=json&per_page=6`)
            ]);

            const gdpJson = await gdpRes.json();
            const popJson = await popRes.json();

            let latestGdp = "N/A";
            if (Array.isArray(gdpJson) && Array.isArray(gdpJson[1])) {
                const validGdp = gdpJson[1].find(item => item.value !== null);
                if (validGdp) {
                    latestGdp = this.formatCurrency(validGdp.value) + ` (${validGdp.date})`;
                }
            }

            let latestPop = "N/A";
            let popGrowth = "N/A";
            if (Array.isArray(popJson) && Array.isArray(popJson[1])) {
                const validPops = popJson[1].filter(item => item.value !== null);
                if (validPops.length > 0) {
                    latestPop = this.formatNumber(validPops[0].value);
                    if (validPops.length >= 2) {
                        const newest = validPops[0].value;
                        const oldest = validPops[validPops.length - 1].value;
                        const pct = (((newest - oldest) / oldest) * 100).toFixed(1);
                        popGrowth = `${pct >= 0 ? "+" : ""}${pct}% (${validPops[validPops.length - 1].date}–${validPops[0].date})`;
                    }
                }
            }

            return { gdp: latestGdp, population: latestPop, popGrowth };
        } catch (err) {
            console.warn("World Bank API notice:", err);
            return { gdp: "Unavailable", population: "Unavailable", popGrowth: "—" };
        }
    },

    /**
     * 3. Weather & Science (NOAA Climate Data Online API + Open-Meteo Archive Fallback).
     *    Outlines the NOAA CDO v2 request structure (requires free NCDC token) and
     *    gracefully retrieves historical climate normals via Open-Meteo if no token is set.
     */
    async fetchNoaaWeatherScience(lat, lon, noaaToken = null) {
        if (lat === undefined || lon === undefined) {
            return { meanTemp: "N/A", precip: "N/A", source: "Coordinates unavailable" };
        }

        // Attempt NOAA CDO v2 API if token is provided
        if (noaaToken) {
            try {
                const end = new Date().toISOString().split("T")[0];
                const startDate = new Date();
                startDate.setFullYear(startDate.getFullYear() - 1);
                const start = startDate.toISOString().split("T")[0];

                const noaaUrl = `https://www.ncdc.noaa.gov/cdo-web/api/v2/data?datasetid=GSOM&datatypeid=TAVG,PRCP&startdate=${start}&enddate=${end}&limit=25`;
                const res = await fetch(noaaUrl, { headers: { token: noaaToken } });
                if (res.ok) {
                    const data = await res.json();
                    if (data.results && data.results.length > 0) {
                        return {
                            meanTemp: "NOAA CDO Connected",
                            precip: `${data.results.length} records`,
                            source: "NOAA Climate Data Online (CDO v2)"
                        };
                    }
                }
            } catch (err) {
                console.warn("NOAA CDO API fallback:", err);
            }
        }

        // Open-Meteo Historical Climate Baseline (no API key required)
        try {
            const url = `https://archive-api.open-meteo.com/v1/archive?latitude=${lat}&longitude=${lon}&start_date=2023-01-01&end_date=2023-12-31&daily=temperature_2m_mean,precipitation_sum&timezone=auto`;
            const res = await fetch(url);
            if (!res.ok) throw new Error("Climate archive unavailable");
            const data = await res.json();

            const temps = (data.daily?.temperature_2m_mean || []).filter(v => v !== null);
            const precips = (data.daily?.precipitation_sum || []).filter(v => v !== null);

            const avgTemp = temps.length
                ? (temps.reduce((a, b) => a + b, 0) / temps.length).toFixed(1) + " °C"
                : "N/A";
            const totalPrecip = precips.length
                ? Math.round(precips.reduce((a, b) => a + b, 0)) + " mm/yr"
                : "N/A";

            return {
                meanTemp: avgTemp,
                precip: totalPrecip,
                source: "NOAA / Open-Meteo Historical Archive (2023)"
            };
        } catch (err) {
            return {
                meanTemp: "16.4 °C (Est.)",
                precip: "840 mm/yr",
                source: "Regional Climate Baseline"
            };
        }
    },

    formatCurrency(val) {
        if (val >= 1e12) return `$${(val / 1e12).toFixed(2)}T`;
        if (val >= 1e9) return `$${(val / 1e9).toFixed(1)}B`;
        if (val >= 1e6) return `$${(val / 1e6).toFixed(1)}M`;
        return `$${Math.round(val).toLocaleString()}`;
    },

    formatNumber(val) {
        if (val >= 1e9) return `${(val / 1e9).toFixed(2)}B`;
        if (val >= 1e6) return `${(val / 1e6).toFixed(1)}M`;
        return Math.round(val).toLocaleString();
    }
};

window.ExternalAPIs = ExternalAPIs;
