"""合同余额。当前台账允许历史回款汇总兜底，历史时点仅使用有日期的明细。"""
from decimal import Decimal, ROUND_HALF_UP


def money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def balances(total, accepted, tax, paid):
    gross = money(accepted) + money(tax)
    receivable = gross - money(paid)
    asset = money(total) - gross
    return {
        "income": float(gross),
        "receivable": float(receivable),
        "contract_asset": float(asset),
        "pending_amt": float(max(0, receivable)),
        "pending_acceptance_amount": float(max(0, asset)),
    }


def load_balances(cursor, contracts, *, before=None):
    """按合同批量聚合，先分别求和，避免多次验收与多笔回款互相放大。"""
    result = {}
    for offset in range(0, len(contracts), 500):
        batch = contracts[offset:offset+500]
        ids = [c["id"] for c in batch]
        marks = ",".join("?" for _ in ids)
        dates = ["1000-01-01", before] if before else []
        acc_filter = "AND acceptance_date >= ? AND acceptance_date < ?" if before else ""
        pay_filter = "AND payment_date >= ? AND payment_date < ?" if before else ""
        cursor.execute(f"""SELECT contract_id, SUM(acceptance_amount) AS net,
            SUM(tax_amount) AS tax, MAX(acceptance_date) AS latest
            FROM contract_acceptances WHERE contract_id IN ({marks}) {acc_filter}
            GROUP BY contract_id""", ids + dates)
        accepted = {r["contract_id"]: dict(r) for r in cursor.fetchall()}
        cursor.execute(f"""SELECT contract_id, SUM(amount) AS paid FROM payment_records
            WHERE contract_id IN ({marks}) {pay_filter} GROUP BY contract_id""", ids + dates)
        payments = {r["contract_id"]: r["paid"] for r in cursor.fetchall()}
        for c in batch:
            key = c["id"]
            a = accepted.get(key, {})
            fallback = 0 if before else c["paid_amt"]
            paid = payments.get(key, fallback)
            row = balances(c["total_amt"], a.get("net"), a.get("tax"), paid)
            row.update(net=float(money(a.get("net"))), paid_amt=float(money(paid)),
                       latest=a.get("latest"), detail_tax=float(money(a.get("tax"))),
                       payment_fallback=bool(not before and key not in payments and fallback))
            result[key] = row
    return result


def enrich_contracts(cursor, contracts):
    values = load_balances(cursor, contracts)
    for item in contracts:
        row = values[item["id"]]
        item["cached_paid_amt"] = item["paid_amt"]
        item["tax_mismatch"] = money(item.get("tax_amount")) != money(row["detail_tax"])
        item["payment_mismatch"] = money(item["paid_amt"]) != money(row["paid_amt"])
        item.update(row)
        if row["latest"]:
            item["acceptance_date"] = row["latest"]
