from pathlib import Path
from typing import Optional

import numpy as np
import onnxruntime as ort

from .schemas import PaymentContext

METHOD_MAP = {"UPI": 0.0, "CARD": 1.0, "NETBANKING": 2.0}
BANK_MAP = {"HDFC": 0.0, "SBI": 1.0, "ICICI": 2.0, "AXIS": 3.0, "KOTAK": 4.0}
GW_MAP = {"razorpay": 0.0, "payu": 1.0, "cashfree": 2.0, "hdfc_direct": 3.0}
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "sr_predictor.onnx"


class OnnxSuccessScorer:
    def __init__(self, model_path: str = str(DEFAULT_MODEL_PATH)) -> None:
        self.session: Optional[ort.InferenceSession] = None
        self.input_name: Optional[str] = None
        if Path(model_path).exists():
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            self.session = ort.InferenceSession(
                model_path, sess_options=opts, providers=["CPUExecutionProvider"]
            )
            self.input_name = self.session.get_inputs()[0].name

    def predict_sr(self, ctx: PaymentContext, gateway: str) -> float:
        if self.session and self.input_name:
            features = np.array(
                [[
                    METHOD_MAP.get(ctx.payment_method, 0.0),
                    BANK_MAP.get(ctx.issuer_bank.upper(), 5.0),
                    GW_MAP.get(gateway, 4.0),
                    np.log1p(ctx.amount),
                    float(ctx.hour_of_day),
                ]],
                dtype=np.float32,
            )
            outputs = self.session.run(None, {self.input_name: features})
            raw = outputs[-1]
            if isinstance(raw, list) and isinstance(raw[0], dict):
                return float(raw[0].get(1, 0.90))
            return float(np.clip(np.asarray(raw).ravel()[-1], 0.05, 0.99))

        base = 0.94 if ctx.payment_method == "UPI" else 0.91
        if ctx.issuer_bank.upper() == "HDFC" and gateway == "hdfc_direct":
            base += 0.03
        if 19 <= ctx.hour_of_day <= 22:
            base -= 0.015
        return float(np.clip(base, 0.50, 0.98))