"""Sample FastAPI app that reports real traffic to APIMon.

Run:
    pip install fastapi uvicorn ../../sdks/python
    APIMON_API_KEY=apm_sdk_... APIMON_ENDPOINT=http://127.0.0.1:8000 uvicorn main:app --port 9000
"""

import os

from fastapi import FastAPI
from apimon_sdk import init_apimon

app = FastAPI(title="Sample Orders API")
apimon = init_apimon(
    app,
    api_key=os.environ.get("APIMON_API_KEY", ""),
    endpoint=os.environ.get("APIMON_ENDPOINT", "http://127.0.0.1:8000"),
    app_name=os.environ.get("APIMON_APP_NAME", "sample-orders-api"),
    framework="fastapi",
    ignore_paths=["/health", "/docs", "/openapi.json"],
    sampling_rate=float(os.environ.get("APIMON_SAMPLING_RATE", "1.0")),
)

ORDERS = {1: {"id": 1, "status": "paid"}, 2: {"id": 2, "status": "shipped"}}


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/v1/orders")
def list_orders():
    return {"items": list(ORDERS.values())}


@app.get("/api/v1/orders/{order_id}")
def get_order(order_id: int):
    return ORDERS.get(order_id, {"error": "not found"})


@app.post("/api/v1/orders", status_code=201)
def create_order():
    return {"id": len(ORDERS) + 1, "status": "pending"}
