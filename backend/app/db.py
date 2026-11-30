import asyncio
import os
from typing import Dict, Optional

import asyncpg
import redis.asyncio as aioredis

# Atomic Lua script prevents race conditions when 1,000+ requests update counters simultaneously
LUA_UPDATE_STATS = """
local key = KEYS[1]
local reward = tonumber(ARGV[1])
local success = tonumber(ARGV[2])
local latency = tonumber(ARGV[3])

redis.call("HINCRBY", key, "total_txns", 1)
redis.call("HINCRBY", key, "success_txns", success)
redis.call("HINCRBYFLOAT", key, "reward_sum", reward)
redis.call("HINCRBYFLOAT", key, "latency_sum", latency)
return 1
"""


class StateStore:
    def __init__(self) -> None:
        self.redis_url: Optional[str] = os.getenv("REDIS_URL")
        self.database_url: Optional[str] = os.getenv("DATABASE_URL")
        self.redis_client: Optional[aioredis.Redis] = None
        self.lua_script = None
        self.pg_pool: Optional[asyncpg.Pool] = None

        # Local RAM mirror keeps /v1/route under 10ms without waiting on cloud network hops
        self.local_stats: Dict[str, Dict[str, float]] = {}
        self._lock = asyncio.Lock()
        self._sync_task: Optional[asyncio.Task] = None

    async def connect(self, initial_gateways: list[str]) -> None:
        for gw in initial_gateways:
            self.local_stats.setdefault(
                gw,
                {"total_txns": 0.0, "success_txns": 0.0, "reward_sum": 0.0, "latency_sum": 0.0},
            )

        if self.redis_url:
            self.redis_client = aioredis.from_url(self.redis_url, decode_responses=True)
            self.lua_script = self.redis_client.register_script(LUA_UPDATE_STATS)
            self._sync_task = asyncio.create_task(self._sync_loop())

        if self.database_url:
            self.pg_pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=5)
            await self._init_postgres_schema()

    async def _init_postgres_schema(self) -> None:
        if not self.pg_pool:
            return
        async with self.pg_pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS routing_logs (
                    id SERIAL PRIMARY KEY,
                    transaction_id TEXT NOT NULL,
                    gateway TEXT NOT NULL,
                    payment_method TEXT NOT NULL,
                    issuer_bank TEXT NOT NULL,
                    amount DOUBLE PRECISION NOT NULL,
                    is_success BOOLEAN NOT NULL,
                    gateway_latency_ms DOUBLE PRECISION NOT NULL,
                    error_code TEXT,
                    reward DOUBLE PRECISION NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                """
            )

    async def _sync_loop(self) -> None:
        """Pulls latest Redis gateway counters into local RAM every 500ms."""
        while True:
            try:
                if self.redis_client:
                    for gw in list(self.local_stats.keys()):
                        raw = await self.redis_client.hgetall(f"bandit:gw:{gw}")
                        if raw:
                            self.local_stats[gw] = {
                                "total_txns": float(raw.get("total_txns", 0)),
                                "success_txns": float(raw.get("success_txns", 0)),
                                "reward_sum": float(raw.get("reward_sum", 0)),
                                "latency_sum": float(raw.get("latency_sum", 0)),
                            }
            except Exception:
                # Fail-open: keep using local RAM if cloud Redis briefly hiccups
                pass
            await asyncio.sleep(0.5)

    def register_gateway(self, gw: str) -> None:
        self.local_stats.setdefault(
            gw,
            {"total_txns": 0.0, "success_txns": 0.0, "reward_sum": 0.0, "latency_sum": 0.0},
        )

    def get_cached_stats(self, gw: str) -> Dict[str, float]:
        return self.local_stats.get(
            gw,
            {"total_txns": 0.0, "success_txns": 0.0, "reward_sum": 0.0, "latency_sum": 0.0},
        )

    async def atomic_update_gateway(
        self, gateway: str, reward: float, is_success: bool, latency_ms: float
    ) -> None:
        success_int = 1 if is_success else 0
        async with self._lock:
            stats = self.local_stats.setdefault(
                gateway,
                {"total_txns": 0.0, "success_txns": 0.0, "reward_sum": 0.0, "latency_sum": 0.0},
            )
            stats["total_txns"] += 1.0
            stats["success_txns"] += float(success_int)
            stats["reward_sum"] += reward
            stats["latency_sum"] += latency_ms

        if self.redis_client and self.lua_script:
            try:
                await self.lua_script(
                    keys=[f"bandit:gw:{gateway}"],
                    args=[reward, success_int, latency_ms],
                )
            except Exception:
                pass

    async def log_to_postgres(
        self,
        transaction_id: str,
        gateway: str,
        payment_method: str,
        issuer_bank: str,
        amount: float,
        is_success: bool,
        gateway_latency_ms: float,
        error_code: Optional[str],
        reward: float,
    ) -> None:
        if not self.pg_pool:
            return
        try:
            async with self.pg_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO routing_logs (
                        transaction_id, gateway, payment_method, issuer_bank,
                        amount, is_success, gateway_latency_ms, error_code, reward
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                    """,
                    transaction_id,
                    gateway,
                    payment_method,
                    issuer_bank,
                    amount,
                    is_success,
                    gateway_latency_ms,
                    error_code,
                    reward,
                )
        except Exception:
            pass

    async def close(self) -> None:
        if self._sync_task:
            self._sync_task.cancel()
        if self.redis_client:
            await self.redis_client.aclose()
        if self.pg_pool:
            await self.pg_pool.close()