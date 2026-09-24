/**
 * CureConflict API Client Wrapper
 */
const CureConflictAPI = {
    baseURL: window.location.origin,

    async request(endpoint) {
        const startTime = performance.now();
        try {
            const res = await fetch(`${this.baseURL}${endpoint}`);
            const duration = Math.round(performance.now() - startTime);
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}: ${res.statusText}`);
            }
            const data = await res.json();
            return { data, duration, status: res.status };
        } catch (err) {
            const duration = Math.round(performance.now() - startTime);
            return { error: err.message, duration, status: 500 };
        }
    },

    async getTerritories() {
        return this.request('/api/territories/');
    },

    async getPairs() {
        return this.request('/api/pairs/');
    },

    async getEvents(params = {}) {
        const search = new URLSearchParams(params).toString();
        const endpoint = search ? `/api/events/?${search}` : '/api/events/';
        return this.request(endpoint);
    },

    async getPayoffMatrices() {
        return this.request('/api/payoff-matrices/');
    },

    async getRiskScores() {
        return this.request('/api/risk-scores/');
    },

    async getSources() {
        return this.request('/api/sources/');
    }
};

window.CureConflictAPI = CureConflictAPI;
