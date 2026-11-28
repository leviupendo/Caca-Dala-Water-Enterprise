"use strict";
/* Caca Dala Water Enterprise front end. Plain JavaScript, no build step, no external resources.
   Every piece of server data is put on the page with textContent (via h()), never innerHTML. */
(() => {
  // ---------- tiny helpers ----------
  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, v);
    }
    const add = (kid) => {
      if (kid == null || kid === false) return;
      if (Array.isArray(kid)) kid.forEach(add);
      else el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    };
    kids.forEach(add);
    return el;
  }
  const $ = (id) => document.getElementById(id);
  // replaceChildren() would print the word "null" for empty slots and "[object ...]" for arrays, so clean first.
  const flat = (kids) => kids.flat(Infinity).filter((k) => k != null && k !== false);
  const fill = (el, ...kids) => {
    el.replaceChildren(...flat(kids).map((k) => (k instanceof Node ? k : document.createTextNode(String(k)))));
    return el;
  };

  const money = (v) => {
    const n = Number(v);
    return "KES " + n.toLocaleString("en-KE", { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2 });
  };
  const adjustment = (s) => Math.round((Number(s.total) - s.lines.reduce((a, l) => a + Number(l.line_total), 0)) * 100) / 100;
  const signedMoney = (v) => (v > 0 ? "+ " : "- ") + money(Math.abs(v));
  const qtyText = (v) => String(Number(v));
  const fmtTime = (s) =>
    s ? new Date(s + "Z").toLocaleString("en-KE", { timeZone: "Africa/Nairobi", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  const eatToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "Africa/Nairobi" });

  let toastTimer = null;
  function toast(msg, bad) {
    const t = $("toast");
    t.textContent = msg;
    t.className = "show" + (bad ? " bad" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.className = ""), 3500);
  }

  // ---------- state + api ----------
  let token = null;
  try { token = sessionStorage.getItem("wt"); } catch (e) { /* storage blocked: stay signed out on reload */ }
  const LOCAL = window.CDW_LOCAL || null; // free version: the data lives in this browser, no server
  let me = null;
  let info = { business_name: "Caca Dala Water Enterprise" };

  class ApiError extends Error {}

  function errorText(data, status) {
    if (data && typeof data.detail === "string") return data.detail;
    if (data && Array.isArray(data.detail)) {
      return data.detail.map((d) => (d.loc ? d.loc.filter((x) => x !== "body").join(" ") + ": " : "") + d.msg).join("; ");
    }
    if (status === 429) return "Too many attempts. Wait a minute and try again.";
    if (status >= 500) return "The server had a problem. Try again.";
    return "Something went wrong (" + status + ").";
  }

  async function api(path, opts) {
    const { method = "GET", body } = opts || {};
    if (LOCAL) {
      try { return await LOCAL.request(path, { method, body }); }
      catch (e) {
        if (e && e.status === 401 && path !== "/auth/login") { signOut(); throw new ApiError("Your session ended. Sign in again."); }
        throw new ApiError(e && e.message ? e.message : "Something went wrong");
      }
    }
    const headers = {};
    if (token) headers.Authorization = "Bearer " + token;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res;
    try {
      res = await fetch(path, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined });
    } catch (e) {
      throw new ApiError("Cannot reach the server. Check the internet connection.");
    }
    if (res.status === 401 && path !== "/auth/login") {
      signOut();
      throw new ApiError("Your session ended. Sign in again.");
    }
    const data = res.status === 204 ? null : await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(errorText(data, res.status));
    return data;
  }

  // ---------- sign in / out ----------
  let setupMode = false;
  async function showLogin() {
    $("shell").hidden = true;
    $("login").hidden = false;
    $("p").value = "";
    if (LOCAL) { setupMode = await LOCAL.prepareLogin(); $("p").focus(); return; }
    $("u").focus();
  }

  function signOut() {
    token = null; me = null;
    if (LOCAL) LOCAL.signOut();
    try { sessionStorage.removeItem("wt"); } catch (e) { /* ignore */ }
    if ($("dlg").open) $("dlg").close();
    showLogin();
  }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("login-error");
    err.hidden = true;
    const btn = e.target.querySelector("button");
    btn.disabled = true;
    try {
      if (LOCAL) { const bad = LOCAL.loginCheck(); if (bad) throw new Error(bad); }
      const r = await api(LOCAL && setupMode ? "/auth/setup" : "/auth/login", { method: "POST", body: { username: $("u").value.trim(), password: $("p").value } });
      token = r.access_token;
      try { sessionStorage.setItem("wt", token); } catch (x) { /* ignore */ }
      await boot();
    } catch (x) {
      err.textContent = x.message;
      err.hidden = false;
    } finally {
      btn.disabled = false;
    }
  });

  async function boot() {
    me = await api("/auth/me");
    info = await api("/auth/info");
    $("biz").textContent = info.business_name;
    document.title = info.business_name;
    $("who").textContent = me.username + " (" + me.role + ")";
    $("login").hidden = true;
    $("shell").hidden = false;
    buildNav();
  }

  // ---------- navigation ----------
  const canSell = () => me && me.role !== "auditor";
  const isAdmin = () => me && me.role === "admin";
  const sees = () => me && me.role !== "cashier"; // reports and audit

  function tabs() {
    const t = [];
    if (canSell()) t.push(["sell", "Sell", viewSell]);
    t.push(["sales", "Sales", viewSales], ["money", "Money", viewMoney], ["stock", "Stock", viewStock], ["more", "More", viewMore]);
    return t;
  }

  function buildNav() {
    const nav = $("nav");
    nav.replaceChildren();
    tabs().forEach(([key, label]) => {
      nav.append(h("button", { class: "tab", "data-tab": key, onclick: () => go(key) }, label));
    });
    go(tabs()[0][0]);
  }

  async function go(key) {
    document.querySelectorAll(".tab").forEach((b) => {
      if (b.dataset.tab === key) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    const view = $("view");
    view.replaceChildren(h("p", { class: "muted" }, "Loading..."));
    const fn = tabs().find((t) => t[0] === key)[2];
    try {
      const node = await fn();
      view.replaceChildren(node);
    } catch (e) {
      if (me) view.replaceChildren(h("p", { class: "error" }, e.message), h("button", { class: "btn", onclick: () => go(key) }, "Try again"));
    }
    if (LOCAL && me) {
      const note = await LOCAL.reminder({ h }).catch(() => null);
      if (note && key !== "sell") view.prepend(note);
    }
    window.scrollTo(0, 0);
  }

  // ---------- dialog ----------
  function openDialog(title, ...content) {
    const d = $("dlg");
    fill(d, h("div", { class: "dlg-head" }, h("h2", {}, title), h("button", { class: "x", "aria-label": "Close", onclick: () => d.close() }, "×")), content);
    if (!d.open) d.showModal();
  }
  $("dlg").addEventListener("click", (e) => { if (e.target === $("dlg")) $("dlg").close(); });

  // ---------- shared pieces ----------
  const STATUS = {
    paid: ["Paid", "badge-paid"],
    credit: ["Owes", "badge-wait"],
    reversed: ["Reversed", "badge-off"],
    cancelled: ["Cancelled", "badge-off"],
  };
  const badge = (status) => { const [t, c] = STATUS[status] || [status, "badge-off"]; return h("span", { class: "badge " + c }, t); };
  const saleLabel = (s) => (s.is_credit_note ? "Credit note " : "Invoice ") + (s.invoice_no != null ? "#" + s.invoice_no : "");
  const who = (s) => s.customer_name || s.vehicle_reg || (s.channel === "counter" ? "Counter sale" : "Truck sale");
  const payText = (s) => (s.status === "credit" ? "Not paid yet" : s.payment_method === "mpesa" ? "M-Pesa" : "Cash");
  const MPESA_RE = /^[A-Z0-9]{10}$/;
  const cleanCode = (v) => v.replace(/\s+/g, "").toUpperCase();

  function printReceipt(s) {
    const r = $("receipt");
    const line = (a, b) => h("div", { class: "line" }, h("span", {}, a), h("span", {}, b));
    fill(r,
      h("h2", {}, info.business_name),
      h("div", { class: "c" }, s.is_credit_note ? "Credit note" : s.status === "credit" ? "Sales receipt (NOT PAID)" : "Sales receipt"),
      h("hr"),
      line("No.", s.invoice_no != null ? String(s.invoice_no) : "-"),
      line("Date", fmtTime(s.paid_at || s.created_at)),
      s.customer_name ? line("Customer", s.customer_name) : null,
      s.vehicle_reg ? line("Vehicle", s.vehicle_reg) : null,
      h("hr"),
      s.lines.map((l) => [h("div", {}, l.product_name), line(qtyText(l.qty) + " x " + money(l.unit_price), money(l.line_total))]),
      adjustment(s) ? line("Agreed price adjustment", signedMoney(adjustment(s))) : null,
      h("hr"),
      h("div", { class: "line tot" }, h("span", {}, s.is_credit_note ? "REFUND" : "TOTAL"), h("span", {}, money(s.total))),
      line(s.status === "credit" ? "Balance due" : "Paid by", s.status === "credit" ? money(s.total) : payText(s)),
      s.mpesa_receipt ? line("M-Pesa code", s.mpesa_receipt) : null,
      h("hr"),
      h("div", { class: "c" }, "Thank you")
    );
    window.print();
  }

  async function doAction(btn, fn) {
    btn.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
  }

  // ---------- Sell ----------
  async function viewSell() {
    const products = (await api("/products")).filter((p) => p.active);
    const cart = new Map();
    const st = { channel: "counter", pay: "cash", busy: false };

    const amount = h("div", { class: "amount" }, "KES 0");
    const label = h("div", { class: "label" }, "Total");
    const charge = h("button", { class: "btn", type: "submit", disabled: true }, "Add items");

    const f = {
      vehicle: h("input", { id: "f-veh", autocapitalize: "characters", maxlength: "20" }),
      driver: h("input", { id: "f-drv", maxlength: "80" }),
      name: h("input", { id: "f-name", maxlength: "120" }),
      phone: h("input", { id: "f-phone", type: "tel", inputmode: "tel", placeholder: "0712345678", autocomplete: "off" }),
      pin: h("input", { id: "f-pin", autocapitalize: "characters", maxlength: "11", placeholder: "A123456789Z" }),
      date: h("input", { id: "f-date", type: "date", value: eatToday(), max: eatToday(), min: addDays(eatToday(), -60) }),
      code: h("input", { id: "f-code", autocapitalize: "characters", autocomplete: "off", maxlength: "14", placeholder: "QKT1ABC234" }),
    };
    const nameLabel = h("label", { for: "f-name" }, "Customer name");
    const truckBox = h("div", { class: "grid2" },
      h("div", {}, h("label", { for: "f-veh" }, "Vehicle registration"), f.vehicle),
      h("div", {}, h("label", { for: "f-drv" }, "Driver (optional)"), f.driver));
    const codeBox = h("div", {}, h("label", { for: "f-code" }, "M-Pesa code from the SMS"), f.code,
      h("p", { class: "muted small" }, "Check the payment SMS on your phone, then type the 10-character code."));
    const agreed = isAdmin() ? h("input", { id: "f-agreed", inputmode: "decimal", autocomplete: "off", placeholder: "Leave empty to use the list price" }) : null;
    const agreedBox = agreed ? h("div", {}, h("label", { for: "f-agreed" }, "Agreed amount (KES, optional)"), agreed,
      h("p", { class: "muted small" }, "If you and the customer agreed a different total, type it here. It is what you record as received or owed.")) : null;
    const dateNote = h("p", { class: "small", hidden: true });
    const dateBox = isAdmin() ? h("div", {}, h("label", { for: "f-date" }, "Date of sale"), f.date, dateNote) : null;
    const phoneBox = h("div", {}, h("label", { for: "f-phone" }, "Phone number (optional)"), f.phone);
    const pinBox = h("div", {}, h("label", { for: "f-pin" }, "Customer PIN (optional)"), f.pin);
    const nameRow = h("div", { class: "grid2" }, h("div", {}, nameLabel, f.name), phoneBox);
    const custBox = h("div", {}, nameRow, pinBox);

    const segChannel = h("div", { class: "seg", role: "group", "aria-label": "Sale type" });
    const segPay = h("div", { class: "seg", role: "group", "aria-label": "Payment" });
    const mkSeg = (box, opts, key, onPick) => {
      opts.forEach(([val, text]) => {
        box.append(h("button", { type: "button", "data-val": val, onclick: () => { st[key] = val; onPick(); refresh(); } }, text));
      });
    };
    mkSeg(segChannel, [["counter", "Counter"], ["truck", "Truck"]], "channel", () => { st.pay = st.channel === "truck" ? "mpesa" : "cash"; });
    mkSeg(segPay, [["cash", "Cash"], ["mpesa", "M-Pesa"], ["credit", "Pay later"]], "pay", () => {});

    const rows = products.map((p) => {
      const input = h("input", { type: "text", inputmode: "decimal", value: "0", "aria-label": "Quantity of " + p.name });
      const minus = h("button", { type: "button", "aria-label": "Remove one " + p.name }, "−");
      const plus = h("button", { type: "button", "aria-label": "Add one " + p.name }, "+");
      const root = h("div", { class: "item" },
        h("div", { class: "item-name" }, p.name),
        h("div", { class: "item-meta" }, money(p.price) + " each, " + qtyText(p.stock_qty) + " in stock"),
        h("div", { class: "stepper" }, minus, input, plus));
      const set = (q) => {
        q = Math.max(0, Math.min(Number(q) || 0, Number(p.stock_qty)));
        q = Math.round(q * 1000) / 1000;
        if (q > 0) cart.set(p.id, q); else cart.delete(p.id);
        input.value = String(q);
        refresh();
      };
      minus.onclick = () => set((cart.get(p.id) || 0) - 1);
      plus.onclick = () => set((cart.get(p.id) || 0) + 1);
      input.onchange = () => set(input.value);
      p._root = root; p._minus = minus; p._plus = plus;
      return root;
    });

    function total() {
      let t = 0;
      products.forEach((p) => { t += Number(p.price) * (cart.get(p.id) || 0); });
      return Math.round(t * 100) / 100;
    }

    function refresh() {
      segChannel.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.val === st.channel)));
      segPay.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.val === st.pay)));
      if (dateBox) {
        const late = f.date.value && f.date.value !== eatToday();
        dateNote.hidden = !late;
        dateNote.textContent = late ? "This will be recorded as sold on " + shortDate(f.date.value) + ", and marked as entered late in the activity log." : "";
      }
      truckBox.hidden = st.channel !== "truck";
      codeBox.hidden = st.pay !== "mpesa";
      custBox.hidden = !(st.channel === "truck" || st.pay !== "cash");
      phoneBox.hidden = st.pay !== "credit";
      nameRow.className = st.pay === "credit" ? "grid2" : "";
      nameLabel.textContent = st.pay === "credit" ? "Customer name (required)" : "Customer name (optional)";
      products.forEach((p) => {
        const q = cart.get(p.id) || 0;
        p._root.classList.toggle("has-qty", q > 0);
        p._minus.disabled = q <= 0;
        p._plus.disabled = q >= Number(p.stock_qty);
      });
      const t = total();
      const ready =
        t > 0 &&
        (st.channel !== "truck" || f.vehicle.value.trim() !== "") &&
        (st.pay !== "mpesa" || MPESA_RE.test(cleanCode(f.code.value))) &&
        (st.pay !== "credit" || f.name.value.trim() !== "");
      label.textContent = st.pay === "credit" ? "Customer owes" : "Total";
      const ag = agreed ? agreed.value.trim() : "";
      const useAg = /^\d{1,12}(\.\d{1,2})?$/.test(ag) && Number(ag) > 0;
      amount.textContent = money(useAg ? Number(ag) : t);
      charge.textContent = t <= 0 ? "Add items" : st.pay === "cash" ? "Take cash" : st.pay === "mpesa" ? "Save M-Pesa sale" : "Save as owed";
      charge.disabled = !ready || st.busy;
    }
    Object.values(f).forEach((i) => i.addEventListener("input", refresh));
    if (agreed) agreed.addEventListener("input", refresh);

    const form = h("form", { class: "stack", novalidate: true, onsubmit: async (e) => {
      e.preventDefault();
      if (st.busy || charge.disabled) return;
      st.busy = true; refresh();
      try {
        const body = {
          channel: st.channel,
          payment_method: st.pay,
          items: [...cart.entries()].map(([product_id, qty]) => ({ product_id, qty: String(qty) })),
          mpesa_code: st.pay === "mpesa" ? cleanCode(f.code.value) : "",
          agreed_total: agreed && agreed.value.trim() ? agreed.value.trim() : null,
          sale_date: dateBox && f.date.value && f.date.value !== eatToday() ? f.date.value : null,
          customer_name: f.name.value.trim(),
          customer_pin: f.pin.value.trim(),
          customer_phone: st.pay === "credit" ? f.phone.value.trim() : "",
          vehicle_reg: st.channel === "truck" ? f.vehicle.value.trim() : "",
          driver_name: st.channel === "truck" ? f.driver.value.trim() : "",
        };
        const sale = await api("/sales", { method: "POST", body });
        $("view").replaceChildren(saleDone(sale));
        window.scrollTo(0, 0);
      } catch (x) {
        toast(x.message, true);
        st.busy = false; refresh();
      }
    } },
      h("div", {}, h("div", { class: "sect-title" }, "Sale type"), segChannel),
      h("div", {}, h("div", { class: "sect-title" }, "Payment"), segPay),
      dateBox, truckBox, codeBox, custBox,
      h("div", { class: "sect-title" }, "Items"),
      rows.length ? rows : h("p", { class: "empty" }, "No products yet. Add one on the Stock tab."),
      agreedBox,
      h("div", { class: "chargebar" }, h("div", {}, label, amount), charge));
    refresh();
    return form;
  }

  // result screen after a sale is saved
  function saleDone(s) {
    const owed = s.status === "credit";
    return h("div", { class: "panel result" },
      h("h2", {}, owed ? "Saved as owed" : "Paid"),
      h("div", { class: "big" }, money(s.total)),
      h("p", { class: "muted" }, saleLabel(s) + (owed ? ", " + s.customer_name + " owes this" : s.mpesa_receipt ? ", M-Pesa " + s.mpesa_receipt : ", cash")),
      h("div", { class: "btn-row" },
        h("button", { class: "btn", onclick: () => printReceipt(s) }, "Print receipt"),
        h("button", { class: "btn btn-primary", onclick: () => go("sell") }, "New sale")));
  }

  // ---------- Sales ----------
  async function viewSales(startFilter) {
    const all = await api("/sales?limit=200");
    const anyOwed = all.some((s) => s.status === "credit");
    let filter = startFilter || (anyOwed ? "owing" : "all");
    const list = h("ul", { class: "list" });
    const chips = h("div", { class: "chips", role: "group", "aria-label": "Filter sales" });
    const FILTERS = [["owing", "Owing"], ["paid", "Paid"], ["all", "All"]];
    const match = (s) => filter === "all" || (filter === "paid" ? s.status === "paid" || s.status === "reversed" : s.status === "credit");
    function draw() {
      chips.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === filter)));
      const rows = all.filter(match);
      list.replaceChildren(...(rows.length ? rows.map((s) =>
        h("li", {}, h("button", { class: "rowbtn", onclick: () => openSale(s.id) },
          h("span", { class: "title" }, who(s)), h("span", { class: "amt" }, money(s.total)),
          h("span", { class: "sub" }, saleLabel(s) + ", " + fmtTime(s.paid_at || s.created_at)), badge(s.status)))
      ) : [h("li", { class: "empty" }, filter === "owing" ? "Nobody owes you anything." : "Nothing here yet.")]));
    }
    FILTERS.forEach(([k, t]) => chips.append(h("button", { class: "chip", "data-f": k, onclick: () => { filter = k; draw(); } }, t)));
    draw();
    return h("div", {}, h("h2", {}, "Sales"), h("p", { class: "muted small" }, "The latest 200. Tap one to see it, mark it paid, print it or reverse it."), chips, list);
  }

  async function openSale(id) {
    try {
      const s = await api("/sales/" + id);
      const reason = h("input", { id: "cn-reason", placeholder: "Why is this being reversed?", maxlength: "255" });
      const body = [
        h("div", { class: "row" }, h("strong", {}, saleLabel(s)), badge(s.status)),
        h("p", { class: "muted small" }, who(s) + ", " + fmtTime(s.paid_at || s.created_at) + (s.customer_phone ? ", " + s.customer_phone : "") + (s.driver_name ? ", driver " + s.driver_name : "")),
        h("div", { class: "panel" }, s.lines.map((l) => h("div", { class: "kv" }, h("span", {}, qtyText(l.qty) + " x " + l.product_name), h("strong", {}, money(l.line_total)))),
          adjustment(s) ? h("div", { class: "kv" }, h("span", {}, "Agreed price adjustment"), h("strong", {}, signedMoney(adjustment(s)))) : null,
          h("div", { class: "kv" }, h("span", {}, "Total"), h("strong", {}, money(s.total)))),
        h("p", { class: "small" }, payText(s) + (s.mpesa_receipt ? ", code " + s.mpesa_receipt : "")),
        s.reason ? h("p", { class: "small muted" }, "Reason: " + s.reason) : null,
      ];
      body.push(h("div", { class: "btn-row" }, h("button", { class: "btn", onclick: () => printReceipt(s) }, "Print receipt")));

      if (s.status === "credit" && canSell()) {
        let method = "cash";
        const code = h("input", { id: "mp-code", autocapitalize: "characters", autocomplete: "off", maxlength: "14", placeholder: "QKT1ABC234" });
        const codeBox = h("div", { hidden: true }, h("label", { for: "mp-code" }, "M-Pesa code from the SMS"), code);
        const paidOn = h("input", { id: "mp-date", type: "date", value: eatToday(), max: eatToday(), min: addDays(eatToday(), -60) });
        const paidOnBox = isAdmin() ? h("div", {}, h("label", { for: "mp-date" }, "Date they paid"), paidOn) : null;
        const seg = h("div", { class: "seg", role: "group", "aria-label": "How did they pay" });
        const paint = () => { seg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.val === method))); codeBox.hidden = method !== "mpesa"; };
        [["cash", "Cash"], ["mpesa", "M-Pesa"]].forEach(([v, t]) => seg.append(h("button", { type: "button", "data-val": v, onclick: () => { method = v; paint(); } }, t)));
        paint();
        body.push(h("div", { class: "sect-title" }, "They have paid"), seg, codeBox, paidOnBox,
          h("div", { class: "btn-row" }, h("button", { class: "btn btn-primary", onclick: (e) => doAction(e.target, async () => {
            const c = cleanCode(code.value);
            if (method === "mpesa" && !MPESA_RE.test(c)) throw new Error("Type the 10-character M-Pesa code from the SMS");
            await api("/sales/" + s.id + "/mark-paid", { method: "POST", body: { method, mpesa_code: method === "mpesa" ? c : "", paid_on: paidOnBox && paidOn.value && paidOn.value !== eatToday() ? paidOn.value : null } });
            toast("Marked as paid");
            $("dlg").close(); go("sales");
          }) }, "Mark as paid")));
      }
      if (isAdmin() && (s.status === "paid" || s.status === "credit") && !s.is_credit_note) {
        const owed = s.status === "credit";
        body.push(h("div", { class: "sect-title" }, owed ? "Cancel this sale" : "Reverse this sale"),
          h("p", { class: "muted small" }, (owed ? "Cancels the debt" : "Gives the money back") + " and puts the goods back in stock. The original sale stays on record."),
          reason,
          h("div", { class: "btn-row" }, h("button", { class: "btn btn-danger", onclick: (e) => doAction(e.target, async () => {
            const note = await api("/sales/" + s.id + "/credit-note", { method: "POST", body: { reason: reason.value.trim() } });
            toast("Credit note #" + note.invoice_no + " issued");
            $("dlg").close(); go("sales");
          }) }, "Issue credit note")));
      }
      openDialog("Sale details", ...body);
    } catch (e) { toast(e.message, true); }
  }

  // ---------- Money (cashflow and earnings) ----------
  const addDays = (iso, n) => { const d = new Date(iso + "T00:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
  const monday = (iso) => addDays(iso, -((new Date(iso + "T00:00:00Z").getUTCDay() + 6) % 7)); // weeks run Monday to Sunday
  const shortDate = (iso) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-KE", { timeZone: "UTC", weekday: "short", day: "numeric", month: "short" });

  async function viewMoney() {
    const out = h("div", { class: "stack" });
    const today = eatToday();
    const PERIODS = [
      ["today", "Today", () => [today, today]],
      ["week", "This week", () => [monday(today), today]],
      ["lastweek", "Last week", () => [addDays(monday(today), -7), addDays(monday(today), -1)]],
      ["month", "This month", () => [today.slice(0, 8) + "01", today]],
      ["custom", "Pick dates", null],
    ];
    let period = "today";
    const from = h("input", { type: "date", id: "m-from", value: today, max: today });
    const to = h("input", { type: "date", id: "m-to", value: today, max: today });
    const range = h("div", { class: "grid2", hidden: true }, h("div", {}, h("label", { for: "m-from" }, "From"), from), h("div", {}, h("label", { for: "m-to" }, "To"), to));
    const chips = h("div", { class: "chips", role: "group", "aria-label": "Period" });
    const report = h("div", { class: "stack" });
    const expBox = h("div", {});

    const num = (title, value, sub, cls) => h("div", { class: "panel" }, h("div", { class: "muted small" }, title), h("div", { class: "stat-sm " + (cls || "") }, value), sub ? h("div", { class: "muted small" }, sub) : null);

    async function load() {
      if (!sees()) return;
      let [a, b] = [from.value, to.value];
      const p = PERIODS.find((x) => x[0] === period);
      if (p[2]) [a, b] = p[2]();
      if (!a || !b) return;
      try {
        const [r, ex] = await Promise.all([
          api("/reports/money?start=" + a + "&end=" + b),
          api("/expenses?start=" + a + "&end=" + b + "&limit=100"),
        ]);
        const net = Number(r.net_cash);
        const earn = Number(r.earnings);
        fill(report,
          h("div", { class: "panel hero" }, h("div", { class: "muted small" }, "Cash you kept (money in minus money out)"),
            h("div", { class: "stat " + (net < 0 ? "neg" : "pos") }, money(r.net_cash))),
          h("div", { class: "cards" },
            num("Money in", money(r.money_in.total), "Cash " + money(r.money_in.cash) + ", M-Pesa " + money(r.money_in.mpesa)),
            num("Money out", money(Number(r.expenses.total) + Number(r.refunds)),
              "Electricity " + money(r.expenses.by_category.electricity) + ", repairs " + money(r.expenses.by_category.repairs) + (Number(r.refunds) ? ", refunds " + money(r.refunds) : "")),
            num("Sold", money(r.sales.total), r.sales.count + " sales (counts what is still owed)"),
            num("Earnings", money(r.earnings), "Sold minus electricity and repairs", earn < 0 ? "neg" : "pos")),
          h("div", { class: "panel" }, h("h3", {}, "Owed to you"),
            h("div", { class: "stat-sm" }, money(r.owed.total)),
            r.owed.customers.length ? r.owed.customers.map((c) => h("div", { class: "kv" },
              h("span", {}, c.name + (c.phone ? " (" + c.phone + ")" : ""), h("span", { class: "muted small" }, " since " + fmtTime(c.since).split(",")[0])), h("strong", {}, money(c.total))))
              : h("p", { class: "muted small" }, "Nobody owes you anything."),
            r.owed.customers.length ? h("div", { class: "btn-row" }, h("button", { class: "btn", onclick: () => go("sales") }, "Open the Sales tab to mark them paid")) : null),
          r.days.length > 1 ? h("div", { class: "panel" }, h("h3", {}, "Day by day"),
            r.days.slice().reverse().map((d) => h("div", { class: "kv" }, h("span", {}, shortDate(d.date), h("span", { class: "muted small" }, " sold " + money(d.sales))),
              h("strong", { class: Number(d.net_cash) < 0 ? "neg" : "" }, money(d.net_cash))))) : null,
          r.mpesa.length ? h("div", { class: "panel" }, h("h3", {}, "M-Pesa payments"),
            h("p", { class: "muted small" }, "Compare these codes with your M-Pesa statement to catch a wrong or made-up code."),
            r.mpesa.map((m) => h("div", { class: "kv" }, h("span", {}, m.code, h("span", { class: "muted small" }, " " + fmtTime(m.time) + (m.customer ? ", " + m.customer : ""))), h("strong", {}, money(m.amount))))) : null);
        drawExpenses(ex);
      } catch (e) { report.replaceChildren(h("p", { class: "error" }, e.message)); }
    }

    function drawExpenses(list) {
      fill(expBox, h("h3", {}, "Electricity and repairs"),
        list.length ? list.map((x) => h("div", { class: "kv" + (x.voided_at ? " voided" : "") },
          h("span", {}, (x.category === "electricity" ? "Electricity" : "Repairs") + ", " + shortDate(x.spent_on), x.note ? h("span", { class: "muted small" }, " " + x.note) : null,
            x.voided_at ? h("span", { class: "muted small" }, " (voided: " + x.void_reason + ")") : null),
          h("span", {}, h("strong", {}, money(x.amount)),
            isAdmin() && !x.voided_at ? h("button", { class: "linkbtn", onclick: () => voidDialog(x) }, "Void") : null)))
          : h("p", { class: "muted small" }, "None in this period."));
    }

    function voidDialog(x) {
      const why = h("input", { id: "vd-why", maxlength: "255", placeholder: "For example: entered twice" });
      openDialog("Void this expense",
        h("p", {}, (x.category === "electricity" ? "Electricity" : "Repairs") + ", " + money(x.amount)),
        h("p", { class: "muted small" }, "It stays on record but no longer counts in the numbers."),
        h("label", { for: "vd-why" }, "Reason"), why,
        h("div", { class: "btn-row" }, h("button", { class: "btn btn-danger", onclick: (e) => doAction(e.target, async () => {
          await api("/expenses/" + x.id + "/void", { method: "POST", body: { reason: why.value.trim() } });
          $("dlg").close(); toast("Voided"); load();
        }) }, "Void expense")));
    }

    PERIODS.forEach(([k, t]) => chips.append(h("button", { class: "chip", "data-p": k, onclick: () => { period = k; paint(); load(); } }, t)));
    const paint = () => { chips.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.p === period))); range.hidden = period !== "custom"; };
    from.onchange = load; to.onchange = load;

    // add an expense (owner only)
    let cat = "electricity";
    const segCat = h("div", { class: "seg", role: "group", "aria-label": "Kind of cost" });
    const paintCat = () => segCat.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.val === cat)));
    [["electricity", "Electricity"], ["repairs", "Repairs"]].forEach(([v, t]) => segCat.append(h("button", { type: "button", "data-val": v, onclick: () => { cat = v; paintCat(); } }, t)));
    paintCat();
    const exAmt = h("input", { id: "ex-amt", inputmode: "decimal", placeholder: "0" });
    const exDate = h("input", { id: "ex-date", type: "date", value: today, max: today });
    const exNote = h("input", { id: "ex-note", maxlength: "255", placeholder: "For example: token, pump belt" });
    const addBox = isAdmin() ? h("div", { class: "panel" }, h("h3", {}, "Add a cost"), segCat,
      h("div", { class: "grid2" }, h("div", {}, h("label", { for: "ex-amt" }, "Amount (KES)"), exAmt), h("div", {}, h("label", { for: "ex-date" }, "Date"), exDate)),
      h("label", { for: "ex-note" }, "Note (optional)"), exNote,
      h("div", { class: "btn-row" }, h("button", { class: "btn btn-primary", onclick: (e) => doAction(e.target, async () => {
        await api("/expenses", { method: "POST", body: { category: cat, amount: exAmt.value.trim(), spent_on: exDate.value || null, note: exNote.value.trim() } });
        exAmt.value = ""; exNote.value = ""; toast("Saved"); load();
      }) }, "Save cost"))) : null;

    // close the till (whoever takes cash)
    const counted = h("input", { id: "counted", type: "text", inputmode: "decimal", placeholder: "0" });
    const closeOut = h("div", {});
    const closeBox = canSell() ? h("div", { class: "panel" },
      h("h3", {}, "Close the till"),
      h("p", { class: "muted small" }, "Count the cash you hold for today and enter it. The system compares it with the cash you took in, minus cash refunded."),
      h("label", { for: "counted" }, "Cash counted (KES)"), counted,
      h("div", { class: "btn-row" }, h("button", { class: "btn btn-primary", onclick: (e) => doAction(e.target, async () => {
        const r = await api("/reports/cash-close", { method: "POST", body: { counted_cash: counted.value.trim() || "0", business_date: today } });
        const v = Number(r.variance);
        closeOut.replaceChildren(h("div", { class: "kv" }, h("span", {}, "Expected"), h("strong", {}, money(r.expected_cash))),
          h("div", { class: "kv" }, h("span", {}, "Counted"), h("strong", {}, money(r.counted_cash))),
          h("div", { class: "kv" }, h("span", {}, "Difference"), h("strong", { class: v === 0 ? "" : "error" }, (v > 0 ? "+" : "") + money(r.variance))));
      }) }, "Save cash count")), closeOut) : null;

    paint();
    fill(out, h("h2", {}, "Money"), sees() ? [chips, range, report, addBox, h("div", { class: "panel" }, expBox)] : h("p", { class: "muted" }, "The owner sees the money reports."), closeBox);
    load();
    return out;
  }

  // ---------- Stock ----------
  async function viewStock() {
    const products = await api("/products");
    const list = h("ul", { class: "list" }, products.map((p) =>
      h("li", {}, h("button", { class: "rowbtn", disabled: !isAdmin(), onclick: () => productDialog(p) },
        h("span", { class: "title" }, p.name + (p.active ? "" : " (hidden)")), h("span", { class: "amt" }, qtyText(p.stock_qty) + " " + p.unit),
        h("span", { class: "sub" }, money(p.price) + " each, " + p.sku), h("span", {})))));
    return h("div", {}, h("div", { class: "row" }, h("h2", {}, "Stock"),
      isAdmin() ? h("button", { class: "btn btn-primary", onclick: () => newProductDialog() }, "New product") : null),
      products.length ? list : h("p", { class: "empty" }, "No products yet."),
      isAdmin() ? h("p", { class: "muted small" }, "Tap a product to add stock, correct a count or change its price.") : null);
  }

  function newProductDialog() {
    const f = { sku: h("input", { id: "np-sku", maxlength: "32" }), name: h("input", { id: "np-name", maxlength: "120" }), unit: h("input", { id: "np-unit", value: "unit", maxlength: "16" }), price: h("input", { id: "np-price", inputmode: "decimal" }) };
    openDialog("New product",
      h("label", { for: "np-name" }, "Name"), f.name,
      h("label", { for: "np-sku" }, "Short code (for example JERRY20)"), f.sku,
      h("div", { class: "grid2" }, h("div", {}, h("label", { for: "np-unit" }, "Sold by"), f.unit), h("div", {}, h("label", { for: "np-price" }, "Price (KES)"), f.price)),
      h("div", { class: "btn-row" }, h("button", { class: "btn btn-primary", onclick: (e) => doAction(e.target, async () => {
        await api("/products", { method: "POST", body: { sku: f.sku.value.trim(), name: f.name.value.trim(), unit: f.unit.value.trim() || "unit", price: f.price.value.trim() } });
        $("dlg").close(); toast("Product added"); go("stock");
      }) }, "Add product")));
  }

  function productDialog(p) {
    const add = h("input", { id: "pd-add", inputmode: "decimal", placeholder: "0" });
    const fix = h("input", { id: "pd-fix", inputmode: "decimal", placeholder: "For example -2 or 5" });
    const note = h("input", { id: "pd-note", maxlength: "80", placeholder: "Why? (optional)" });
    const price = h("input", { id: "pd-price", inputmode: "decimal", value: String(Number(p.price)) });
    const adjust = (reason, field) => async (e) => doAction(e.target, async () => {
      await api("/stock/adjust", { method: "POST", body: { product_id: p.id, qty_change: field.value.trim(), reason, note: note.value.trim() } });
      $("dlg").close(); toast("Stock updated"); go("stock");
    });
    openDialog(p.name,
      h("p", { class: "muted" }, qtyText(p.stock_qty) + " " + p.unit + " in stock, " + money(p.price) + " each"),
      h("label", { for: "pd-add" }, "Add stock that arrived"), add,
      h("div", { class: "btn-row" }, h("button", { class: "btn btn-primary", onclick: adjust("restock", add) }, "Add stock")),
      h("label", { for: "pd-fix" }, "Correct the count (use a minus to remove)"), fix,
      h("label", { for: "pd-note" }, "Note"), note,
      h("div", { class: "btn-row" }, h("button", { class: "btn", onclick: adjust("adjustment", fix) }, "Save correction")),
      h("div", { class: "sect-title" }, "Price and visibility"),
      h("label", { for: "pd-price" }, "Price (KES)"), price,
      h("div", { class: "btn-row" },
        h("button", { class: "btn", onclick: (e) => doAction(e.target, async () => { await api("/products/" + p.id, { method: "PATCH", body: { price: price.value.trim() } }); $("dlg").close(); toast("Price saved"); go("stock"); }) }, "Save price"),
        h("button", { class: "btn", onclick: (e) => doAction(e.target, async () => { await api("/products/" + p.id, { method: "PATCH", body: { active: !p.active } }); $("dlg").close(); go("stock"); }) }, p.active ? "Hide from Sell" : "Show on Sell")));
  }

  // ---------- More ----------
  async function viewMore() {
    const cur = h("input", { id: "pw-cur", type: "password", autocomplete: "current-password" });
    const nw = h("input", { id: "pw-new", type: "password", autocomplete: "new-password" });
    const verifyOut = h("p", { class: "small" });
    const auditBox = h("ul", { class: "list" });

    const sections = [
      h("h2", {}, "More"),
      h("div", { class: "panel" }, h("h3", {}, "Change password"),
        h("label", { for: "pw-cur" }, "Current password"), cur,
        h("label", { for: "pw-new" }, LOCAL ? "New password (6 or more characters)" : "New password (10 or more characters, letters and digits)"), nw,
        h("div", { class: "btn-row" }, h("button", { class: "btn btn-primary", onclick: (e) => doAction(e.target, async () => {
          await api("/auth/change-password", { method: "POST", body: { current_password: cur.value, new_password: nw.value } });
          toast("Password changed. Sign in again.");
          signOut();
        }) }, "Change password"))),
    ];
    if (sees()) {
      sections.push(h("div", { class: "panel" }, h("h3", {}, "Activity log"),
        h("p", { class: "muted small" }, "Every sale, price change and sign-in is recorded in a chain. If anyone edits the history behind your back, this check fails."),
        h("div", { class: "btn-row" }, h("button", { class: "btn", onclick: (e) => doAction(e.target, async () => {
          const r = await api("/audit/verify");
          verifyOut.className = "small " + (r.ok ? "" : "error");
          verifyOut.textContent = r.ok ? "The log is intact. " + r.checked + " entries checked." : "The log has been tampered with. First bad entry: " + r.first_bad_id + ".";
          const rows = await api("/audit?limit=30");
          auditBox.replaceChildren(...rows.map((a) => h("li", {}, h("div", { class: "kv" }, h("span", {}, a.action.replaceAll("_", " ")), h("span", { class: "muted small" }, a.user + ", " + fmtTime(a.ts))))));
        }) }, "Check the log")), verifyOut, auditBox));
    }
    if (LOCAL) {
      sections.push(await LOCAL.backupPanel({ h, toast, doAction, fmtTime, go }));
    } else if (isAdmin()) {
      const bOut = h("p", { class: "small" });
      const showStatus = (s) => {
        const to = s.email_configured ? "Emailed every Sunday at 8pm to " + s.email_to.join(", ") + "." : "Email is not set up yet, so backups are only saved on this computer.";
        const last = s.last ? " Last backup: " + fmtTime(s.last.ts) + (s.last.action === "backup_failed" ? " (it FAILED, check the settings)." : ".") : " No backup has been made yet.";
        bOut.textContent = to + last;
        bOut.className = "small" + (s.last && s.last.action === "backup_failed" ? " error" : "");
      };
      api("/backup/status").then(showStatus).catch(() => {});
      sections.push(h("div", { class: "panel" }, h("h3", {}, "Weekly backup"),
        h("p", { class: "muted small" }, "Every Sunday evening the system saves all your sales, costs and stock as Excel-ready files and emails them to you. Keep those emails: they are your backup."),
        bOut,
        h("div", { class: "btn-row" }, h("button", { class: "btn", onclick: (e) => doAction(e.target, async () => {
          const r = await api("/backup/run", { method: "POST" });
          if (r.error) throw new Error(r.error);
          toast(r.emailed_to.length ? "Backup emailed to " + r.emailed_to.join(", ") : "Backup saved on this computer");
          showStatus(await api("/backup/status"));
        }) }, "Back up now"))));
    }
    sections.push(h("div", { class: "btn-row" }, h("button", { class: "btn btn-danger", onclick: signOut }, "Sign out")));
    return h("div", { class: "stack" }, sections);
  }

  // ---------- start ----------
  (async () => {
    if (LOCAL) {
      try { if ((await LOCAL.status()).signed_in) { await boot(); return; } } catch (e) { /* fall through to sign in */ }
      showLogin();
      return;
    }
    if (token) {
      try { await boot(); return; } catch (e) { /* token expired */ }
    }
    showLogin();
  })();
})();
