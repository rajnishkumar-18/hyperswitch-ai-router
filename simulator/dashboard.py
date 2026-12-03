import os
import random
import time
import uuid

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

st.set_page_config(page_title="Rautiq — Autonomous AI Payment Router", layout="wide")


def get_api_url() -> str:
    try:
        if "API_URL" in st.secrets:
            return str(st.secrets["API_URL"]).rstrip("/")
    except Exception:
        pass
    return os.getenv("API_URL", "https://hyperswitch-ai-router.onrender.com").rstrip("/")


API_URL = get_api_url()

if "history" not in st.session_state:
    st.session_state.history = []
if "saved_gmv" not in st.session_state:
    st.session_state.saved_gmv = 0.0
if "saved_mdr" not in st.session_state:
    st.session_state.saved_mdr = 0.0
if "streaming" not in st.session_state:
    st.session_state.streaming = False

BASE_SR = {"razorpay": 0.94, "payu": 0.93, "cashfree": 0.92, "hdfc_direct": 0.96}
MDR_MAP = {"razorpay": 0.0200, "payu": 0.0185, "cashfree": 0.0175, "hdfc_direct": 0.0120}


def simulate_gateway_exec(gw: str, chaos_rules: dict):
    rule = chaos_rules.get(gw, {"failure_rate": 0.0, "extra_latency_ms": 0.0})
    base_sr = BASE_SR.get(gw, 0.93)
    effective_sr = max(0.05, base_sr * (1.0 - rule["failure_rate"]))
    is_ok = random.random() < effective_sr
    lat = random.uniform(120, 240) + rule["extra_latency_ms"]
    err = None if is_ok else ("GATEWAY_TIMEOUT" if lat > 2500 else random.choice(["U30", "Z9", "ISSUER_DOWN"]))
    return is_ok, lat, err


def send_batch(n: int = 8):
    metrics_resp = requests.get(f"{API_URL}/v1/metrics", timeout=10).json()
    chaos_rules = {g: d["chaos"] for g, d in metrics_resp["gateways"].items()}

    for _ in range(n):
        ctx = {
            "transaction_id": f"txn_{uuid.uuid4().hex[:8]}",
            "amount": round(random.uniform(250, 9500), 2),
            "payment_method": random.choice(["UPI", "UPI", "CARD"]),
            "issuer_bank": random.choice(["HDFC", "SBI", "ICICI", "AXIS"]),
            "card_bin": random.choice(["411111", "520012", "607482", None]),
            "card_network": random.choice(["VISA", "MASTERCARD", "RUPAY"]),
            "hour_of_day": random.choice([14, 20, 21]),
        }
        route_res = requests.post(f"{API_URL}/v1/route", json=ctx, timeout=10).json()
        ai_gw = route_res["selected_gateway"]
        ai_ok, ai_lat, ai_err = simulate_gateway_exec(ai_gw, chaos_rules)

        static_gw = "hdfc_direct" if ctx["issuer_bank"] == "HDFC" else "razorpay"
        static_ok, _, _ = simulate_gateway_exec(static_gw, chaos_rules)

        requests.post(
            f"{API_URL}/v1/feedback",
            json={
                "transaction_id": ctx["transaction_id"],
                "gateway": ai_gw,
                "context": ctx,
                "is_success": ai_ok,
                "gateway_latency_ms": ai_lat,
                "error_code": ai_err,
            },
            timeout=10,
        )

        if ai_ok and not static_ok:
            st.session_state.saved_gmv += ctx["amount"]
        if ai_ok and static_ok:
            mdr_diff = (MDR_MAP.get(static_gw, 0.02) - route_res["mdr_rate"]) * ctx["amount"]
            st.session_state.saved_mdr += mdr_diff

        st.session_state.history.append({
            "tick": len(st.session_state.history) + 1,
            "txn_id": ctx["transaction_id"],
            "amount": ctx["amount"],
            "ai_ok": int(ai_ok),
            "static_ok": int(static_ok),
            "gateway": ai_gw,
            "strategy": route_res["routing_strategy"],
            "risk": route_res.get("pre_failure_risk", 0.0),
            "reason": route_res.get("decision_reason", ""),
            "latency_ms": route_res["decision_latency_ms"],
        })
    st.session_state.history = st.session_state.history[-300:]


st.title("Rautiq — Autonomous AI Payment Router")
st.caption(f"Predictive Pre-Failure Radar + Contextual Thompson Sampling | Zero-PAN PCI Active | Backend: {API_URL}")

with st.sidebar:
    st.header("Rautiq Traffic & Policy")
    if st.button("Start / Pause Live Traffic", type="primary", use_container_width=True):
        st.session_state.streaming = not st.session_state.streaming
    if st.button("Send 20 Transactions Now", use_container_width=True):
        send_batch(20)

    policy_choice = st.radio(
        "Active Bandit Algorithm",
        ["THOMPSON_SAMPLING", "LINUCB"],
        horizontal=True,
    )
    if st.button("Apply Bandit Policy", use_container_width=True):
        requests.post(f"{API_URL}/v1/policy/mode", json={"policy_mode": policy_choice}, timeout=10)
        st.success(f"Switched to {policy_choice}")

    st.divider()
    st.subheader("Predictive Pre-Failure Tests")
    if st.button("Inject HDFC Latency Creep (+380ms, 0% Fail)", use_container_width=True):
        requests.post(
            f"{API_URL}/v1/chaos/inject",
            json={"gateway": "hdfc_direct", "failure_rate": 0.0, "extra_latency_ms": 380},
        )
    if st.button("Trigger HDFC Maintenance Window", use_container_width=True):
        requests.post(
            f"{API_URL}/v1/radar/maintenance",
            json={"issuer_bank": "HDFC", "start_hour": 2, "end_hour": 3, "force_active": True},
        )

    st.divider()
    st.subheader("Hard Outage Chaos Tests")
    if st.button("Crash HDFC Direct (85% Failure)", use_container_width=True):
        requests.post(
            f"{API_URL}/v1/chaos/inject",
            json={"gateway": "hdfc_direct", "failure_rate": 0.85, "extra_latency_ms": 400},
        )
    if st.button("Crash Razorpay (80% Failure)", use_container_width=True):
        requests.post(
            f"{API_URL}/v1/chaos/inject",
            json={"gateway": "razorpay", "failure_rate": 0.80, "extra_latency_ms": 500},
        )
    if st.button("Add 4s Timeout on PayU", use_container_width=True):
        requests.post(
            f"{API_URL}/v1/chaos/inject",
            json={"gateway": "payu", "failure_rate": 0.20, "extra_latency_ms": 4200},
        )
    if st.button("Recover All Gateways & Clear Radar", use_container_width=True):
        requests.post(f"{API_URL}/v1/chaos/reset")

    st.divider()
    st.subheader("Test Cold-Start Guardrail")
    if st.button("Add New Gateway (paytm_pg @ 1.4% MDR)", use_container_width=True):
        requests.post(
            f"{API_URL}/v1/gateways/register",
            json={"gateway_name": "paytm_pg", "mdr_rate": 0.014},
        )
        BASE_SR["paytm_pg"] = 0.95
        MDR_MAP["paytm_pg"] = 0.014

df = pd.DataFrame(st.session_state.history)
c1, c2, c3, c4 = st.columns(4)
ai_sr = df["ai_ok"].tail(40).mean() * 100 if len(df) else 100.0
st_sr = df["static_ok"].tail(40).mean() * 100 if len(df) else 100.0
avg_lat = df["latency_ms"].tail(40).mean() if len(df) else 0.0

c1.metric("Rautiq Rolling SR", f"{ai_sr:.1f}%", f"{ai_sr - st_sr:+.1f}% vs Static")
c2.metric("Saved GMV (Protected Revenue)", f"Rs {st.session_state.saved_gmv:,.0f}")
c3.metric("Net MDR Savings", f"Rs {st.session_state.saved_mdr:,.0f}")
c4.metric("Avg Decision Latency", f"{avg_lat:.2f} ms", "Target: under 10 ms")

if len(df) >= 5:
    df["ai_rolling_sr"] = df["ai_ok"].rolling(20, min_periods=1).mean() * 100
    df["static_rolling_sr"] = df["static_ok"].rolling(20, min_periods=1).mean() * 100

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["tick"],
            y=df["ai_rolling_sr"],
            name="Rautiq Predictive AI Router",
            line=dict(color="#00C853", width=3),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["tick"],
            y=df["static_rolling_sr"],
            name="Static Rule Router",
            line=dict(color="#FF5252", width=2, dash="dash"),
        )
    )
    fig.update_layout(
        height=350,
        yaxis_title="Success Rate (%)",
        yaxis_range=[30, 102],
        xaxis_title="Transaction Stream",
    )
    st.plotly_chart(fig, use_container_width=True)

try:
    metrics_payload = requests.get(f"{API_URL}/v1/metrics", timeout=10).json()
    metrics = metrics_payload["gateways"]
    active_pol = metrics_payload.get("active_policy", "LINUCB")

    rows = []
    for gw, info in metrics.items():
        radar = info.get("predictive_radar", {})
        rows.append({
            "Gateway": gw,
            "Radar Status": radar.get("radar_status", "HEALTHY"),
            "Pre-Failure Risk": f"{radar.get('pre_failure_risk', 0.0):.2f}",
            "EWMA Latency": f"{radar.get('ewma_latency_ms', 200.0):.0f} ms (+{radar.get('latency_creep_ms', 0.0):.0f}ms)",
            "Circuit State": info["circuit"]["state"],
            "30s Window SR": f"{info['circuit']['window_sr_30s'] * 100:.1f}%",
            "Total Txns": info["total_txns"],
            "MDR": f"{info['mdr_rate'] * 100:.2f}%",
        })
    st.subheader(f"Live Predictive Radar & Circuit Matrix (Policy: {active_pol})")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
except Exception as e:
    st.error(f"Backend unreachable: {e}")

if len(df) > 0:
    st.subheader("Glass-Box Explainable Routing Audit (Latest 6 Decisions)")
    audit_df = df.tail(6)[["txn_id", "amount", "gateway", "strategy", "risk", "reason"]].iloc[::-1]
    audit_df.columns = ["Txn ID", "Amount (Rs)", "Gateway", "Strategy", "Risk", "Audit Reason"]
    st.dataframe(audit_df, use_container_width=True, hide_index=True)

if st.session_state.streaming:
    send_batch(6)
    time.sleep(0.6)
    st.rerun()