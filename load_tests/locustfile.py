import random
import uuid
from locust import HttpUser, between, task


class PaymentRouterUser(HttpUser):
    wait_time = between(0.01, 0.05)

    @task
    def test_route_latency(self):
        payload = {
            "transaction_id": f"load_{uuid.uuid4().hex[:8]}",
            "amount": random.uniform(100, 5000),
            "payment_method": random.choice(["UPI", "CARD"]),
            "issuer_bank": random.choice(["HDFC", "SBI", "ICICI"]),
            "card_bin": "411111",
            "card_network": "VISA",
            "hour_of_day": 20,
        }
        self.client.post("/v1/route", json=payload)