# Hyperswitch Adaptive Smart Payment Router

A sub-10ms AI payment routing sidecar designed to align with Juspay's open-source **Hyperswitch** routing contract. Combines **Contextual Multi-Armed Bandits (LinUCB)**, **ONNX Runtime** inference, **30-second Micro-Outage Circuit Breaking with Canary Recovery**, and **MDR Cost Optimization**.

- **Live Chaos Simulator:** PASTE_STREAMLIT_URL_HERE
- **Live Routing API (Swagger):** PASTE_HF_SPACE_URL_HERE/docs

## Architecture Flow

```text
Client / Hyperswitch Rust Core
   └── POST /v1/route (15ms Fail-Open Timeout)
         └── FastAPI + C++ ONNX Runtime Sidecar
               ├── Read Path: Local RAM Cache (500ms background sync) -> Sub-10ms decision
               └── Write Path: FastAPI BackgroundTasks
                     ├── Upstash Redis (Atomic Lua Script -> Zero Race Conditions)
                     └── Neon PostgreSQL (Async Transaction & GMV Audit Log)