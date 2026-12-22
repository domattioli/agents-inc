// Usage hub: a Cloudflare Worker over one D1 table. Machines send token counts; machines read each other's counts.
// Two keys, stored here only as SHA-256: the send key can only add rows, the read key can add and read.
// A row with a field that is not in the list below is refused, so text can never be stored by mistake.

const MAX_ROWS = 500;
const MAX_BYTES = 262144;
const PAGE = 5000;
const FIELDS = new Set(["uid", "ts", "backend", "model", "i", "o", "cr", "cw", "r"]);
const COUNTS = ["i", "o", "cr", "cw", "r"];
const UID = /^[A-Za-z0-9:_.-]{8,160}$/;
const NAME = /^[A-Za-z0-9][A-Za-z0-9:._/@[\]-]{0,99}$/;
const TS = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|\+00:00)$/;
const KINDS = new Set(["local", "cloud", "ci"]);

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });

async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function same(a, b) {
  if (typeof b !== "string" || b.length !== 64 || a.length !== 64) return false; // an unset hash matches nothing
  let diff = 0;
  for (let k = 0; k < 64; k++) diff |= a.charCodeAt(k) ^ b.charCodeAt(k);
  return diff === 0;
}

async function role(request, env) {
  const header = request.headers.get("authorization") || "";
  if (!header.startsWith("Bearer ")) return null;
  const hash = await sha256(header.slice(7).trim());
  if (same(hash, env.READ_KEY_SHA256)) return "read";
  if (same(hash, env.SEND_KEY_SHA256)) return "send";
  return null;
}

export function rowError(row, now = Date.now()) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return "row is not an object";
  for (const key of Object.keys(row)) if (!FIELDS.has(key)) return "unknown field";
  if (typeof row.uid !== "string" || !UID.test(row.uid)) return "bad uid";
  if (typeof row.ts !== "string" || !TS.test(row.ts)) return "bad ts";
  const at = Date.parse(row.ts);
  if (!Number.isFinite(at) || at > now + 86400000) return "bad ts";
  if (typeof row.backend !== "string" || !NAME.test(row.backend)) return "bad backend";
  if (row.model != null && (typeof row.model !== "string" || !NAME.test(row.model))) return "bad model";
  for (const key of COUNTS) if (row[key] !== undefined && !(Number.isInteger(row[key]) && row[key] >= 0 && row[key] <= 1e9)) return "bad count";
  return null;
}

// A row that is already there keeps its machine; it changes only when the new counts are larger (a finished stream).
const UPSERT = `
INSERT INTO usage (uid, seq, machine, kind, ts, backend, model, input_tokens, output_tokens, cache_read, cache_write, reasoning)
SELECT value->>'uid', ?2 + key, ?3, ?4, value->>'ts', value->>'backend', value->>'model',
       coalesce(value->>'i', 0), coalesce(value->>'o', 0), coalesce(value->>'cr', 0), coalesce(value->>'cw', 0), coalesce(value->>'r', 0)
FROM json_each(?1) WHERE true
ON CONFLICT(uid) DO UPDATE SET seq = excluded.seq, input_tokens = excluded.input_tokens, output_tokens = excluded.output_tokens,
  cache_read = excluded.cache_read, cache_write = excluded.cache_write, reasoning = excluded.reasoning
WHERE excluded.input_tokens + excluded.output_tokens + excluded.cache_read + excluded.cache_write
    > usage.input_tokens + usage.output_tokens + usage.cache_read + usage.cache_write`;

async function add(request, env) {
  const text = await request.text();
  if (text.length > MAX_BYTES) return json({ error: "too large" }, 413);
  let body;
  try { body = JSON.parse(text); } catch { return json({ error: "not JSON" }, 400); }
  const { machine, kind, rows } = body || {};
  if (typeof machine !== "string" || !NAME.test(machine)) return json({ error: "bad machine" }, 400);
  if (!KINDS.has(kind)) return json({ error: "bad kind" }, 400);
  if (!Array.isArray(rows) || rows.length > MAX_ROWS) return json({ error: "bad rows" }, 400);
  for (const row of rows) { const error = rowError(row); if (error) return json({ error }, 400); }
  if (rows.length === 0) return json({ ok: true, written: 0 });
  // Milliseconds times 1000 leaves room for the row number inside one batch and stays a safe integer.
  const result = await env.DB.prepare(UPSERT).bind(JSON.stringify(rows), Date.now() * 1000, machine, kind).run();
  return json({ ok: true, written: result.meta.changes });
}

async function read(url, env) {
  const since = Math.max(0, Number.parseInt(url.searchParams.get("since") || "0", 10) || 0);
  const not = url.searchParams.get("not") || "";
  const { results } = await env.DB.prepare(
    `SELECT uid, seq, machine, kind, ts, backend, model, input_tokens AS i, output_tokens AS o, cache_read AS cr, cache_write AS cw, reasoning AS r
     FROM usage WHERE seq > ?1 ORDER BY seq LIMIT ?2`).bind(since, PAGE).all();
  const next = results.length ? results[results.length - 1].seq : since;
  return json({ rows: results.filter((row) => row.machine !== not), next, more: results.length === PAGE });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const who = await role(request, env);
    if (!who) return json({ error: "no access" }, 401);
    try {
      if (url.pathname === "/v1/rows" && request.method === "POST") return await add(request, env);
      if (url.pathname === "/v1/rows" && request.method === "GET") return who === "read" ? await read(url, env) : json({ error: "this key can only send" }, 403);
      if (url.pathname === "/v1/ping" && request.method === "GET") return json({ ok: true, role: who });
      return json({ error: "not found" }, 404);
    } catch (error) {
      return json({ error: "store error" }, 503); // for example the daily free limit; the client sends again later
    }
  },
};
