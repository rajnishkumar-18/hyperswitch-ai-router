# ⚡ Hyperswitch AI — Real-Time Adaptive Smart Payment Router

[![Live Chaos Console](https://img.shields.io/badge/Live%20Chaos%20Console-Streamlit-FF4B4B?style=for-the-badge&logo=streamlit)](https://hyperswitch-ai-router-ekv6bfnbjmkwfnryzjxekr.streamlit.app)
[![Live API Docs](https://img.shields.io/badge/Live%20API%20Docs-Render%20Docker-46E3B7?style=for-the-badge&logo=render)](https://hyperswitch-ai-router.onrender.com/docs)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Async-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![ONNX Runtime](https://img.shields.io/badge/ONNX%20Runtime-Sub--ms%20Inference-005CED?style=for-the-badge&logo=onnx&logoColor=white)](https://onnxruntime.ai/)
[![Upstash Redis](https://img.shields.io/badge/Redis-Atomic%20Lua-DC382D?style=for-the-badge&logo=redis&logoColor=white)](https://upstash.com/)

A production-grade, **Juspay / Hyperswitch-compatible payment orchestration engine** that dynamically routes transactions across payment gateways in real time using **LinUCB Contextual Multi-Armed Bandits**, **ONNX Runtime inference**, **atomic Redis Lua state machines**, and a **self-healing 30-second circuit breaker**.

Built to protect merchant **GMV (Gross Merchandise Value)** during sudden bank/gateway outages while simultaneously optimizing **MDR (Merchant Discount Rate)** costs—strictly within a **sub-10 ms** routing SLA.

---

## 🧪 Live Chaos Testing Playbook (Try It Yourself)

Open the [Live Chaos Console](https://hyperswitch-ai-router-ekv6bfnbjmkwfnryzjxekr.streamlit.app) and run these 4 real-world scenarios from the left sidebar:

1. **Steady-State Baseline:** Click **Start / Pause Live Traffic** (or **Send 20 Transactions Now**) to observe sub-millisecond decision latency and MDR-optimized routing across healthy gateways.
2. **Flash Bank Outage (`Crash HDFC Direct (85% Failure)`):** Watch the Static Rule Router's success rate plummet while the AI Bandit Router trips the circuit breaker to `OPEN`, shifts volume to healthy gateways, and drives up **Saved GMV (Protected Revenue)**.
3. **Multi-Gateway Degradation (`Crash Razorpay (80% Failure)` + `Add 4s Timeout on PayU`):** Verify how latency penalties and failure detection dynamically rebalance traffic across remaining healthy rails.
4. **Recovery & Cold-Start Test (`Recover All Gateways` + `Test Cold-Start Guardrail`):** Confirm that healed gateways transition cleanly back to `CLOSED` after cooldown, while newly onboarded processors remain protected under the **5% Cold-Start Cap**.
---

## 🚀 Live Deployment Links

| Component | Live URL | What Opens / Purpose |
| :--- | :--- | :--- |
| **Live Chaos Console (UI)** | [`hyperswitch-ai-router.streamlit.app`](https://hyperswitch-ai-router-ekv6bfnbjmkwfnryzjxekr.streamlit.app) | Interactive Streamlit dashboard — live SR vs. Static Router chart, Saved GMV, Net MDR Savings, and real-time outage/cold-start controls |
| **Interactive API Docs (Swagger UI)** | [`hyperswitch-ai-router.onrender.com/docs`](https://hyperswitch-ai-router.onrender.com/docs) | Interactive OpenAPI UI (`GET` / `POST` panels with **Try it out**) to test routing, feedback, gateway registration, and chaos injection directly in the browser |
| **Backend Health Check (JSON)** | [`hyperswitch-ai-router.onrender.com/health`](https://hyperswitch-ai-router.onrender.com/health) | Live JSON probe verifying Upstash Redis Lua mode and ONNX Runtime session (`{"status":"ok","redis_mode":"upstash_lua","onnx_loaded":"True"}`) |
| **Service Root Status (JSON)** | [`hyperswitch-ai-router.onrender.com`](https://hyperswitch-ai-router.onrender.com) | Live service metadata JSON (`{"service":"Hyperswitch AI Adaptive Payment Router","status":"live","health":"/health","docs":"/docs"}`) |

> **Reviewer Note:** The Dockerized FastAPI backend runs on Render's free tier (auto-sleeps after 15 minutes of inactivity). If the dashboard shows an initial cold delay, open [`/health`](https://hyperswitch-ai-router.onrender.com/health) once (~45 s wake-up) to confirm `upstash_lua` and `onnx_loaded: "True"` before running live traffic.
---

## 🎯 Why This Matters: Static Rules vs. Adaptive AI Routing

Static rule-based routers (e.g., *"Send 70% of HDFC Visa cards to HDFC Direct"*) bleed revenue during silent issuer degradations or flash bank downtimes until an ops engineer manually intervenes.

| Production Payment Challenge | Hyperswitch AI Router Solution |
| :--- | :--- |
| **Sudden Gateway Downtime** | **30-Second Self-Healing Circuit Breaker** trips `OPEN` on failure spikes, reroutes traffic to healthy processors, and probes recovery in `HALF-OPEN`. |
| **Race Conditions at High QPS** | **Atomic Redis Lua Scripts** update rolling success windows and circuit-breaker states in a single server-side atomic operation on Upstash Redis. |
| **Strict Latency Budget (<10 ms)** | **ONNX Runtime** runs ML probability scoring in **~0.36–0.63 ms avg**, eliminating PyTorch/Scikit-learn runtime overhead in the hot path. |
| **Unseen / Rare Card BINs** | **3-Tier Card BIN Fallback Hierarchy** smoothly degrades from exact 6-digit BIN → Issuer/Network tier → Global prior. |
| **Onboarding New Gateways Safely** | **5% Cold-Start Exploration Cap** caps traffic routed to newly onboarded gateways until statistical confidence stabilizes. |
| **Success Rate vs. MDR Cost** | **Cost-Aware Reward Function** balances authorization probability against processor MDR fees to maximize net retained revenue. |

---

## 💼 Business Impact & FinTech Unit Economics

In high-volume payment orchestration (e.g., Juspay / Hyperswitch powering Tier-1 merchants), routing intelligence is a direct **revenue and margin lever**, not just an engineering optimization:

* **Direct GMV Protection During Flash Outages:** For a merchant processing **₹1,000 Cr/month** in GMV, preventing even a **0.5%–1.0% success rate drop** during silent bank or gateway degradations protects **₹5 Cr – ₹10 Cr in monthly revenue**—without waiting for manual ops intervention.
* **Net Margin Expansion via Cost-Aware Routing:** Optimizing authorization probability alongside processor MDR fees directly lowers payment processing overhead. Saving just **10 bps (0.10%) in blended MDR** on ₹1,000 Cr monthly volume yields **₹1 Cr/month in direct bottom-line savings**.
* **Faster Enterprise Deal Conversion (Zero-Risk Pilots):** Running the router in **Shadow Mode** lets orchestration platforms log AI decisions alongside existing static rules and present counterfactual proof (*"X Crores saved during last week's issuer outage"*) before switching live checkout traffic—shortening enterprise sales cycles.
* **Lower Cloud & Ops Overhead (Higher SaaS Margins):** Sub-millisecond **ONNX Runtime** inference supports dense multi-tenant workloads on minimal compute, while the **30-second self-healing circuit breaker** eliminates 24×7 manual traffic-shifting during peak sale events.
* **Higher Volume-Based Revenue & Retention:** Protecting successful transaction counts increases per-transaction processing volume while creating high switching costs for enterprise merchants.

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    Client["Checkout / Chaos Simulator"] -->|POST /v1/route| API["FastAPI Router\n(Docker on Render)"]
    API --> ONNX["ONNX Runtime Scorer\n(<1 ms Inference)"]
    API --> LinUCB["LinUCB Contextual Bandit\n+ 3-Tier BIN Fallback\n+ 5% Cold-Start Cap"]
    API <-->|Atomic Lua Scripts| Redis[("Upstash Redis\nRolling SR & 30s Circuit Breaker")]
    API -->|Optimal Gateway| Client
    Client -->|POST /v1/feedback| API
    API -->|Async Audit & Telemetry| PG[("Neon PostgreSQL\nasyncpg")]
```

---

## 🔄 Detailed End-to-End Transaction Workflow

Every transaction goes through two decoupled paths: a **synchronous sub-millisecond routing hot path** (`/v1/route`) and an **asynchronous self-healing feedback loop** (`/v1/feedback`).

```mermaid
sequenceDiagram
    autonumber
    participant C as Checkout / Simulator
    participant API as FastAPI Router
    participant R as Upstash Redis (Lua)
    participant ML as ONNX + LinUCB Engine
    participant DB as Neon PostgreSQL

    C->>API: POST /v1/route (amount, card_bin, network, issuer, method)
    API->>R: Fetch active gateways, rolling SR & circuit states
    R-->>API: Healthy candidates (OPEN circuits excluded)
    API->>ML: Run 3-Tier BIN Fallback + ONNX prior + LinUCB UCB score
    ML->>ML: Apply MDR cost penalty & 5% Cold-Start guardrail
    ML-->>API: Ranked gateway selection + decision latency
    API-->>C: Return selected gateway (e.g., razorpay / payu / hdfc_direct)

    Note over C: Payment attempted at selected gateway

    C->>API: POST /v1/feedback (gateway, status, latency_ms, amount)
    API->>R: Execute Atomic Lua Script (update rolling window & check failure threshold)
    alt Failure spike exceeds threshold
        R-->>R: Trip Circuit Breaker -> OPEN (30s TTL)
    end
    API->>ML: Online LinUCB weight update (A_inv, b matrices)
    API--)DB: Async persist transaction audit & telemetry (asyncpg)
    API-->>C: 200 OK (updated metrics)
```

### Phase 1: Hot Path Routing (`POST /v1/route`)
1. **Context Ingestion:** Validates incoming transaction payload (`amount`, `card_bin`, `card_network`, `issuer_bank`, `payment_method`) using Pydantic v2 schemas.
2. **Circuit Breaker Filtering:** Queries Upstash Redis for each gateway's live circuit state. Any gateway in `OPEN` state is immediately excluded from the candidate pool so failing banks receive zero traffic.
3. **3-Tier Card BIN Fallback:** Resolves historical conversion features hierarchically to prevent cold-start degradation:
   * **Tier 1:** Exact 6-digit Card BIN + Gateway statistics
   * **Tier 2:** Card Network + Issuer Bank fallback prior
   * **Tier 3:** Global Payment Method baseline
4. **Sub-Millisecond ONNX Scoring:** Passes the contextual feature vector into the pre-loaded `onnxruntime.InferenceSession` to compute base authorization probabilities without Python ML framework overhead.
5. **LinUCB Exploration + MDR Cost Optimization:** Combines the ONNX probability prior with LinUCB's upper confidence bound (`exploitation + α * exploration_uncertainty`) minus an MDR fee penalty—maximizing **Expected Net Revenue** rather than raw success rate alone.
6. **5% Cold-Start Guardrail:** If a newly added gateway has insufficient sample volume, its traffic allocation is strictly capped at **5%** so exploration never risks merchant GMV.

### Phase 2: Self-Healing Feedback Loop (`POST /v1/feedback`)
1. **Atomic State Update via Redis Lua:** Executes a single Redis Lua script to increment rolling success/failure counters and evaluate circuit health atomically—eliminating race conditions across concurrent workers.
2. **30-Second Circuit Breaker State Machine:** Automatically isolates degraded gateways and safely probes them after cooldown:

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: Rolling failure rate breaches threshold\n(Instant isolation for 30s TTL)
    OPEN --> HALF_OPEN: 30-second cooldown expires\n(Allow controlled probe traffic)
    HALF_OPEN --> CLOSED: Probe transactions succeed\n(Full traffic restored)
    HALF_OPEN --> OPEN: Probe fails\n(Re-trip 30s isolation)
```

3. **Online Bandit Learning:** Updates the LinUCB ridge regression parameters with the realized reward (authorization outcome adjusted by latency and MDR cost), allowing the router to adapt continuously without offline retraining delays.
4. **Non-Blocking Persistence:** Writes full decision logs, gateway outcomes, and latency telemetry asynchronously to **Neon PostgreSQL** via `asyncpg` without blocking the API response.

---

## 🧪 Live Chaos Testing Playbook (Try It Yourself)

Open the [Live Chaos Console](https://hyperswitch-ai-router-ekv6bfnbjmkwfnryzjxekr.streamlit.app) and run these 4 real-world scenarios from the left sidebar:

1. **Steady-State Baseline:** Click **Start / Pause Live Traffic** (or **Send 20 Transactions Now**) to observe sub-millisecond decision latency and MDR-optimized routing across healthy gateways.
2. **Flash Bank Outage (`Crash HDFC Direct (85% Failure)`):** Watch the Static Rule Router's success rate plummet while the AI Bandit Router trips the circuit breaker to `OPEN`, shifts volume to healthy gateways, and drives up **Saved GMV (Protected Revenue)**.
3. **Multi-Gateway Degradation (`Crash Razorpay (80% Failure)` + `Add 4s Timeout on PayU`):** Verify how latency penalties and failure detection dynamically rebalance traffic across remaining healthy rails.
4. **Recovery & Cold-Start Test (`Recover All Gateways` + `Test Cold-Start Guardrail`):** Confirm that healed gateways transition cleanly back to `CLOSED` after cooldown, while newly onboarded processors remain protected under the **5% Cold-Start Cap**.

---

## 📊 Verified Performance & Benchmarks

### 1. Local Stress Testing (Locust Load Test)
Benchmarked against the FastAPI + ONNX routing hot path (`load_tests/`):

| Metric | Measured Result |
| :--- | :--- |
| **Throughput** | **1,080 – 1,291 RPS** |
| **Median Latency (p50)** | **6 ms** |
| **Tail Latency (p99)** | **35 ms** |
| **Error Rate** | **0.00% Failures** |

### 2. Live Cloud Telemetry (Render + Upstash Redis + Streamlit)
* **Average Decision Latency:** `0.36 – 0.63 ms` (Target: `< 10 ms`)
* **Redis Execution Mode:** `upstash_lua` (TLS `rediss://` atomic Lua scripting)
* **Real-Time Revenue Telemetry:** Tracks Rolling SR delta vs. Static Router, Protected GMV (₹), and Net MDR Savings (₹)

---

## 🔌 Core API Endpoints

All endpoints below can be tested live via the [Interactive Swagger UI (`/docs`)](https://hyperswitch-ai-router.onrender.com/docs):

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Returns live service metadata and quick links to `/health` and `/docs` |
| `GET` | `/health` | Verifies live `upstash_lua` Redis mode and loaded ONNX Runtime session |
| `POST` | `/v1/route` | Accepts transaction context and returns the optimal gateway, fallback list, routing strategy, predicted SR, MDR rate, and sub-ms decision latency |
| `POST` | `/v1/feedback` | Ingests payment outcome (`is_success`, latency, error code), updates LinUCB weights & circuit breaker, and logs asynchronously to Upstash Redis Lua + Neon PostgreSQL |
| `POST` | `/v1/gateways/register` | Dynamically registers a new payment gateway under the **5% cold-start exploration cap** (until 50 transactions) |
| `POST` | `/v1/chaos/inject` | Injects custom real-time `failure_rate` and `extra_latency_ms` on any gateway to test self-healing failover |
| `POST` | `/v1/chaos/reset` | Clears all active chaos rules and restores all gateways to normal operation |
| `GET` | `/v1/metrics` | Returns live per-gateway MDR, total transactions, lifetime SR, cold-start flag, circuit breaker health, and active chaos rules |

**Verified Live `/health` Response:**
```json
{
  "status": "ok",
  "redis_mode": "upstash_lua",
  "onnx_loaded": "True"
}
```

---

## 📂 Repository Structure

```text
hyperswitch-ai-router/
├── assets/
│   └── chaos-console.png   # Live Chaos Console preview screenshot
├── backend/
│   ├── app/                # FastAPI routes, LinUCB bandit engine, Redis Lua scripts, Neon DB logger
│   ├── models/             # Exported ONNX model artifacts for sub-millisecond inference
│   ├── Dockerfile          # Production Python 3.11-slim container (port 7860)
│   └── requirements.txt    # Backend dependencies (FastAPI, Uvicorn, ONNX Runtime, Redis, asyncpg)
├── simulator/
│   └── dashboard.py        # Streamlit Live Chaos Console (traffic generator, outage & cold-start triggers)
├── load_tests/             # Locust stress-testing suite for throughput & p99 latency benchmarking
├── .gitignore              # Excludes .env secrets and local virtual environments
└── README.md
```

---

## 🛠️ Run Locally

### 1. Clone & Configure Environment
```bash
git clone [https://github.com/rajnishkumar-18/hyperswitch-ai-router.git](https://github.com/rajnishkumar-18/hyperswitch-ai-router.git)
cd hyperswitch-ai-router
```

Create a `.env` file in the root (or `backend/`) directory:
```env
REDIS_URL=rediss://default:<your-upstash-password>@<your-upstash-host>:6379
DATABASE_URL=postgresql://<user>:<password>@<your-neon-host>/neondb?sslmode=require
```

### 2. Start Backend (Uvicorn or Docker)
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 3. Launch Live Chaos Console
```bash
cd simulator
streamlit run dashboard.py
```

---

## 👨‍💻 Author

**Rajnish Kumar**  
*AI / ML & Backend Engineer — FinTech, Agentic AI & Real-Time Systems*  
[GitHub](https://github.com/rajnishkumar-18)
