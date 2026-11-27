import json, os, re
from datetime import date, datetime, timedelta, timezone

EAT = timezone(timedelta(hours=3))
HERE = os.path.dirname(__file__)


def eat_day(ts):
    t = datetime.fromisoformat(ts[:19]).replace(tzinfo=timezone.utc).astimezone(EAT)
    return t.date().isoformat()


def norm(v, key=None):
    """Make results comparable: timestamps become Kenya dates, numbers become canonical strings."""
    if isinstance(v, dict):
        return {k: norm(x, k) for k, x in v.items() if k not in ("detail_raw",)}
    if isinstance(v, list):
        return [norm(x, key) for x in v]
    if key in ("created_at", "paid_at", "time", "since", "ts", "voided_at") and isinstance(v, str):
        return eat_day(v)
    if key in ("price", "stock_qty", "qty", "unit_price", "line_total", "total", "amount") and isinstance(v, str):
        return f"{float(v):.3f}"
    return v


def resolve(x, today, ids):
    if isinstance(x, str):
        m = re.fullmatch(r"\$(ago|ahead):(\d+)", x)
        if m:
            d = today - timedelta(days=int(m[2])) if m[1] == "ago" else today + timedelta(days=int(m[2]))
            return d.isoformat()
        return re.sub(r"@(\w+)", lambda mm: str(ids[mm[1]]), x) if "@" in x and x.startswith("@") or "/@" in x else x
    if isinstance(x, dict):
        return {k: resolve(v, today, ids) for k, v in x.items()}
    if isinstance(x, list):
        return [resolve(v, today, ids) for v in x]
    return x


def fix_ids(body, ids):
    # product_id given as "@p1" must become an integer
    if isinstance(body, dict):
        for k, v in list(body.items()):
            if k == "product_id" and isinstance(v, str) and v.startswith("@"):
                body[k] = ids[v[1:]]
            else:
                fix_ids(v, ids)
    elif isinstance(body, list):
        for v in body:
            fix_ids(v, ids)
    return body


def run(call, today):
    steps = json.load(open(os.path.join(HERE, "parity_scenario.json")))
    ids, out = {}, []
    for i, s in enumerate(steps):
        path = resolve(s["path"], today, ids)
        body = fix_ids(resolve(s.get("body"), today, ids), ids) if s.get("body") is not None else None
        status, data = call(s["m"], path, body)
        if s.get("label") and isinstance(data, dict) and "id" in data:
            ids[s["label"]] = data["id"]
        rec = {"step": i, "path": re.sub(r"/\d+", "/N", path), "status": 200 if status < 300 else status}  # 200 and 201 both mean "worked"
        if "expect" in s:
            rec["expected_ok"] = status == s["expect"]
        if s.get("detail") and isinstance(data, dict):
            rec["detail"] = data.get("detail") if isinstance(data.get("detail"), str) else "(validation)"
        if status < 300 and isinstance(data, dict):
            rec["body"] = norm(data)
        out.append(rec)
    week = (today - timedelta(days=6)).isoformat(); t = today.isoformat()
    finals = {}
    for name, path in [
        ("report_today", f"/reports/money?start={t}&end={t}"),
        ("report_week", f"/reports/money?start={week}&end={t}"),
        ("report_60", f"/reports/money?start={(today - timedelta(days=60)).isoformat()}&end={t}"),
        ("report_old", f"/reports/money?start={(today - timedelta(days=12)).isoformat()}&end={(today - timedelta(days=9)).isoformat()}"),
        ("sales", "/sales?limit=200"),
        ("sales_owing", "/sales?status=credit"),
        ("products", "/products"),
        ("expenses", f"/expenses?start={week}&end={t}"),
    ]:
        status, data = call("GET", path, None)
        finals[name] = {"status": 200 if status < 300 else status, "body": norm(data)}
    return {"steps": out, "final": finals}
