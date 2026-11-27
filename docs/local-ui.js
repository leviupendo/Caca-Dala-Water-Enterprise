"use strict";
/* Browser side of the free version: keeps the data in this phone's browser (IndexedDB),
   and provides login set-up, backup buttons and the Sunday reminder.
   Loaded before app.js, which picks up window.CDW_LOCAL. */
(() => {
  const E = window.CDWEngine;
  if (!E) return;

  // ---------- storage: IndexedDB, one record for the data and one for its revision ----------
  function idbStorage() {
    let dbp = null;
    const open = () => dbp || (dbp = new Promise((resolve, reject) => {
      const r = indexedDB.open("caca-dala", 1);
      r.onupgradeneeded = () => r.result.createObjectStore("kv");
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    }));
    const get = async (key) => {
      const db = await open();
      return new Promise((resolve, reject) => {
        const q = db.transaction("kv").objectStore("kv").get(key);
        q.onsuccess = () => resolve(q.result);
        q.onerror = () => reject(q.error);
      });
    };
    return {
      async load() { const s = await get("state"); return s || null; },
      async rev() { const r = await get("rev"); return r || 0; },
      async save(state) {
        const db = await open();
        await new Promise((resolve, reject) => {
          const tx = db.transaction("kv", "readwrite");
          tx.objectStore("kv").put(state, "state");
          tx.objectStore("kv").put(state.rev, "rev");
          tx.oncomplete = resolve;
          tx.onerror = () => reject(tx.error);
          tx.onabort = () => reject(tx.error || new Error("Could not save. The phone may be out of space."));
        });
      },
    };
  }

  // ---------- session lives in this tab only ----------
  const session = {
    get() { try { return Number(sessionStorage.getItem("cdw_s")) || 0; } catch (e) { return mem; } },
    set(v) { mem = v; try { sessionStorage.setItem("cdw_s", String(v)); } catch (e) { /* ignore */ } },
  };
  let mem = 0;

  const engine = E.createEngine({ storage: idbStorage(), now: () => new Date(), session, businessName: "Caca Dala Water Enterprise" });
  try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) { /* ignore */ }

  const eatToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "Africa/Nairobi" });
  const stamp = () => eatToday();

  // ---------- login screen tweaks ----------
  let setupMode = false;
  async function prepareLogin() {
    const st = await engine.status();
    setupMode = st.needs_setup;
    const u = document.getElementById("u");
    u.required = false; u.value = "owner"; u.hidden = true;
    const lab = document.querySelector('label[for="u"]'); if (lab) lab.hidden = true;
    const p = document.getElementById("p");
    p.autocomplete = setupMode ? "new-password" : "current-password";
    let p2 = document.getElementById("p2"), lab2 = document.getElementById("p2-label");
    if (setupMode && !p2) {
      lab2 = document.createElement("label"); lab2.id = "p2-label"; lab2.htmlFor = "p2"; lab2.textContent = "Type the password again";
      p2 = document.createElement("input"); p2.id = "p2"; p2.type = "password"; p2.autocomplete = "new-password";
      p.after(lab2, p2);
    }
    if (p2) { p2.hidden = !setupMode; p2.required = setupMode; p2.value = ""; }
    if (lab2) lab2.hidden = !setupMode;
    const form = document.getElementById("login-form");
    form.querySelector(".muted").textContent = setupMode
      ? "First time here. Choose a password (6 or more characters). You will use it each time you open the app."
      : "Type your password to open your sales and money.";
    form.querySelector("button").textContent = setupMode ? "Save password and start" : "Open";
    document.querySelector("#login-form label[for=p]").textContent = setupMode ? "Choose a password" : "Password";
    return setupMode;
  }
  const loginCheck = () => {
    if (!setupMode) return null;
    const p2 = document.getElementById("p2");
    return p2 && p2.value !== document.getElementById("p").value ? "The two passwords are not the same" : null;
  };

  // ---------- backups ----------
  function download(name, blob) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
  // returns true if the file was handed over (shared or downloaded)
  async function shareOrDownload(name, blob, title) {
    const file = new File([blob], name, { type: blob.type });
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      try { await navigator.share({ files: [file], title }); return true; }
      catch (e) { if (e && e.name === "AbortError") return false; }
    }
    download(name, blob);
    return true;
  }

  function daysSince(iso) { return iso ? (Date.now() - Date.parse(iso + "Z")) / 86400000 : Infinity; }
  function reminderText(last) {
    const age = daysSince(last);
    const sunday = new Date().toLocaleDateString("en-US", { timeZone: "Africa/Nairobi", weekday: "short" }) === "Sun";
    if (!last) return "You have not saved a backup yet. Go to More and save one, so your records are safe if this phone is lost.";
    if (age > 6.5) return "Your last backup is over a week old. Go to More and save this week's backup.";
    if (sunday && age > 0.85) return "It is Sunday: time to email yourself this week and save a backup (More).";
    return null;
  }
  async function reminder(UI) {
    const st = await engine.status();
    if (!st.has_data) return null;
    const t = reminderText(st.last_backup_at);
    return t ? UI.h("div", { class: "notice", role: "status" }, t) : null;
  }

  async function backupPanel(UI) {
    const { h, toast, doAction, fmtTime } = UI;
    const st = await engine.status();
    const email = h("input", { id: "bk-email", type: "email", autocomplete: "email", placeholder: "you@gmail.com", value: st.email || "" });
    const last = h("p", { class: "small" });
    const showLast = (iso) => { last.textContent = iso ? "Last backup saved: " + fmtTime(iso) + "." : "No backup saved yet."; };
    showLast(st.last_backup_at);
    const fileInput = h("input", { type: "file", accept: ".json,application/json", hidden: true, id: "bk-file" });
    const marked = async () => { await engine.markBackedUp(); showLast((await engine.status()).last_backup_at); };

    fileInput.addEventListener("change", async () => {
      const f = fileInput.files[0]; fileInput.value = "";
      if (!f) return;
      if (!confirm("Replace everything on this phone with the sales in this backup file? Do this only when moving to a new phone or after losing data.")) return;
      try { await engine.restore(await f.text()); toast("Backup restored"); UI.go("sales"); }
      catch (e) { toast(e.message, true); }
    });

    return h("div", { class: "panel" }, h("h3", {}, "Your backup"),
      h("p", { class: "muted small" }, "Your records are kept on this phone only. If the phone is lost or its browser data is cleared, a saved backup is the only way to get them back. Save one every Sunday and keep it in your email."),
      last,
      h("label", { for: "bk-email" }, "Your email address"), email,
      h("div", { class: "btn-row" },
        h("button", { class: "btn btn-primary", onclick: (e) => doAction(e.target, async () => {
          await engine.setEmail(email.value);
          const text = await engine.summaryText();
          const subj = "Caca Dala week " + stamp();
          let body = text; if (body.length > 1800) body = body.slice(0, 1780) + "\n...";
          window.location.href = "mailto:" + encodeURIComponent(email.value.trim()).replace(/%40/g, "@") + "?subject=" + encodeURIComponent(subj) + "&body=" + encodeURIComponent(body);
        }) }, "Email my week"),
        h("button", { class: "btn", onclick: (e) => doAction(e.target, async () => {
          await engine.setEmail(email.value);
          const ok = await shareOrDownload("caca-dala-backup-" + stamp() + ".json", new Blob([await engine.backupJson()], { type: "application/json" }), "Caca Dala backup");
          if (ok) { await marked(); toast("Backup saved. Send it to your email to keep it safe."); }
        }) }, "Save backup file"),
        h("button", { class: "btn", onclick: (e) => doAction(e.target, async () => {
          const zip = E.makeZip(await engine.csvFiles());
          const ok = await shareOrDownload("caca-dala-excel-" + stamp() + ".zip", new Blob([zip], { type: "application/zip" }), "Caca Dala Excel files");
          if (ok) toast("Excel files saved");
        }) }, "Save Excel files"),
        h("button", { class: "btn", onclick: () => fileInput.click() }, "Restore from backup file")),
      fileInput);
  }

  window.CDW_LOCAL = Object.assign(engine, { prepareLogin, loginCheck, backupPanel, reminder, _reminderText: reminderText });
})();
