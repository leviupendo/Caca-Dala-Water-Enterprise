// Run tools/parity_scenario.json through the in-browser engine and print normalised results as JSON.
const fs = require("fs"), path = require("path");
const { createEngine, memoryStorage } = require("../web/local-engine.js");
const steps = JSON.parse(fs.readFileSync(path.join(__dirname, "parity_scenario.json"), "utf8"));
const EAT = 3 * 3600 * 1000;
const eatDay = (ts) => new Date(Date.parse(ts.slice(0, 19) + "Z") + EAT).toISOString().slice(0, 10);
const addDays = (d, n) => new Date(Date.parse(d + "T00:00:00Z") + n * 86400000).toISOString().slice(0, 10);

function norm(v, key) {
  if (Array.isArray(v)) return v.map((x) => norm(x, key));
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, norm(x, k)]));
  if (["created_at", "paid_at", "time", "since", "ts", "voided_at"].includes(key) && typeof v === "string") return eatDay(v);
  if (["price", "stock_qty", "qty", "unit_price", "line_total", "total", "amount"].includes(key) && typeof v === "string") return Number(v).toFixed(3);
  return v;
}
function resolve(x, today, ids) {
  if (typeof x === "string") {
    const m = x.match(/^\$(ago|ahead):(\d+)$/);
    if (m) return addDays(today, m[1] === "ago" ? -Number(m[2]) : Number(m[2]));
    return x.replace(/@(\w+)/g, (_, k) => String(ids[k]));
  }
  if (Array.isArray(x)) return x.map((v) => resolve(v, today, ids));
  if (x && typeof x === "object") return Object.fromEntries(Object.entries(x).map(([k, v]) => [k, resolve(v, today, ids)]));
  return x;
}
function fixIds(b, ids) {
  if (Array.isArray(b)) b.forEach((v) => fixIds(v, ids));
  else if (b && typeof b === "object") for (const [k, v] of Object.entries(b)) {
    if (k === "product_id" && typeof v === "string" && v.startsWith("@")) b[k] = ids[v.slice(1)]; else fixIds(v, ids);
  }
  return b;
}
(async () => {
  let session = 0;
  const eng = createEngine({ storage: memoryStorage(), session: { get: () => session, set: (v) => { session = v; } } });
  await eng.request("/auth/setup", { method: "POST", body: { password: "Owner12345pw" } });
  const today = eatDay(new Date().toISOString());
  const call = async (m, p, body) => {
    try { return [200, await eng.request(p, { method: m, body })]; }
    catch (e) { return [e.status || 500, { detail: e.message }]; }
  };
  const ids = {}, out = [];
  for (let i = 0; i < steps.length; i++) {
    const s = steps[i];
    const p = resolve(s.path, today, ids);
    const body = s.body ? fixIds(resolve(s.body, today, ids), ids) : undefined;
    const [status, data] = await call(s.m, p, body);
    if (s.label && data && data.id != null) ids[s.label] = data.id;
    const rec = { step: i, path: p.replace(/\/\d+/g, "/N"), status };
    if (s.expect != null) rec.expected_ok = status === s.expect;
    if (s.detail && data) rec.detail = typeof data.detail === "string" ? (status === 422 && s.expect === 422 && /^[a-z_]+:/.test(data.detail) ? "(validation)" : data.detail) : "(validation)";
    if (status < 300 && data && typeof data === "object") rec.body = norm(data);
    out.push(rec);
  }
  const week = addDays(today, -6);
  const finals = {};
  for (const [name, p] of [
    ["report_today", `/reports/money?start=${today}&end=${today}`], ["report_week", `/reports/money?start=${week}&end=${today}`],
    ["report_60", `/reports/money?start=${addDays(today, -60)}&end=${today}`], ["report_old", `/reports/money?start=${addDays(today, -12)}&end=${addDays(today, -9)}`],
    ["sales", "/sales?limit=200"], ["sales_owing", "/sales?status=credit"], ["products", "/products"], ["expenses", `/expenses?start=${week}&end=${today}`],
  ]) { const [status, data] = await call("GET", p, undefined); finals[name] = { status, body: norm(data) }; }
  const sortKeys = (o) => Array.isArray(o) ? o.map(sortKeys) : o && typeof o === "object" ? Object.fromEntries(Object.keys(o).sort().map((k) => [k, sortKeys(o[k])])) : o;
  process.stdout.write(JSON.stringify(sortKeys({ steps: out, final: finals }), null, 1));
})();
