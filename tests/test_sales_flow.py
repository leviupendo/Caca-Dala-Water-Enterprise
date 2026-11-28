from decimal import Decimal

from app.db import SessionLocal
from app.models import Product
from tests.conftest import login


def stock(pid):
    with SessionLocal() as db:
        return db.get(Product, pid).stock_qty


def cash_sale(client, cashier, pid, qty="1"):
    return client.post("/sales", headers=cashier, json={"channel": "counter", "payment_method": "cash", "items": [{"product_id": pid, "qty": qty}]})


def mpesa_sale(client, cashier, pid, qty="2", code="QKT1ABC234", channel="truck"):
    body = {"channel": channel, "payment_method": "mpesa", "mpesa_code": code, "items": [{"product_id": pid, "qty": qty}],
            "customer_name": "Mwangi Builders", "customer_pin": "P051234567K", "vehicle_reg": "kcb 123a", "driver_name": "Otieno"}
    if channel == "counter":
        body.pop("vehicle_reg")
    return client.post("/sales", headers=cashier, json=body)


def credit_sale(client, cashier, pid, qty="2", name="Mama Achieng"):
    return client.post("/sales", headers=cashier, json={
        "channel": "counter", "payment_method": "credit", "customer_name": name, "customer_phone": "0712345678",
        "items": [{"product_id": pid, "qty": qty}]})


def test_cash_jerrycan_sale_deducts_stock_and_is_recorded(client, cashier, products):
    r = cash_sale(client, cashier, products["JERRY20"], "4")
    assert r.status_code == 201, r.text
    sale = r.json()
    assert sale["status"] == "paid" and sale["invoice_no"] == 1 and sale["paid_at"]
    assert Decimal(sale["total"]) == Decimal("200.00")
    assert stock(products["JERRY20"]) == Decimal("96")


def test_invoice_numbers_run_in_sequence(client, cashier, products):
    nums = [cash_sale(client, cashier, products["JERRY20"]).json()["invoice_no"] for _ in range(3)]
    assert nums == [1, 2, 3]


def test_client_cannot_set_the_price(client, cashier, products):
    r = client.post("/sales", headers=cashier, json={"channel": "counter", "payment_method": "cash", "items": [{"product_id": products["JERRY20"], "qty": "1", "price": "0.01"}]})
    assert Decimal(r.json()["total"]) == Decimal("50.00")


def test_cannot_oversell(client, cashier, products):
    assert cash_sale(client, cashier, products["BULK1000"], "21").status_code == 409
    assert stock(products["BULK1000"]) == Decimal("20")


def test_truck_requires_vehicle(client, cashier, products):
    base = {"payment_method": "cash", "items": [{"product_id": products["BULK1000"], "qty": "1"}]}
    assert client.post("/sales", headers=cashier, json={**base, "channel": "truck"}).status_code == 422


def test_mpesa_sale_with_typed_code(client, cashier, products):
    r = mpesa_sale(client, cashier, products["BULK1000"], "2", code=" qkt1 abc234 ")
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["status"] == "paid" and s["mpesa_receipt"] == "QKT1ABC234" and s["invoice_no"] == 1
    assert s["vehicle_reg"] == "KCB 123A"
    assert stock(products["BULK1000"]) == Decimal("18")


def test_mpesa_code_is_required_and_checked(client, cashier, products):
    pid = products["BULK1000"]
    assert mpesa_sale(client, cashier, pid, code="").status_code == 422
    assert mpesa_sale(client, cashier, pid, code="TOOSHORT").status_code == 422
    assert mpesa_sale(client, cashier, pid, code="QKT1-ABC23").status_code == 422
    # a code on a cash sale is a mistake
    r = client.post("/sales", headers=cashier, json={"channel": "counter", "payment_method": "cash", "mpesa_code": "QKT1ABC234", "items": [{"product_id": products["JERRY20"], "qty": "1"}]})
    assert r.status_code == 422
    assert stock(pid) == Decimal("20")


def test_same_mpesa_code_cannot_be_used_twice(client, cashier, products):
    assert mpesa_sale(client, cashier, products["BULK1000"], "1").status_code == 201
    r = mpesa_sale(client, cashier, products["BULK1000"], "1")
    assert r.status_code == 409 and "already used on invoice #1" in r.json()["detail"]
    assert stock(products["BULK1000"]) == Decimal("19"), "the refused sale must not take stock"


def test_pay_later_sale_takes_stock_but_is_not_money_in(client, cashier, admin, products):
    r = credit_sale(client, cashier, products["JERRY20"], "4")
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["status"] == "credit" and s["paid_at"] is None and s["invoice_no"] == 1
    assert stock(products["JERRY20"]) == Decimal("96")
    rep = client.get("/reports/money", headers=admin).json()
    assert rep["money_in"]["total"] == "0.00" and rep["sales"]["total"] == "200.00"
    assert rep["owed"]["total"] == "200.00" and rep["owed"]["customers"][0]["name"] == "Mama Achieng"


def test_pay_later_needs_a_name(client, cashier, products):
    r = client.post("/sales", headers=cashier, json={"channel": "counter", "payment_method": "credit", "items": [{"product_id": products["JERRY20"], "qty": "1"}]})
    assert r.status_code == 422


def test_mark_paid_by_cash_and_by_mpesa(client, cashier, admin, products):
    a = credit_sale(client, cashier, products["JERRY20"], "2").json()
    b = credit_sale(client, cashier, products["JERRY20"], "3").json()
    r = client.post(f"/sales/{a['id']}/mark-paid", headers=cashier, json={"method": "cash"})
    assert r.status_code == 200 and r.json()["status"] == "paid" and r.json()["paid_at"]
    assert client.post(f"/sales/{a['id']}/mark-paid", headers=cashier, json={"method": "cash"}).status_code == 409
    assert client.post(f"/sales/{b['id']}/mark-paid", headers=cashier, json={"method": "mpesa"}).status_code == 422
    r = client.post(f"/sales/{b['id']}/mark-paid", headers=cashier, json={"method": "mpesa", "mpesa_code": "QLM2XYZ987"})
    assert r.status_code == 200 and r.json()["mpesa_receipt"] == "QLM2XYZ987" and r.json()["payment_method"] == "mpesa"
    rep = client.get("/reports/money", headers=admin).json()
    assert rep["money_in"] == {"cash": "100.00", "mpesa": "150.00", "total": "250.00"}
    assert rep["owed"]["total"] == "0.00"
    assert rep["sales"]["total"] == "250.00", "earnings count the sale once, not again when it is paid"


def test_mark_paid_cannot_reuse_a_code(client, cashier, products):
    mpesa_sale(client, cashier, products["BULK1000"], "1", code="QKT1ABC234")
    a = credit_sale(client, cashier, products["JERRY20"], "1").json()
    r = client.post(f"/sales/{a['id']}/mark-paid", headers=cashier, json={"method": "mpesa", "mpesa_code": "QKT1ABC234"})
    assert r.status_code == 409


def test_paid_sale_cannot_be_marked_paid(client, cashier, products):
    s = cash_sale(client, cashier, products["JERRY20"]).json()
    assert client.post(f"/sales/{s['id']}/mark-paid", headers=cashier, json={"method": "cash"}).status_code == 409


def test_credit_note_on_paid_sale_refunds_and_restocks(client, cashier, admin, products):
    sale = cash_sale(client, cashier, products["JERRY20"], "5").json()
    assert client.post(f"/sales/{sale['id']}/credit-note", headers=cashier, json={"reason": "Customer returned"}).status_code == 403
    r = client.post(f"/sales/{sale['id']}/credit-note", headers=admin, json={"reason": "Customer returned goods"})
    assert r.status_code == 201, r.text
    note = r.json()
    assert note["is_credit_note"] and note["original_sale_id"] == sale["id"] and note["invoice_no"] == 2 and note["paid_at"]
    assert stock(products["JERRY20"]) == Decimal("100")
    assert client.get(f"/sales/{sale['id']}", headers=admin).json()["status"] == "reversed"
    assert client.post(f"/sales/{sale['id']}/credit-note", headers=admin, json={"reason": "again please"}).status_code == 409
    rep = client.get("/reports/money", headers=admin).json()
    assert rep["money_in"]["total"] == "250.00" and rep["refunds"] == "250.00" and rep["net_cash"] == "0.00"
    assert rep["sales"]["total"] == "0.00"


def test_cancelling_an_owed_sale_is_not_a_refund(client, cashier, admin, products):
    s = credit_sale(client, cashier, products["JERRY20"], "2").json()
    r = client.post(f"/sales/{s['id']}/credit-note", headers=admin, json={"reason": "Customer refused the water"})
    assert r.status_code == 201 and r.json()["paid_at"] is None
    assert stock(products["JERRY20"]) == Decimal("100")
    rep = client.get("/reports/money", headers=admin).json()
    assert rep["refunds"] == "0.00" and rep["owed"]["total"] == "0.00" and rep["sales"]["total"] == "0.00"


def test_cashier_only_sees_own_sales(client, cashier, products):
    other = login(client, "cash2")
    sale = cash_sale(client, cashier, products["JERRY20"]).json()
    assert client.get(f"/sales/{sale['id']}", headers=other).status_code == 404
    assert client.get("/sales", headers=other).json() == []


def test_expenses_and_the_money_report(client, cashier, admin, auditor, products):
    cash_sale(client, cashier, products["JERRY20"], "4")                      # 200 cash
    mpesa_sale(client, cashier, products["BULK1000"], "1")                     # 2500 mpesa
    credit_sale(client, cashier, products["JERRY20"], "2")                     # 100 owed
    e1 = client.post("/expenses", headers=admin, json={"category": "electricity", "amount": "700", "note": "token"})
    assert e1.status_code == 201, e1.text
    e2 = client.post("/expenses", headers=admin, json={"category": "repairs", "amount": "300"}).json()
    # only the two categories, positive amounts, admin only
    assert client.post("/expenses", headers=admin, json={"category": "fuel", "amount": "10"}).status_code == 422
    assert client.post("/expenses", headers=admin, json={"category": "repairs", "amount": "-5"}).status_code == 422
    assert client.post("/expenses", headers=cashier, json={"category": "repairs", "amount": "5"}).status_code == 403
    assert client.get("/expenses", headers=cashier).status_code == 403

    rep = client.get("/reports/money", headers=admin).json()
    assert rep["money_in"] == {"cash": "200.00", "mpesa": "2500.00", "total": "2700.00"}
    assert rep["expenses"]["total"] == "1000.00" and rep["expenses"]["by_category"] == {"electricity": "700.00", "repairs": "300.00"}
    assert rep["net_cash"] == "1700.00"                       # money in 2700 - expenses 1000
    assert rep["sales"]["total"] == "2800.00"                 # includes the 100 still owed
    assert rep["earnings"] == "1800.00"                       # 2800 - 1000
    assert rep["owed"]["total"] == "100.00" and rep["owed"]["count"] == 1
    assert [m["code"] for m in rep["mpesa"]] == ["QKT1ABC234"]
    assert len(rep["days"]) == 1 and rep["days"][0]["net_cash"] == "1700.00"
    assert client.get("/reports/money", headers=auditor).status_code == 200

    # a mistake is voided with a reason, never deleted, and drops out of the numbers
    assert client.post(f"/expenses/{e2['id']}/void", headers=admin, json={"reason": "x"}).status_code == 422
    v = client.post(f"/expenses/{e2['id']}/void", headers=admin, json={"reason": "Entered twice"})
    assert v.status_code == 200 and v.json()["voided_at"]
    assert client.post(f"/expenses/{e2['id']}/void", headers=admin, json={"reason": "Entered twice"}).status_code == 409
    rep = client.get("/reports/money", headers=admin).json()
    assert rep["expenses"]["total"] == "700.00" and rep["net_cash"] == "2000.00"
    assert len(client.get("/expenses", headers=admin).json()) == 2


def test_expense_cannot_be_in_the_future(client, admin):
    r = client.post("/expenses", headers=admin, json={"category": "repairs", "amount": "5", "spent_on": "2999-01-01"})
    assert r.status_code == 422


def test_money_report_range_and_days(client, cashier, admin, products):
    cash_sale(client, cashier, products["JERRY20"], "1")
    rep = client.get("/reports/money?start=2020-01-01&end=2020-01-03", headers=admin).json()
    assert len(rep["days"]) == 3 and rep["money_in"]["total"] == "0.00"
    # reversed dates are tolerated
    assert client.get("/reports/money?start=2020-01-03&end=2020-01-01", headers=admin).status_code == 200


def test_cash_close_counts_cash_taken_minus_cash_refunded(client, cashier, admin, products):
    cash_sale(client, cashier, products["JERRY20"], "4")
    mpesa_sale(client, cashier, products["BULK1000"], "1")
    r = client.post("/reports/cash-close", headers=cashier, json={"counted_cash": "190.00"})
    assert r.status_code == 201 and r.json()["expected_cash"] == "200.00" and r.json()["variance"] == "-10.00"
    assert client.post("/reports/cash-close", headers=cashier, json={"counted_cash": "200"}).status_code == 409


def test_cash_close_for_credit_collected_in_cash(client, cashier, products):
    s = credit_sale(client, cashier, products["JERRY20"], "2").json()
    client.post(f"/sales/{s['id']}/mark-paid", headers=cashier, json={"method": "cash"})
    r = client.post("/reports/cash-close", headers=cashier, json={"counted_cash": "100"})
    assert r.json()["expected_cash"] == "100.00" and r.json()["variance"] == "0.00"


def test_audit_log_records_the_new_actions(client, cashier, admin, products):
    credit_sale(client, cashier, products["JERRY20"], "1")
    client.post("/expenses", headers=admin, json={"category": "repairs", "amount": "50"})
    actions = {a["action"] for a in client.get("/audit", headers=admin).json()}
    assert {"sale_on_credit", "expense_added"} <= actions
    assert client.get("/audit/verify", headers=admin).json()["ok"] is True


def test_owner_can_record_a_sale_on_an_earlier_day(client, admin, products):
    from datetime import timedelta
    from app.timeutil import eat_today
    d = eat_today() - timedelta(days=3)
    r = client.post("/sales", headers=admin, json={"channel": "counter", "payment_method": "cash", "sale_date": d.isoformat(),
                                                   "items": [{"product_id": products["JERRY20"], "qty": "4"}]})
    assert r.status_code == 201, r.text
    s = r.json()
    that_day = client.get(f"/reports/money?start={d}&end={d}", headers=admin).json()
    today = client.get("/reports/money", headers=admin).json()
    assert that_day["money_in"]["total"] == "200.00" and that_day["sales"]["total"] == "200.00"
    assert today["money_in"]["total"] == "0.00" and today["sales"]["total"] == "0.00"
    log = client.get("/audit", headers=admin).json()
    assert any(a["action"] == "sale_paid" and d.isoformat() in a["detail"] for a in log), "late entries are marked in the activity log"
    assert client.get("/audit/verify", headers=admin).json()["ok"] is True


def test_sale_date_limits_and_who_may_use_it(client, admin, cashier, products):
    from datetime import timedelta
    from app.timeutil import eat_today
    item = [{"product_id": products["JERRY20"], "qty": "1"}]

    def post(headers, d):
        return client.post("/sales", headers=headers, json={"channel": "counter", "payment_method": "cash", "sale_date": d.isoformat(), "items": item})
    yesterday = eat_today() - timedelta(days=1)
    assert post(cashier, yesterday).status_code == 403
    assert post(cashier, eat_today()).status_code == 201          # today is not a back-date
    assert post(admin, eat_today() + timedelta(days=1)).status_code == 422
    assert post(admin, eat_today() - timedelta(days=61)).status_code == 422
    assert post(admin, eat_today() - timedelta(days=60)).status_code == 201


def test_pay_later_sale_paid_on_a_chosen_day(client, admin, cashier, products):
    from datetime import timedelta
    from app.timeutil import eat_today
    d = eat_today() - timedelta(days=2)
    s = credit_sale(client, cashier, products["JERRY20"], "2").json()
    r = client.post(f"/sales/{s['id']}/mark-paid", headers=cashier, json={"method": "cash", "paid_on": d.isoformat()})
    assert r.status_code == 403
    r = client.post(f"/sales/{s['id']}/mark-paid", headers=admin, json={"method": "cash", "paid_on": d.isoformat()})
    assert r.status_code == 200, r.text
    assert client.get(f"/reports/money?start={d}&end={d}", headers=admin).json()["money_in"]["total"] == "100.00"
    assert client.get("/reports/money", headers=admin).json()["money_in"]["total"] == "0.00"


def test_agreed_price_sets_the_total_owner_only(client, admin, cashier, products):
    body = {"channel": "truck", "payment_method": "cash", "vehicle_reg": "KDD 1A", "agreed_total": "4500.50",
            "items": [{"product_id": products["JERRY20"], "qty": "3"}]}
    assert client.post("/sales", headers=cashier, json=body).status_code == 403
    r = client.post("/sales", headers=admin, json=body)
    assert r.status_code == 201, r.text
    assert r.json()["total"] == "4500.50"
    assert r.json()["lines"][0]["line_total"] == "150.00"  # the lines keep the list price
    assert client.get("/reports/money", headers=admin).json()["money_in"]["total"] == "4500.50"
    bad = dict(body, agreed_total="0")
    assert client.post("/sales", headers=admin, json=bad).status_code == 422
