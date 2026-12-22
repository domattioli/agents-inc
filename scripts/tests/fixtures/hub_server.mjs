// Serves scripts/usage_hub/worker.js on a free loopback port, with node:sqlite in place of D1. Prints the port.
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "../../usage_hub/worker.js";

const db = new DatabaseSync(":memory:");
db.exec(readFileSync(new URL("../../usage_hub/schema.sql", import.meta.url), "utf8"));
const DB = { prepare: (sql) => ({ bind: (...args) => ({
  run: async () => ({ meta: { changes: Number(db.prepare(sql).run(...args).changes) } }),
  all: async () => ({ results: db.prepare(sql).all(...args) }),
}) }) };
const env = { DB, SEND_KEY_SHA256: process.env.SEND_KEY_SHA256, READ_KEY_SHA256: process.env.READ_KEY_SHA256 };
const server = createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = chunks.length ? Buffer.concat(chunks) : undefined;
  const answer = await worker.fetch(new Request(`http://hub${req.url}`, { method: req.method, headers: req.headers, body }), env);
  res.writeHead(answer.status, Object.fromEntries(answer.headers));
  res.end(await answer.text());
});
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
