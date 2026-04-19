# Project Voyage

> Real-time logistics intelligence platform. Tracks ships and aircraft across the globe, scores route risk using geopolitical and weather signals, and surfaces everything in a Palantir-grade dark UI.

Built for the mission: life-saving drugs and critical cargo must reach their destination even when wars, disasters, and sanctions disrupt normal logistics.

---

## Quick Start

```bash
git clone <repo-url> && cd project-voyage
make up          # builds images, runs tests, starts everything
```

Everything runs in Docker. You don't need Python or Node installed locally.

| Service | URL |
|---|---|
| **API** (REST + WebSocket) | http://localhost:8000 |
| **API docs** (OpenAPI) | http://localhost:8000/docs |
| **Frontend** (Next.js) | http://localhost:3000 |
| **Redpanda Console** (Kafka UI) | http://localhost:8080 |
| **MLflow** | http://localhost:5001 |
| **Grafana** | http://localhost:3001 — `admin / voyage` |
| **Prometheus** | http://localhost:9090 |

```bash
make reset && make up    # wipe all data and start fresh
make test                # run unit tests only (no Docker needed)
make logs-api            # tail API logs
make shell-db            # open psql
```

---

## What It Does

```
AISstream.io / OpenSky    Open-Meteo           GDELT / ACLED
(vessel positions)        (weather)            (geopolitical events)
       │                      │                       │
       ▼                      ▼                       ▼
  ┌─────────────────────────────────────────────────────┐
  │           Redpanda  (Kafka-compatible)              │
  │  vessel_positions  flight_positions  weather_events │
  │  osint_events      route_alerts                     │
  └─────────────┬───────────────────────────────────────┘
                │
        ┌───────┴────────┐
        ▼                ▼
  Kafka consumers    ARQ workers
  (DB writers)       (cron jobs)
        │
        ▼
  PostgreSQL 16 + TimescaleDB + PostGIS
  (vessel_tracks, flight_tracks,
   geopolitical_events, weather_snapshots)
        │
        ├──────────────────────┐
        ▼                      ▼
  FastAPI REST API      Redis pub/sub
  /api/v1/vessels       voyage:live:positions
  /api/v1/flights             │
  /api/v1/routes              ▼
                        WebSocket /ws/live
                              │
                              ▼
                        Next.js Frontend
                        (deck.gl map, Recharts)
```

---

## Architecture Decisions

| # | Decision | Choice | Why |
|---|---|---|---|
| 001 | Database | PostgreSQL + TimescaleDB + PostGIS | One engine: time-series + geospatial + relational |
| 002 | Message Queue | Redpanda | Kafka API, no JVM, single binary |
| 003 | Cache + Pub/Sub | Redis | WebSocket fan-out across replicas |
| 004 | Task Queue | ARQ | asyncio-native, pairs with FastAPI |
| 005 | Package Manager | uv | 100× faster than pip, unified lockfile |
| 006 | Backend | FastAPI | Async, auto OpenAPI docs, native WebSocket |
| 007 | ML | Separate FastAPI microservice | Heavy deps isolated, independent scaling |
| 008 | Map | deck.gl + MapLibre | WebGL — renders 500k+ points at 60fps |
| 009 | Real-time | WebSocket over SSE | Bidirectional filter commands |
| 010 | Frontend State | Zustand + React Query | Lightweight, no Redux boilerplate |
| 011 | UI | shadcn/ui + Tailwind | Copy-paste ownership, full dark theme |
| 012 | Containers | Docker Compose → K8s | Local free, prod portable |
| 013 | CI/CD | GitHub Actions | PR tests + image build |
| 014 | Monitoring | Prometheus + Grafana + Sentry | Metrics, logs, errors |

---

## API Reference

All endpoints except `/health` and `/ready` require the `X-API-Key` header.  
Set your key in `.env` → `API_KEY=...`

### Vessels

```
GET /api/v1/vessels/
    ?limit=500               Latest position for every tracked vessel (DISTINCT ON query)

GET /api/v1/vessels/{mmsi}
    ?track_hours=24          Latest position + track history for one vessel
```

### Flights

```
GET /api/v1/flights/
    ?limit=500
    &airborne_only=false     Latest state vector for every tracked aircraft

GET /api/v1/flights/{icao24}  Latest state vector for one aircraft
```

### Routes *(Phase 2)*

```
GET /api/v1/routes/risk
    ?origin_lat=&origin_lon=&dest_lat=&dest_lon=   Route risk score (ML model)
```

### System

```
GET /health          Liveness probe
GET /ready           Readiness probe
GET /api/v1/health/db   PostgreSQL + TimescaleDB connectivity check
```

### WebSocket

```
WS /ws/live          Streams real-time vessel + flight positions as JSON

Send to filter:
  {"type": "vessel"}    receive vessel updates only
  {"type": "flight"}    receive flight updates only
  {"type": "all"}       receive everything (default)

Message shape:
  vessel: { type, mmsi, vessel_name, vessel_type, lat, lon, speed, heading, ts }
  flight: { type, icao24, callsign, lat, lon, altitude, heading, velocity, ts }
```

---

## Data Sources (All Free)

| Type | Source | Notes |
|---|---|---|
| Vessel AIS | AISstream.io | Free API key at [aisstream.io](https://aisstream.io) — no hardware. Set `AISSTREAM_API_KEY`; falls back to 10 mock vessels on major shipping lanes |
| Flight tracking | OpenSky Network | No key needed, polls every 60s |
| Weather | Open-Meteo | No key needed, 10 shipping lane waypoints |
| Geopolitical events | GDELT Project | Updates every 15 min globally |
| Armed conflict data | ACLED API | Set `ACLED_API_KEY` |
| News signals | NewsAPI | Set `NEWSAPI_KEY`, 100 req/day free |

Ingestion schedule:

| Job | Mechanism | Interval |
|---|---|---|
| Vessel AIS | AISstream WebSocket (persistent) | Continuous streaming |
| `ingest_flights` | ARQ cron | Every minute |
| `ingest_weather` | ARQ cron | Every hour |
| `ingest_osint` | ARQ cron | Every 15 minutes |

---

## Environment Variables

Copy `.env.example` to `.env` and fill in any keys you have:

```bash
cp .env.example .env
```

| Variable | Required | Default | Description |
|---|---|---|---|
| `API_KEY` | ✅ | `changeme-...` | Protects all API endpoints |
| `DATABASE_URL` | auto | set by compose | asyncpg connection string |
| `REDIS_URL` | auto | set by compose | Redis connection string |
| `KAFKA_BOOTSTRAP_SERVERS` | auto | set by compose | Redpanda broker address |
| `AISSTREAM_API_KEY` | optional | — | Real vessel AIS data via WebSocket ([aisstream.io](https://aisstream.io)) — mock used if blank |
| `NEWSAPI_KEY` | optional | — | News signal enrichment |
| `ACLED_API_KEY` | optional | — | Armed conflict data |

---

## Development

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) 4.x+
- [uv](https://docs.astral.sh/uv/) (only for running tests locally without Docker)

### First time setup

```bash
# Install Python deps into backend/.venv for IDE support and local test runs
make install

# Start the full stack
make up
```

### Running tests

```bash
make test          # unit tests — fast, no Docker needed
make test-cov      # with coverage report
make test-integration   # requires infra running (make infra first)
```

### Project layout

```
project-voyage/
├── backend/
│   ├── app/
│   │   ├── api/v1/endpoints/   # REST route handlers
│   │   ├── core/               # config, database, redis, security, logging
│   │   ├── models/             # SQLAlchemy ORM models (TimescaleDB hypertables)
│   │   ├── schemas/            # Pydantic v2 request/response models
│   │   ├── services/           # DB query logic (vessel_service, flight_service)
│   │   └── workers/            # ARQ background jobs + cron schedule
│   ├── ingestion/
│   │   ├── ais/                # AISstream.io WebSocket vessel worker
│   │   ├── flights/            # OpenSky flight worker
│   │   ├── weather/            # Open-Meteo weather worker
│   │   ├── osint/              # GDELT event worker
│   │   └── consumers/          # Kafka → TimescaleDB writers
│   ├── migrations/             # Alembic migration files
│   └── tests/
│       ├── unit/               # Fast tests, no DB or network
│       └── integration/        # Tests against live services
├── frontend/
│   └── src/
│       ├── app/                # Next.js 14 App Router pages
│       ├── components/         # deck.gl map, data panels, shadcn/ui
│       ├── hooks/              # useWebSocket, useVessels
│       └── stores/             # Zustand state stores
├── infra/
│   ├── docker/                 # docker-compose.yml, Dockerfiles, entrypoints
│   ├── k8s/                    # Kubernetes manifests (base + overlays)
│   └── terraform/              # AWS Fargate (demo) + EKS (prod) modules
└── .github/workflows/          # CI: lint → test → build → deploy
```

---

## Phase Status

| Phase | Description | Status |
|---|---|---|
| **0** | Repo scaffold, Docker Compose, CI/CD, DB migrations | ✅ Complete |
| **1** | Backend API + real data ingestion (AIS, flights, weather, OSINT) | ✅ Complete |
| **2** | ML microservice — route risk, ETA forecasting, anomaly detection | 🔲 Next |
| **3** | Frontend — deck.gl map, live vessel/flight dots, risk overlays | 🔲 Planned |
| **4** | Testing hardening, tech debt, performance tuning | 🔲 Planned |
| **5** | AI intelligence layer — LLM route explanations, natural language alerts | 🔲 Planned |

---

## Cloud Deployment

```bash
# Spin up a demo environment on AWS ECS Fargate (~$5–15 for a session)
cd infra/terraform/aws
terraform init && terraform apply -var-file=fargate.tfvars

# Tear down after the demo
terraform destroy -var-file=fargate.tfvars
```

Production uses EKS (AWS) or GKE (GCP) — same Docker images, same Helm charts.

---

## Tech Stack

```
Backend:    Python 3.12 · uv · FastAPI · SQLAlchemy 2 · Alembic · Pydantic v2 · ARQ
Database:   PostgreSQL 16 · TimescaleDB · PostGIS
Streaming:  Redpanda (Kafka API)
Cache:      Redis 7
ML:         scikit-learn · XGBoost · Prophet · Polars · MLflow · ONNX
Frontend:   Next.js 14 · TypeScript · Tailwind · shadcn/ui · deck.gl · Zustand · React Query
Infra:      Docker Compose · Kubernetes · Helm · Terraform (AWS + GCP)
CI/CD:      GitHub Actions
Monitoring: Prometheus · Grafana · Sentry · Loki
```
