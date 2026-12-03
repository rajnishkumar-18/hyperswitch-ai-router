# Rautiq — Autonomous AI Payment Router (`v2.4.0`)

**Rautiq** is a next-generation, self-healing, predictive payment orchestration engine built to maximize authorization rates, slash MDR & FX fees, and enforce a Zero-PAN PCI-DSS security boundary across fiat, AI microtransaction, and regulated stablecoin rails.

---

## Core Innovations

1. **Predictive Pre-Failure Radar (`predictive_radar.py`)**
   - Tracks dual-timescale EWMA latency creep (detecting +50ms degradation before the first transaction fails), timeout micro-signals (`504`, `U30`, `Z9`), and issuer bank maintenance windows at `(gateway, payment_method, issuer_bank)` granularity.
   - Includes a **High-Value GMV Shield** that routes large orders away from degrading acquirers while sending 5% low-value canary probes to detect recovery.

2. **Contextual Bandits + ONNX Success Priors (`bandit_engine.py`)**
   - Live-switchable **Contextual Linear Thompson Sampling** and **LinUCB** policies optimizing a net-margin reward function balancing authorization probability, MDR fees, latency penalties, and predictive failure risk.
   - Features a **5% Capped Thompson Sampling Cold-Start Guardrail** for newly onboarded gateways and hierarchical Card BIN fallback tables.

3. **Autonomous Self-Healing Cascade & Zero-PAN Vault (`cascade_engine.py`, `vault_proxy.py`, `security.py`)**
   - **Pure ASGI Zero-PAN Guardrail:** Blocks raw card numbers (Luhn-validated PANs) and CVVs at the network boundary (`400 PCI_DSS_VIOLATION`).
   - **Hard vs. Soft Decline Split:** Immediately halts on hard declines (`INSUFFICIENT_FUNDS`, `INVALID_PIN`) to protect merchant fraud scores; silently rewrites payloads and cascades across backup acquirers with idempotency protection on soft declines (`504`, `ISSUER_TIMEOUT`).
   - Includes live **Stripe** and **Razorpay** Test Mode connectors alongside Basis Theory / Evervault outbound tokenization proxy support.

4. **LLM Merchant Co-Pilot & Sub-0.1ms Policy Store (`copilot_agent.py`)**
   - Control-plane FinOps agent powered by **Gemini 2.5 Flash** (with deterministic fallback) that diagnoses conversion drops in plain English and compiles natural-language rules into deterministic sub-0.1ms hot-path guardrails upon merchant approval.

5. **Next-Gen Commerce Rails (`nextgen_rails.py`)**
   - **AI-to-AI Microtransactions (`ai_micro_rail`):** Routes sub-Rs 50 autonomous agent API/compute payments onto a 0.15% flat metered batch rail, eliminating fixed card gateway fees.
   - **Hybrid Fiat vs. Regulated USDC (`usdc_rail`):** Compares cross-border card + FX spread markups against regulated 0.40% T+0 USDC L2 settlement in real time.

6. **Enterprise Rust Hot-Path Sidecar & RBI Mumbai Production Stack (`rust-router/`, `deploy/`)**
   - Standalone `axum` + `tokio` Rust hot-path router delivering sub-millisecond decision latency, paired with Redpanda/Kafka event streaming and `ap-south-1` (Mumbai) Kubernetes manifests.

---

## Repository Structure

```text
rautiq-router/
├── backend/app/
│   ├── main.py              # FastAPI v2.4 control & routing API
│   ├── security.py          # Pure ASGI Zero-PAN PCI-DSS guardrail
│   ├── predictive_radar.py  # EWMA latency-creep & bank maintenance detector
│   ├── bandit_engine.py     # Contextual Thompson Sampling + LinUCB + GMV Shield
│   ├── cascade_engine.py    # Idempotent hard/soft decline self-healing cascade
│   ├── vault_proxy.py       # Basis Theory / Evervault tokenization proxy
│   ├── connectors.py        # Live Stripe & Razorpay Test Mode connectors
│   ├── copilot_agent.py     # Gemini FinOps Co-Pilot & sub-0.1ms policy compiler
│   ├── nextgen_rails.py     # AI microtransaction & Fiat/USDC cross-border engine
│   ├── circuit_breaker.py   # 30s sliding-window circuit breaker + canary probes
│   ├── onnx_scorer.py       # ONNX Runtime authorization probability scorer
│   └── db.py                # Upstash Redis Lua + Neon PostgreSQL persistence
├── rust-router/             # Sub-millisecond Rust (Axum) hot-path sidecar
├── simulator/dashboard.py   # 4-Tab Streamlit Command Center & Chaos Console
├── deploy/                  # Docker Compose + Mumbai (ap-south-1) K8s manifests
└── scripts/                 # Concurrent p50/p95/p99 latency benchmark tool

© 2026 Rajnish Kumar. All Rights Reserved — Open for Portfolio & Technical Evaluation Only.
