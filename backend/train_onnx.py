from pathlib import Path
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from skl2onnx import convert_sklearn
from skl2onnx.common.data_types import FloatTensorType

rng = np.random.default_rng(42)
n_samples = 25000

# Features: [payment_method, issuer_bank, gateway, log1p(amount), hour_of_day]
method = rng.integers(0, 3, size=n_samples)      # 0=UPI, 1=CARD, 2=NETBANKING
bank = rng.integers(0, 5, size=n_samples)        # 0=HDFC, 1=SBI, 2=ICICI, 3=AXIS, 4=KOTAK
gateway = rng.integers(0, 4, size=n_samples)     # 0=razorpay, 1=payu, 2=cashfree, 3=hdfc_direct
amount = rng.uniform(100, 25000, size=n_samples)
hour = rng.integers(0, 24, size=n_samples)

prob = np.full(n_samples, 0.91)
prob += np.where(method == 0, 0.04, 0.0)
prob += np.where((bank == 0) & (gateway == 3), 0.04, 0.0)
prob -= np.where((hour >= 19) & (hour <= 22), 0.03, 0.0)
prob -= np.where((bank == 1) & (hour >= 20), 0.04, 0.0)
prob = np.clip(prob, 0.55, 0.985)

y = (rng.random(n_samples) < prob).astype(np.int64)
X = np.column_stack([method, bank, gateway, np.log1p(amount), hour]).astype(np.float32)

clf = RandomForestClassifier(n_estimators=35, max_depth=8, random_state=42, n_jobs=-1)
clf.fit(X, y)

initial_type = [("float_input", FloatTensorType([None, 5]))]
onnx_model = convert_sklearn(clf, initial_types=initial_type, target_opset=15)

out_path = Path("backend/models/sr_predictor.onnx")
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_bytes(onnx_model.SerializeToString())
print(f"Exported ONNX model to {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")