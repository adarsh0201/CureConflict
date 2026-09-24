# CureConflict

> **Planetary Geopolitical Tension & Conflict Resolution Platform**

CureConflict is an advanced strategic intelligence platform that monitors bilateral tension across sovereign territory pairs, links current global events to historical precedents, and models strategic decision-making using Game Theory (Nash Equilibrium) and calibrated machine learning forecasting (ViEWS methodology).

---

## 🌟 Features

- **3D Extruded Polygon Earth Homepage**:
  - Interactive 3D globe powered by Three.js & Globe.gl.
  - 3D sovereign nation prism extrusions with real-time hover glow.
  - Animated conflict trajectory arcs connecting active dispute theaters (`India ↔ Pakistan`, `China ↔ India`, `Russia ↔ Ukraine`, `Israel ↔ Palestine`).
  - Tactical Intelligence HUD Card displaying real-time Goldstein scores, escalation probabilities, and strategic briefs.

- **Strategic Bilateral Dashboard (`/dashboard/`)**:
  - **Bilateral Pair Selector**: Live switching between monitored theaters.
  - **Game Theory Lab**: Interactive normal-form 2x2 payoff matrix with Nash Equilibrium computation via `nashpy`.
  - **ML Risk Forecasting**: Rolling 3-month calibrated conflict escalation probabilities with SHAP feature attribution waterfall.
  - **Real-Time Event Stream**: NLP-enriched events with CAMEO taxonomy coding, Goldstein scores, and entity recognition.
  - **REST API Playground**: Direct interactive query console for all endpoints.

- **Modular Backend Architecture**:
  - `entities`: Sovereignty models (`Territory`, `TerritoryPair` with canonical sorting).
  - `ingestion`: Multi-source data pipeline (`Source`, `RawEvent` for GDELT, ACLED, etc.).
  - `events`: NLP-enriched events (`ProcessedEvent`).
  - `linking`: FAISS semantic similarity & historical precedents (`EventEmbedding`, `PrecedentLink`).
  - `gametheory`: Strategic payoff matrices & equilibrium solver (`PayoffMatrix`, `EquilibriumResult`).
  - `prediction`: ViEWS-style rolling time-window risk models (`RiskScore` + SHAP breakdown).
  - `api`: Django REST Framework ViewSets and serializers.

---

## 🚀 Quick Start

### 1. Clone the Repository
```bash
git clone https://github.com/adarsh0201/CureConflict.git
cd CureConflict
```

### 2. Create and Activate Virtual Environment
```bash
python -m venv .venv
# On Windows PowerShell:
.venv\Scripts\Activate.ps1
# On Linux / macOS:
source .venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Apply Database Migrations & Seed Data
```bash
python manage.py migrate
python manage.py seed_entities
python manage.py seed_sources
```

### 5. Start Development Server
```bash
python manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in your browser!

---

## 📜 API Endpoints

- `GET /api/territories/` — Geopolitical entities and ISO codes
- `GET /api/pairs/` — Bilateral territory tension pairs
- `GET /api/events/?territory=IND&category=POLITICS` — Processed event feed
- `GET /api/payoff-matrices/` — Game theory payoff grids & Nash equilibria
- `GET /api/risk-scores/` — Calibrated ML risk forecasts & SHAP feature drivers
- `GET /api/sources/` — Data ingestion feeds

---

## 🛡️ Methodology Constraints
- **Rolling Windows**: Output calibrated risk probabilities over defined time windows (ViEWS methodology) rather than predicting point dates.
- **Walk-Forward Validation**: Strict temporal training on past data with evaluation on future slices.
- **Explainability**: Transparent SHAP feature attributions on all risk scores and empirical feature inputs on all game-theory payoff matrices.
