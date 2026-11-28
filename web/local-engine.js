"use strict";
/* Caca Dala Water Enterprise: the in-browser engine.
   It does what the Python server does (sales, stock, pay later, costs, the money report, a tamper-evident
   log) but keeps everything on the device. No network is used. Money is held as whole cents and quantities
   as thousandths, so nothing drifts. This file has no browser-only code, so Node can test it. */
(function (root, factory) {
  const lib = factory();
  if (typeof module === "object" && module.exports) module.exports = lib;
  else root.CDWEngine = lib;
})(typeof self !== "undefined" ? self : this, function () {
  const EXPENSE_CATEGORIES = ["electricity", "repairs"];
  const MAX_BACKDATE_DAYS = 60;
  const MAX_DAYS = 400;
  const GENESIS = "0".repeat(64);
  const SESSION_MS = 8 * 3600 * 1000;
  const PBKDF2_ITERS = 150000;
  const EAT_MS = 3 * 3600 * 1000;

  class HttpError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }
  const fail = (status, msg) => { throw new HttpError(status, msg); };

  // ---------- number and date helpers ----------
  function parseMoney(v, label) {
    const s = String(v == null ? "" : v).trim();
    if (!/^\d{1,12}(\.\d{1,2})?$/.test(s)) fail(422, (label || "amount") + ": enter an amount like 500 or 500.50");
    const [a, b = ""] = s.split(".");
    return Number(a) * 100 + Number((b + "00").slice(0, 2));
  }
  function parseQty(v, allowNegative, label) {
    const s = String(v == null ? "" : v).trim();
    const re = allowNegative ? /^-?\d{1,9}(\.\d{1,3})?$/ : /^\d{1,9}(\.\d{1,3})?$/;
    if (!re.test(s)) fail(422, (label || "qty") + ": enter a number like 2 or 2.5");
    const neg = s.startsWith("-");
    const [a, b = ""] = s.replace("-", "").split(".");
    const n = Number(a) * 1000 + Number((b + "000").slice(0, 3));
    return neg ? -n : n;
  }
  const fmtMoney = (c) => { const neg = c < 0; const a = Math.abs(c); return (neg ? "-" : "") + Math.floor(a / 100) + "." + String(a % 100).padStart(2, "0"); };
  const fmtQty = (m) => { const neg = m < 0; const a = Math.abs(m); return (neg ? "-" : "") + Math.floor(a / 1000) + "." + String(a % 1000).padStart(3, "0"); };
  const qtyPlain = (m) => String(m / 1000);
  // price (cents) x qty (thousandths) -> cents, half up, the same rounding the server uses
  const lineTotal = (priceC, qtyM) => Math.floor((priceC * qtyM + 500) / 1000);

  const isoNoZ = (d) => d.toISOString().slice(0, 23); // naive UTC, like the server
  const eatDateOf = (iso) => new Date(Date.parse(iso + "Z") + EAT_MS).toISOString().slice(0, 10);
  const dayStartMs = (dateStr) => Date.parse(dateStr + "T00:00:00Z") - EAT_MS;
  const dayStartIso = (dateStr) => isoNoZ(new Date(dayStartMs(dateStr)));
  const addDaysStr = (dateStr, n) => new Date(Date.parse(dateStr + "T00:00:00Z") + n * 86400000).toISOString().slice(0, 10);
  const daysBetween = (a, b) => Math.round((Date.parse(b + "T00:00:00Z") - Date.parse(a + "T00:00:00Z")) / 86400000);
  const isDate = (s) => typeof s === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s + "T00:00:00Z"));

  function normalizePhone(value) {
    let d = String(value || "").replace(/\D/g, "");
    if (d.length === 10 && d[0] === "0") d = "254" + d.slice(1);
    else if (d.length === 9 && "17".includes(d[0])) d = "254" + d;
    if (!(d.length === 12 && d.startsWith("254"))) fail(422, "customer_phone: Phone must be a valid Kenyan number, e.g. 0712345678");
    return d;
  }
  function cleanCode(value) {
    const c = String(value || "").replace(/\s+/g, "").toUpperCase();
    if (c && !/^[A-Z0-9]{10}$/.test(c)) fail(422, "mpesa_code: M-Pesa code must be 10 letters and digits, like QKT1ABC234");
    return c;
  }
  const str = (v, max, label) => {
    const s = String(v == null ? "" : v);
    if (s.length > max) fail(422, label + ": too long (" + max + " characters at most)");
    return s;
  };

  // ---------- crypto ----------
  const enc = new TextEncoder();
  const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
  const sha256 = async (text) => hex(await crypto.subtle.digest("SHA-256", enc.encode(text)));
  async function pbkdf2(password, saltHex, iters) {
    const salt = Uint8Array.from(saltHex.match(/../g).map((h) => parseInt(h, 16)));
    const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
    return hex(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: iters }, key, 256));
  }
  const randomHex = (n) => hex(crypto.getRandomValues(new Uint8Array(n)));

  // ---------- state ----------
  function emptyState() {
    return {
      v: 1, rev: 0,
      c: { sale: 0, invoice: 0, product: 0, expense: 0, move: 0, audit: 0, close: 0 },
      settings: { pw: null, failed: 0, lockedUntil: 0, email: "", lastBackupAt: null, created: null },
      products: [], moves: [], sales: [], expenses: [], closes: [], audit: [],
    };
  }

  function memoryStorage() {
    let data = null;
    return {
      async load() { return data ? structuredClone(data) : null; },
      async save(state) { data = structuredClone(state); },
      async rev() { return data ? data.rev : 0; },
    };
  }

  // ---------- the engine ----------
  function createEngine(opts) {
    const storage = opts.storage;
    const now = opts.now || (() => new Date());
    const session = opts.session || (() => { let v = 0; return { get: () => v, set: (x) => { v = x; } }; })();
    const nowIso = () => isoNoZ(now());
    const eatToday = () => eatDateOf(nowIso());
    const OWNER = { id: 1, username: "owner", role: "admin", is_active: true };

    let state = null;
    let chain = Promise.resolve();

    async function load() {
      const s = await storage.load();
      state = s || emptyState();
      if (!state.settings.created) state.settings.created = nowIso();
    }
    async function sync() { // another tab may have written: reload if so
      if (!state) return load();
      const r = await storage.rev();
      if (r !== state.rev) return load();
    }
    async function commit() { state.rev += 1; await storage.save(state); }

    // ----- tamper-evident log -----
    async function audit(action, entity, entityId, detail) {
      const prev = state.audit.length ? state.audit[state.audit.length - 1].hash : GENESIS;
      const rec = { id: ++state.c.audit, ts: nowIso(), user: "owner", action, entity: entity || "", entity_id: String(entityId == null ? "" : entityId), detail: JSON.stringify(detail || {}), ip: "", prev_hash: prev, hash: "" };
      rec.hash = await sha256([prev, rec.ts, rec.user, rec.action, rec.entity, rec.entity_id, rec.detail, rec.ip].join("|"));
      state.audit.push(rec);
    }
    async function verifyChain() {
      let prev = GENESIS, n = 0;
      for (const r of state.audit) {
        n++;
        const h = await sha256([prev, r.ts, r.user, r.action, r.entity, r.entity_id, r.detail, r.ip].join("|"));
        if (r.prev_hash !== prev || r.hash !== h) return { ok: false, checked: n, first_bad_id: r.id };
        prev = r.hash;
      }
      return { ok: true, checked: n, first_bad_id: null };
    }

    // ----- serializers (same shapes as the server) -----
    const productOut = (p) => ({ id: p.id, sku: p.sku, name: p.name, unit: p.unit, price: fmtMoney(p.price_c), stock_qty: fmtQty(p.stock_m), active: p.active });
    const saleOut = (s) => ({
      id: s.id, invoice_no: s.invoice_no, channel: s.channel, payment_method: s.payment_method, status: s.status,
      customer_name: s.customer_name, customer_pin: s.customer_pin, customer_phone: s.customer_phone,
      vehicle_reg: s.vehicle_reg, driver_name: s.driver_name, total: fmtMoney(s.total_c),
      created_at: s.created_at, paid_at: s.paid_at, mpesa_receipt: s.mpesa_receipt, is_credit_note: s.is_credit_note,
      original_sale_id: s.original_sale_id, reason: s.reason,
      lines: s.lines.map((l) => ({ product_id: l.product_id, product_name: l.product_name, qty: fmtQty(l.qty_m), unit_price: fmtMoney(l.unit_price_c), line_total: fmtMoney(l.line_total_c) })),
    });
    const expenseOut = (e) => ({ id: e.id, spent_on: e.spent_on, category: e.category, amount: fmtMoney(e.amount_c), note: e.note, created_at: e.created_at, voided_at: e.voided_at, void_reason: e.void_reason });

    // ----- rules -----
    function resolveWhen(day) {
      if (day == null || day === "") return null;
      if (!isDate(day)) fail(422, "The date is not valid");
      const today = eatToday();
      if (day === today) return null;
      if (day > today) fail(422, "The date cannot be in the future");
      if (daysBetween(day, today) > MAX_BACKDATE_DAYS) fail(422, "The date cannot be more than " + MAX_BACKDATE_DAYS + " days ago");
      return isoNoZ(new Date(dayStartMs(day) + 12 * 3600 * 1000)); // midday on that day, Kenya time
    }
    function checkCodeUnused(code) {
      const used = state.sales.find((s) => s.mpesa_receipt === code);
      if (used) fail(409, "M-Pesa code " + code + " was already used on invoice #" + used.invoice_no);
    }
    const nextInvoice = () => ++state.c.invoice;

    async function createSale(b) {
      b = b || {};
      if (!["counter", "truck"].includes(b.channel)) fail(422, "channel: choose counter or truck");
      if (!["cash", "mpesa", "credit"].includes(b.payment_method)) fail(422, "payment_method: choose cash, M-Pesa or pay later");
      if (!Array.isArray(b.items) || b.items.length < 1 || b.items.length > 50) fail(422, "items: add at least one item");
      const items = b.items.map((it) => {
        const q = parseQty(it.qty, false, "qty");
        if (q <= 0) fail(422, "qty: must be more than zero");
        return { product_id: Number(it.product_id), qty_m: q };
      });
      const code = cleanCode(b.mpesa_code);
      const name = str(b.customer_name, 120, "customer_name").trim();
      let pin = String(b.customer_pin || "").trim().toUpperCase();
      if (pin && !/^[AP]\d{9}[A-Z]$/.test(pin)) fail(422, "customer_pin: customer_pin must look like A123456789Z");
      const phone = String(b.customer_phone || "").trim() ? normalizePhone(b.customer_phone) : "";
      const vehicle = str(b.vehicle_reg, 20, "vehicle_reg").trim().toUpperCase();
      const driver = str(b.driver_name, 80, "driver_name").trim();

      const when = resolveWhen(b.sale_date);
      if (b.channel === "truck" && !vehicle) fail(422, "vehicle_reg is required for truck sales");
      if (b.payment_method === "mpesa") {
        if (!code) fail(422, "Type the M-Pesa code from the SMS");
        checkCodeUnused(code);
      } else if (code) fail(422, "An M-Pesa code only goes with an M-Pesa payment");
      if (b.payment_method === "credit" && !name) fail(422, "Pay-later sales need the customer's name");

      // prices always come from the product list, never from the screen
      const merged = new Map();
      for (const it of items) merged.set(it.product_id, (merged.get(it.product_id) || 0) + it.qty_m);
      const lines = [];
      let total = 0;
      for (const [pid, qty] of merged) {
        const p = state.products.find((x) => x.id === pid);
        if (!p || !p.active) fail(404, "Product " + pid + " not found or inactive");
        const lt = lineTotal(p.price_c, qty);
        lines.push({ product_id: p.id, product_name: p.name, qty_m: qty, unit_price_c: p.price_c, line_total_c: lt });
        total += lt;
      }
      for (const l of lines) {
        const p = state.products.find((x) => x.id === l.product_id);
        if (p.stock_m < l.qty_m) fail(409, "Insufficient stock for " + p.name + " (have " + qtyPlain(p.stock_m) + ", need " + qtyPlain(l.qty_m) + ")");
      }

      if (b.agreed_total != null && b.agreed_total !== "") {
        const ag = parseMoney(b.agreed_total, "agreed_total");
        if (ag <= 0 || ag > 10000000000) fail(422, "agreed_total: must be more than zero");
        total = ag; // the price agreed with the customer; the lines keep the list prices
      }

      // everything checked: now change things
      const at = when || nowIso();
      const sale = {
        id: ++state.c.sale, invoice_no: nextInvoice(), channel: b.channel, payment_method: b.payment_method, status: "paid",
        customer_name: name, customer_pin: pin, customer_phone: phone, vehicle_reg: vehicle, driver_name: driver,
        total_c: total, cashier_id: 1, collected_by_id: null, created_at: at, paid_at: null, mpesa_receipt: null,
        is_credit_note: false, original_sale_id: null, reason: "", lines,
      };
      for (const l of lines) {
        const p = state.products.find((x) => x.id === l.product_id);
        p.stock_m -= l.qty_m;
        state.moves.push({ id: ++state.c.move, product_id: p.id, qty_change_m: -l.qty_m, reason: "sale", ref: "INV-" + sale.invoice_no, user_id: 1, created_at: at });
      }
      let action;
      if (b.payment_method === "credit") { sale.status = "credit"; action = "sale_on_credit"; }
      else { sale.paid_at = at; sale.collected_by_id = 1; sale.mpesa_receipt = code || null; action = "sale_paid"; }
      state.sales.push(sale);
      const detail = { invoice_no: sale.invoice_no, total: fmtMoney(total), method: sale.payment_method, mpesa_code: code || "", customer: name };
      if (when) detail.entered_late_for = eatDateOf(when);
      await audit(action, "sale", sale.id, detail);
      return saleOut(sale);
    }

    async function markPaid(id, b) {
      b = b || {};
      const s = state.sales.find((x) => x.id === id);
      if (!s) fail(404, "Sale not found");
      if (!["cash", "mpesa"].includes(b.method)) fail(422, "method: choose cash or M-Pesa");
      const code = cleanCode(b.mpesa_code);
      const when = resolveWhen(b.paid_on);
      if (s.status !== "credit" || s.is_credit_note) fail(409, "Only a sale that is still owed can be marked paid");
      if (b.method === "mpesa") {
        if (!code) fail(422, "Type the M-Pesa code from the SMS");
        checkCodeUnused(code);
      } else if (code) fail(422, "An M-Pesa code only goes with an M-Pesa payment");
      s.status = "paid"; s.payment_method = b.method; s.paid_at = when || nowIso(); s.collected_by_id = 1; s.mpesa_receipt = code || null;
      const detail = { invoice_no: s.invoice_no, total: fmtMoney(s.total_c), method: b.method, mpesa_code: code };
      if (when) detail.entered_late_for = eatDateOf(when);
      await audit("credit_paid", "sale", s.id, detail);
      return saleOut(s);
    }

    async function creditNote(id, b) {
      const reason = String((b && b.reason) || "").trim();
      if (reason.length < 5) fail(422, "reason: write at least 5 characters");
      if (reason.length > 255) fail(422, "reason: too long");
      const orig = state.sales.find((x) => x.id === id);
      if (!orig) fail(404, "Sale not found");
      if (!["paid", "credit"].includes(orig.status) || orig.is_credit_note) fail(409, "Only a paid or owed original sale can be reversed");
      const wasPaid = orig.status === "paid";
      const at = nowIso();
      const note = {
        id: ++state.c.sale, invoice_no: null, channel: orig.channel, payment_method: wasPaid ? orig.payment_method : "credit", status: "paid",
        customer_name: orig.customer_name, customer_pin: orig.customer_pin, customer_phone: orig.customer_phone,
        vehicle_reg: orig.vehicle_reg, driver_name: orig.driver_name, total_c: orig.total_c, cashier_id: 1, collected_by_id: 1,
        created_at: at, paid_at: wasPaid ? at : null, mpesa_receipt: null, is_credit_note: true, original_sale_id: orig.id, reason,
        lines: orig.lines.map((l) => ({ ...l })),
      };
      note.invoice_no = nextInvoice();
      for (const l of note.lines) {
        const p = state.products.find((x) => x.id === l.product_id);
        p.stock_m += l.qty_m;
        state.moves.push({ id: ++state.c.move, product_id: p.id, qty_change_m: l.qty_m, reason: "credit_note", ref: "CN-" + note.invoice_no + " for INV-" + orig.invoice_no, user_id: 1, created_at: at });
      }
      orig.status = "reversed";
      state.sales.push(note);
      await audit("credit_note_issued", "sale", note.id, { original_sale: orig.id, original_invoice: orig.invoice_no, reason, total: fmtMoney(note.total_c), refund: wasPaid });
      return saleOut(note);
    }

    // ----- products and stock -----
    async function createProduct(b) {
      b = b || {};
      const sku = String(b.sku || "").trim();
      const name = String(b.name || "").trim();
      if (!sku || sku.length > 32) fail(422, "sku: enter a short code (32 characters at most)");
      if (!name || name.length > 120) fail(422, "name: enter a name");
      const unit = str(b.unit || "unit", 16, "unit");
      const price = parseMoney(b.price, "price");
      if (price <= 0) fail(422, "price: must be more than zero");
      if (state.products.some((p) => p.sku === sku)) fail(409, "SKU already exists");
      const p = { id: ++state.c.product, sku, name, unit, price_c: price, stock_m: 0, active: true };
      state.products.push(p);
      await audit("product_created", "product", p.id, { sku, price: fmtMoney(price) });
      return productOut(p);
    }
    async function updateProduct(id, b) {
      b = b || {};
      const p = state.products.find((x) => x.id === id);
      if (!p) fail(404, "Product not found");
      const old = {}, nw = {};
      if ("name" in b && b.name != null) { const n = String(b.name).trim(); if (!n || n.length > 120) fail(422, "name: enter a name"); old.name = p.name; nw.name = n; }
      if ("price" in b && b.price != null) { const c = parseMoney(b.price, "price"); if (c <= 0) fail(422, "price: must be more than zero"); old.price = fmtMoney(p.price_c); nw.price = fmtMoney(c); nw._price_c = c; }
      if ("active" in b && b.active != null) { old.active = String(p.active); nw.active = String(!!b.active); nw._active = !!b.active; }
      if (nw.name) p.name = nw.name;
      if (nw._price_c != null) p.price_c = nw._price_c;
      if (nw._active != null) p.active = nw._active;
      delete nw._price_c; delete nw._active;
      await audit("product_updated", "product", p.id, { old, new: nw });
      return productOut(p);
    }
    async function adjustStock(b) {
      b = b || {};
      const p = state.products.find((x) => x.id === Number(b.product_id));
      if (!["restock", "adjustment"].includes(b.reason)) fail(422, "reason: restock or adjustment");
      const change = parseQty(b.qty_change, true, "qty_change");
      if (change === 0) fail(422, "qty_change cannot be zero");
      const note = str(b.note, 80, "note");
      if (!p) fail(404, "Product not found");
      if (p.stock_m + change < 0) fail(409, "Adjustment would make stock negative");
      p.stock_m += change;
      state.moves.push({ id: ++state.c.move, product_id: p.id, qty_change_m: change, reason: b.reason, ref: note, user_id: 1, created_at: nowIso() });
      await audit("stock_adjusted", "product", p.id, { change: fmtQty(change), reason: b.reason, note });
      return productOut(p);
    }

    // ----- costs -----
    async function addExpense(b) {
      b = b || {};
      if (!EXPENSE_CATEGORIES.includes(b.category)) fail(422, "category: choose electricity or repairs");
      const amount = parseMoney(b.amount, "amount");
      if (amount <= 0 || amount > 10000000000) fail(422, "amount: must be more than zero");
      const note = str(b.note, 255, "note").trim();
      let day = b.spent_on || eatToday();
      if (!isDate(day)) fail(422, "The date is not valid");
      if (day > eatToday()) fail(422, "The date cannot be in the future");
      const e = { id: ++state.c.expense, spent_on: day, category: b.category, amount_c: amount, note, created_at: nowIso(), voided_at: null, void_reason: "" };
      state.expenses.push(e);
      await audit("expense_added", "expense", e.id, { category: e.category, amount: fmtMoney(amount), date: day });
      return expenseOut(e);
    }
    async function voidExpense(id, b) {
      const reason = String((b && b.reason) || "").trim();
      if (reason.length < 3) fail(422, "reason: write at least 3 characters");
      if (reason.length > 255) fail(422, "reason: too long");
      const e = state.expenses.find((x) => x.id === id);
      if (!e) fail(404, "Expense not found");
      if (e.voided_at) fail(409, "Already voided");
      e.voided_at = nowIso(); e.void_reason = reason;
      await audit("expense_voided", "expense", e.id, { amount: fmtMoney(e.amount_c), reason });
      return expenseOut(e);
    }

    // ----- the money report (same numbers as the server) -----
    function moneyReport(start, end) {
      if (!isDate(start) || !isDate(end)) fail(422, "start and end must be dates like 2026-11-07");
      if (end < start) [start, end] = [end, start];
      if (daysBetween(start, end) >= MAX_DAYS) start = addDaysStr(end, -(MAX_DAYS - 1));
      const lo = dayStartIso(start), hi = dayStartIso(addDaysStr(end, 1));
      const inRange = (t) => t != null && t >= lo && t < hi;
      const S = state.sales;
      const paidIn = S.filter((s) => inRange(s.paid_at) && !s.is_credit_note && ["paid", "reversed"].includes(s.status));
      const refunds = S.filter((s) => inRange(s.paid_at) && s.is_credit_note);
      const sold = S.filter((s) => inRange(s.created_at) && ["paid", "credit", "reversed"].includes(s.status));
      const exps = state.expenses.filter((e) => e.spent_on >= start && e.spent_on <= end && !e.voided_at);
      const owedRows = S.filter((s) => s.status === "credit" && !s.is_credit_note);
      const sum = (rows) => rows.reduce((a, r) => a + r.total_c, 0);

      const cashIn = sum(paidIn.filter((s) => s.payment_method === "cash"));
      const mpesaIn = sum(paidIn.filter((s) => s.payment_method === "mpesa"));
      const refundsTotal = sum(refunds);
      const expTotal = exps.reduce((a, e) => a + e.amount_c, 0);
      const salesTotal = sum(sold.filter((s) => !s.is_credit_note)) - sum(sold.filter((s) => s.is_credit_note));
      const byCat = {};
      for (const c of EXPENSE_CATEGORIES) byCat[c] = 0;
      for (const e of exps) byCat[e.category] = (byCat[e.category] || 0) + e.amount_c;

      const days = new Map();
      for (let d = start; d <= end; d = addDaysStr(d, 1)) days.set(d, { sales: 0, money_in: 0, refunds: 0, expenses: 0 });
      for (const s of paidIn) days.get(eatDateOf(s.paid_at)).money_in += s.total_c;
      for (const s of refunds) days.get(eatDateOf(s.paid_at)).refunds += s.total_c;
      for (const s of sold) days.get(eatDateOf(s.created_at)).sales += s.is_credit_note ? -s.total_c : s.total_c;
      for (const e of exps) days.get(e.spent_on).expenses += e.amount_c;

      const owedBy = new Map();
      for (const s of owedRows) {
        const key = s.customer_name.trim().toLowerCase() + "\u0000" + s.customer_phone;
        let r = owedBy.get(key);
        if (!r) { r = { name: s.customer_name, phone: s.customer_phone, total: 0, count: 0, since: s.created_at }; owedBy.set(key, r); }
        r.total += s.total_c; r.count += 1; if (s.created_at < r.since) r.since = s.created_at;
      }
      const mpesa = paidIn.filter((s) => s.mpesa_receipt).sort((a, b) => (a.paid_at < b.paid_at ? -1 : a.paid_at > b.paid_at ? 1 : 0));
      return {
        period: { start, end },
        money_in: { cash: fmtMoney(cashIn), mpesa: fmtMoney(mpesaIn), total: fmtMoney(cashIn + mpesaIn) },
        refunds: fmtMoney(refundsTotal),
        expenses: { total: fmtMoney(expTotal), by_category: Object.fromEntries(Object.entries(byCat).map(([k, v]) => [k, fmtMoney(v)])) },
        net_cash: fmtMoney(cashIn + mpesaIn - refundsTotal - expTotal),
        sales: { count: sold.filter((s) => !s.is_credit_note).length, total: fmtMoney(salesTotal) },
        earnings: fmtMoney(salesTotal - expTotal),
        owed: {
          total: fmtMoney([...owedBy.values()].reduce((a, r) => a + r.total, 0)),
          count: owedRows.length,
          customers: [...owedBy.values()].sort((a, b) => b.total - a.total).map((r) => ({ name: r.name, phone: r.phone, total: fmtMoney(r.total), count: r.count, since: r.since })),
        },
        days: [...days.entries()].map(([d, v]) => ({ date: d, sales: fmtMoney(v.sales), money_in: fmtMoney(v.money_in), refunds: fmtMoney(v.refunds), expenses: fmtMoney(v.expenses), net_cash: fmtMoney(v.money_in - v.refunds - v.expenses) })),
        mpesa: mpesa.map((s) => ({ code: s.mpesa_receipt, amount: fmtMoney(s.total_c), time: s.paid_at, invoice_no: s.invoice_no, customer: s.customer_name })),
      };
    }

    async function cashClose(b) {
      b = b || {};
      const counted = parseMoney(b.counted_cash, "counted_cash");
      const day = b.business_date || eatToday();
      if (!isDate(day)) fail(422, "The date is not valid");
      if (state.closes.some((c) => c.business_date === day)) fail(409, "Cash already closed for this day");
      const lo = dayStartIso(day), hi = dayStartIso(addDaysStr(day, 1));
      const rows = state.sales.filter((s) => s.paid_at != null && s.paid_at >= lo && s.paid_at < hi && s.collected_by_id === 1 && s.payment_method === "cash");
      const expected = rows.filter((s) => !s.is_credit_note).reduce((a, s) => a + s.total_c, 0) - rows.filter((s) => s.is_credit_note).reduce((a, s) => a + s.total_c, 0);
      const row = { id: ++state.c.close, business_date: day, expected_c: expected, counted_c: counted, variance_c: counted - expected, created_at: nowIso() };
      state.closes.push(row);
      await audit("cash_close", "cash_close", day, { expected: fmtMoney(expected), counted: fmtMoney(counted), variance: fmtMoney(row.variance_c) });
      return { date: day, expected_cash: fmtMoney(expected), counted_cash: fmtMoney(counted), variance: fmtMoney(row.variance_c) };
    }

    // ----- sign in -----
    const needsSetup = () => !state.settings.pw;
    async function setPassword(pw) {
      const salt = randomHex(16);
      state.settings.pw = { salt, iters: PBKDF2_ITERS, hash: await pbkdf2(pw, salt, PBKDF2_ITERS) };
    }
    function startSession() {
      session.set(now().getTime() + SESSION_MS);
      return { access_token: "local", token_type: "bearer", expires_in: SESSION_MS / 1000, role: "admin" };
    }
    async function setup(b) {
      if (!needsSetup()) fail(409, "A password is already set");
      const pw = String((b && b.password) || "");
      if (pw.length < 6) fail(422, "Use at least 6 characters");
      if (pw.length > 128) fail(422, "Password is too long");
      await setPassword(pw);
      await audit("owner_created", "user", 1, {});
      return startSession();
    }
    async function login(b) {
      if (needsSetup()) fail(409, "Set a password first");
      const t = now().getTime();
      if (state.settings.lockedUntil > t) fail(423, "Too many wrong passwords. Try again in " + Math.ceil((state.settings.lockedUntil - t) / 60000) + " minutes.");
      const pw = String((b && b.password) || "");
      const ok = (await pbkdf2(pw, state.settings.pw.salt, state.settings.pw.iters)) === state.settings.pw.hash;
      if (!ok) {
        state.settings.failed += 1;
        if (state.settings.failed >= 5) { state.settings.lockedUntil = t + 15 * 60000; state.settings.failed = 0; await audit("login_locked", "user", 1, {}); }
        else await audit("login_failed", "user", 1, {});
        await commit();
        fail(401, "Wrong password");
      }
      state.settings.failed = 0;
      await audit("login", "user", 1, {});
      return startSession();
    }
    async function changePassword(b) {
      b = b || {};
      const ok = (await pbkdf2(String(b.current_password || ""), state.settings.pw.salt, state.settings.pw.iters)) === state.settings.pw.hash;
      if (!ok) fail(400, "Current password is incorrect");
      const nw = String(b.new_password || "");
      if (nw.length < 6) fail(422, "Use at least 6 characters");
      if (nw.length > 128) fail(422, "Password is too long");
      await setPassword(nw);
      await audit("password_changed", "user", 1, {});
      session.set(0);
      return null;
    }

    // ----- backups -----
    const CSV_BAD = /^[=+\-@\t\r]/;
    const csvCell = (v) => { let s = v == null ? "" : String(v); if (CSV_BAD.test(s)) s = "'" + s; return /[",\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
    const csv = (cols, rows) => "﻿" + [cols.join(","), ...rows.map((r) => cols.map((c) => csvCell(r[c])).join(","))].join("\r\n") + "\r\n";

    function summaryText(today) {
      today = today || eatToday();
      const start = addDaysStr(today, -6);
      const r = moneyReport(start, today);
      const lines = [
        "Week " + start + " to " + today, "",
        "Money in:        KES " + r.money_in.total + "  (cash " + r.money_in.cash + ", M-Pesa " + r.money_in.mpesa + ")",
        "Electricity:     KES " + r.expenses.by_category.electricity,
        "Repairs:         KES " + r.expenses.by_category.repairs,
        "Refunds:         KES " + r.refunds,
        "Cash you kept:   KES " + r.net_cash,
        "Sold:            KES " + r.sales.total + "  (" + r.sales.count + " sales)",
        "Earnings:        KES " + r.earnings + "  (sold minus electricity and repairs)", "",
        "Still owed to you: KES " + r.owed.total,
      ];
      for (const c of r.owed.customers) lines.push("  - " + c.name + (c.phone ? " " + c.phone : "") + ": KES " + c.total);
      lines.push("", "Day by day (cash kept):");
      for (const d of r.days) lines.push("  " + d.date + ": KES " + d.net_cash + "  (sold " + d.sales + ")");
      if (r.mpesa.length) {
        lines.push("", "M-Pesa codes this week (compare with your M-Pesa statement):");
        for (const m of r.mpesa) lines.push("  " + m.code + "  KES " + m.amount + "  invoice #" + m.invoice_no);
      }
      return lines.join("\n") + "\n";
    }

    function csvFiles() {
      const sales = state.sales.map((s) => ({ id: s.id, invoice_no: s.invoice_no, channel: s.channel, payment_method: s.payment_method, status: s.status, customer_name: s.customer_name, customer_pin: s.customer_pin, customer_phone: s.customer_phone, vehicle_reg: s.vehicle_reg, driver_name: s.driver_name, total: fmtMoney(s.total_c), created_at: s.created_at, paid_at: s.paid_at, mpesa_receipt: s.mpesa_receipt, is_credit_note: s.is_credit_note, original_sale_id: s.original_sale_id, reason: s.reason }));
      const lines = [];
      for (const s of state.sales) for (const l of s.lines) lines.push({ sale_id: s.id, product_id: l.product_id, product_name: l.product_name, qty: fmtQty(l.qty_m), unit_price: fmtMoney(l.unit_price_c), line_total: fmtMoney(l.line_total_c) });
      return {
        "summary.txt": summaryText(),
        "sales.csv": csv(["id", "invoice_no", "channel", "payment_method", "status", "customer_name", "customer_pin", "customer_phone", "vehicle_reg", "driver_name", "total", "created_at", "paid_at", "mpesa_receipt", "is_credit_note", "original_sale_id", "reason"], sales),
        "sale_lines.csv": csv(["sale_id", "product_id", "product_name", "qty", "unit_price", "line_total"], lines),
        "expenses.csv": csv(["id", "spent_on", "category", "amount", "note", "created_at", "voided_at", "void_reason"], state.expenses.map((e) => ({ ...e, amount: fmtMoney(e.amount_c) }))),
        "stock_now.csv": csv(["id", "sku", "name", "unit", "price", "stock_qty", "active"], state.products.map(productOut)),
        "stock_movements.csv": csv(["id", "product_id", "qty_change", "reason", "ref", "created_at"], state.moves.map((m) => ({ ...m, qty_change: fmtQty(m.qty_change_m) }))),
        "cash_counts.csv": csv(["id", "business_date", "expected_cash", "counted_cash", "variance", "created_at"], state.closes.map((c) => ({ ...c, expected_cash: fmtMoney(c.expected_c), counted_cash: fmtMoney(c.counted_c), variance: fmtMoney(c.variance_c) }))),
        "activity_log.csv": csv(["id", "ts", "user", "action", "entity", "entity_id", "detail", "hash"], state.audit),
        "READ_ME.txt": "Everything in this backup is plain CSV: open any file in Excel.\r\nsales.csv has one row per sale or credit note, sale_lines.csv the items on each.\r\nRows are never deleted by the system, so a missing invoice number is worth asking about.\r\n",
      };
    }
    function backupJson() {
      const { settings, ...rest } = state;
      return JSON.stringify({ app: "caca-dala", format: 1, exported_at: nowIso(), data: { ...rest, settings: { email: settings.email } } });
    }
    async function restoreJson(text) {
      let o;
      try { o = JSON.parse(text); } catch (e) { fail(422, "That is not a backup file"); }
      const d = o && o.app === "caca-dala" && o.format === 1 ? o.data : null;
      if (!d || !Array.isArray(d.products) || !Array.isArray(d.sales) || !Array.isArray(d.expenses) || !Array.isArray(d.audit) || !d.c) fail(422, "That is not a Caca Dala backup file");
      const keep = state.settings;
      const fresh = emptyState();
      for (const k of ["c", "products", "moves", "sales", "expenses", "closes", "audit"]) if (d[k] != null) fresh[k] = d[k];
      fresh.settings = { ...keep, email: (d.settings && d.settings.email) || keep.email };
      fresh.rev = state.rev;
      state = fresh;
      const v = await verifyChain();
      if (!v.ok) { await load(); fail(422, "That backup has been changed (its log does not check out), so it was not restored"); }
      await audit("backup_restored", "backup", "", { sales: state.sales.length });
    }

    // ----- routing -----
    const num = (s) => Number(s);
    const routes = [
      ["POST", /^\/auth\/setup$/, async (c) => setup(c.body), { open: true, write: true }],
      ["POST", /^\/auth\/login$/, async (c) => login(c.body), { open: true, write: true, keepOnError: true }],
      ["GET", /^\/auth\/me$/, async () => ({ ...OWNER, created_at: state.settings.created })],
      ["GET", /^\/auth\/info$/, async () => ({ business_name: opts.businessName || "Caca Dala Water Enterprise" })],
      ["POST", /^\/auth\/change-password$/, async (c) => changePassword(c.body), { write: true }],
      ["GET", /^\/products$/, async () => state.products.map(productOut)],
      ["POST", /^\/products$/, async (c) => createProduct(c.body), { write: true }],
      ["PATCH", /^\/products\/(\d+)$/, async (c) => updateProduct(num(c.m[1]), c.body), { write: true }],
      ["POST", /^\/stock\/adjust$/, async (c) => adjustStock(c.body), { write: true }],
      ["GET", /^\/stock\/movements$/, async (c) => state.moves.slice().reverse().slice(0, Math.min(Math.max(num(c.q.get("limit")) || 100, 1), 500)).map((m) => ({ id: m.id, product_id: m.product_id, qty_change: fmtQty(m.qty_change_m), reason: m.reason, ref: m.ref, user_id: m.user_id, created_at: m.created_at }))],
      ["POST", /^\/sales$/, async (c) => createSale(c.body), { write: true }],
      ["GET", /^\/sales$/, async (c) => {
        const limit = Math.min(Math.max(num(c.q.get("limit")) || 50, 1), 200);
        const st = c.q.get("status"), ch = c.q.get("channel");
        return state.sales.filter((s) => (!st || s.status === st) && (!ch || s.channel === ch)).slice().reverse().slice(0, limit).map(saleOut);
      }],
      ["GET", /^\/sales\/(\d+)$/, async (c) => { const s = state.sales.find((x) => x.id === num(c.m[1])); if (!s) fail(404, "Sale not found"); return saleOut(s); }],
      ["POST", /^\/sales\/(\d+)\/mark-paid$/, async (c) => markPaid(num(c.m[1]), c.body), { write: true }],
      ["POST", /^\/sales\/(\d+)\/credit-note$/, async (c) => creditNote(num(c.m[1]), c.body), { write: true }],
      ["POST", /^\/expenses$/, async (c) => addExpense(c.body), { write: true }],
      ["GET", /^\/expenses$/, async (c) => {
        const a = c.q.get("start"), z = c.q.get("end"), limit = Math.min(Math.max(num(c.q.get("limit")) || 100, 1), 500);
        return state.expenses.filter((e) => (!a || e.spent_on >= a) && (!z || e.spent_on <= z))
          .sort((x, y) => (x.spent_on < y.spent_on ? 1 : x.spent_on > y.spent_on ? -1 : y.id - x.id)).slice(0, limit).map(expenseOut);
      }],
      ["POST", /^\/expenses\/(\d+)\/void$/, async (c) => voidExpense(num(c.m[1]), c.body), { write: true }],
      ["GET", /^\/reports\/money$/, async (c) => { const t = eatToday(); return moneyReport(c.q.get("start") || t, c.q.get("end") || t); }],
      ["POST", /^\/reports\/cash-close$/, async (c) => cashClose(c.body), { write: true }],
      ["GET", /^\/audit$/, async (c) => {
        const limit = Math.min(Math.max(num(c.q.get("limit")) || 100, 1), 500), act = c.q.get("action");
        return state.audit.filter((a) => !act || a.action === act).slice().reverse().slice(0, limit).map((a) => ({ id: a.id, ts: a.ts, user: a.user, action: a.action, entity: a.entity, entity_id: a.entity_id, detail: a.detail, ip: a.ip }));
      }],
      ["GET", /^\/audit\/verify$/, async () => verifyChain()],
    ];

    async function run(method, path, body) {
      const url = new URL(path, "http://local");
      const route = routes.find((r) => r[0] === method && r[1].test(url.pathname));
      if (!route) fail(404, "Not found");
      const flags = route[3] || {};
      await sync();
      if (!flags.open && session.get() < now().getTime()) fail(401, "Your session ended. Sign in again.");
      const ctx = { m: url.pathname.match(route[1]), q: url.searchParams, body };
      try {
        const out = await route[2](ctx);
        if (flags.write) await commit();
        return out;
      } catch (e) {
        if (flags.write && !flags.keepOnError) state = null; // throw away anything half done; reload the saved copy next time
        throw e;
      }
    }
    function request(path, o) {
      o = o || {};
      const p = chain.then(() => run((o.method || "GET").toUpperCase(), path, o.body));
      chain = p.catch(() => {});
      return p;
    }

    // helpers for the screen layer; each runs in the same queue
    function exclusive(fn) { const p = chain.then(async () => { await sync(); return fn(); }); chain = p.catch(() => {}); return p; }

    return {
      request, exclusive,
      ready: () => exclusive(async () => {}),
      status: () => exclusive(async () => ({ needs_setup: needsSetup(), has_data: state.sales.length > 0 || state.products.length > 0, email: state.settings.email, last_backup_at: state.settings.lastBackupAt, signed_in: session.get() > now().getTime(), locked_until: state.settings.lockedUntil })),
      signOut: () => session.set(0),
      summaryText: () => exclusive(async () => summaryText()),
      csvFiles: () => exclusive(async () => csvFiles()),
      backupJson: () => exclusive(async () => backupJson()),
      markBackedUp: () => exclusive(async () => { state.settings.lastBackupAt = nowIso(); await audit("backup_made", "backup", "", {}); await commit(); }),
      setEmail: (email) => exclusive(async () => { state.settings.email = String(email || "").trim().slice(0, 120); await commit(); }),
      restore: (text) => exclusive(async () => { await restoreJson(text); await commit(); }),
      _state: () => state, // tests only
    };
  }

  // ---------- a minimal ZIP writer (no compression) so the Excel files travel as one file ----------
  const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
  function crc32(bytes) { let c = 0xffffffff; for (let i = 0; i < bytes.length; i++) c = CRC[(c ^ bytes[i]) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
  function makeZip(files, date) {
    const d = date || new Date();
    const dosTime = (d.getUTCHours() << 11) | (d.getUTCMinutes() << 5) | (d.getUTCSeconds() >> 1);
    const dosDate = (((d.getUTCFullYear() - 1980) << 9) | ((d.getUTCMonth() + 1) << 5) | d.getUTCDate()) & 0xffff;
    const parts = [], central = [];
    let offset = 0;
    for (const [name, content] of Object.entries(files)) {
      const nameB = enc.encode(name), data = typeof content === "string" ? enc.encode(content) : content, crc = crc32(data);
      const lh = new DataView(new ArrayBuffer(30));
      lh.setUint32(0, 0x04034b50, true); lh.setUint16(4, 20, true); lh.setUint16(6, 0x0800, true); lh.setUint16(8, 0, true);
      lh.setUint16(10, dosTime, true); lh.setUint16(12, dosDate, true); lh.setUint32(14, crc, true);
      lh.setUint32(18, data.length, true); lh.setUint32(22, data.length, true); lh.setUint16(26, nameB.length, true); lh.setUint16(28, 0, true);
      parts.push(new Uint8Array(lh.buffer), nameB, data);
      const ch = new DataView(new ArrayBuffer(46));
      ch.setUint32(0, 0x02014b50, true); ch.setUint16(4, 20, true); ch.setUint16(6, 20, true); ch.setUint16(8, 0x0800, true); ch.setUint16(10, 0, true);
      ch.setUint16(12, dosTime, true); ch.setUint16(14, dosDate, true); ch.setUint32(16, crc, true);
      ch.setUint32(20, data.length, true); ch.setUint32(24, data.length, true); ch.setUint16(28, nameB.length, true);
      ch.setUint32(42, offset, true);
      central.push(new Uint8Array(ch.buffer), nameB);
      offset += 30 + nameB.length + data.length;
    }
    const cdSize = central.reduce((a, p) => a + p.length, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true); end.setUint16(8, Object.keys(files).length, true); end.setUint16(10, Object.keys(files).length, true);
    end.setUint32(12, cdSize, true); end.setUint32(16, offset, true);
    const all = [...parts, ...central, new Uint8Array(end.buffer)];
    const out = new Uint8Array(all.reduce((a, p) => a + p.length, 0));
    let o = 0; for (const p of all) { out.set(p, o); o += p.length; }
    return out;
  }

  return { createEngine, memoryStorage, makeZip, HttpError, EXPENSE_CATEGORIES };
});
