// Sample Express app reporting real traffic to APIMon.
// npm install express @apimon/sdk
// APIMON_API_KEY=apm_sdk_... APIMON_ENDPOINT=http://127.0.0.1:8000 node server.js
const express = require("express");
const { apimonMiddleware } = require("@apimon/sdk");

const app = express();
const port = Number(process.env.PORT || 9000);

app.use(
  apimonMiddleware({
    apiKey: process.env.APIMON_API_KEY || "",
    endpoint: process.env.APIMON_ENDPOINT || "http://127.0.0.1:8000",
    appName: process.env.APIMON_APP_NAME || "sample-node-api",
    framework: "express",
    ignorePaths: ["/health"],
    samplingRate: Number(process.env.APIMON_SAMPLING_RATE || 1),
  }),
);
app.use(express.json());

const orders = new Map([[1, { id: 1, status: "paid" }]]);

app.get("/health", (_req, res) => res.json({ ok: true }));
app.get("/api/v1/orders", (_req, res) => res.json({ items: [...orders.values()] }));
app.get("/api/v1/orders/:id", (req, res) => {
  const order = orders.get(Number(req.params.id));
  if (!order) return res.status(404).json({ error: "not found" });
  return res.json(order);
});
app.post("/api/v1/orders", (req, res) => {
  const id = orders.size + 1;
  const order = { id, status: "pending", ...req.body };
  orders.set(id, order);
  return res.status(201).json(order);
});

app.listen(port, () => console.log(`Sample Orders API listening on http://127.0.0.1:${port}`));
