const express = require("express");
const app = express();
const router = express.Router();

app.get("/health", (req, res) => res.json({ ok: true }));

router.get("/users", listUsers);
router.post("/users", createUser);
router.get("/users/:id", getUser);

app.use("/api", router);
app.listen(3000);
