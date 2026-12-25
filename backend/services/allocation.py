"""按合同和计划动态分摊。只保存起算日，不把计算值写回流水。"""
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation


def cents(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or abs(amount) >= 10**16 or amount != amount.quantize(Decimal(".01")):
            raise ValueError
        return int(amount * 100)
    except (InvalidOperation, ValueError):
        raise ValueError("金额必须是有效的两位小数") from None


def prepare(nodes, after):
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("请先填写回款节点")
    if not isinstance(after, str) or date.fromisoformat(after) > date.today():
        raise ValueError("起算日不能晚于今天")
    result = []
    for node in nodes:
        if not isinstance(node, dict) or cents(node.get("amt")) <= 0:
            raise ValueError("每个节点金额必须大于零")
        if node.get("received") or cents(node.get("applied") or 0):
            raise ValueError("已有手工核销，请先核实，不能直接切换自动模式")
        if node.get("due"):
            date.fromisoformat(str(node["due"]))
        result.append({**{k: node.get(k) for k in ("node", "amt", "date", "due")}, "auto_after": after})
    return result


def allocate(nodes, payments):
    after = nodes[0]["auto_after"]
    rows = [dict(n, applied=0, received="", links=[]) for n in prepare(nodes, after)]
    order = sorted(range(len(rows)), key=lambda i: rows[i].get("due") or "9999-12-31")
    remaining = [cents(n["amt"]) for n in rows]
    index = surplus = total = 0
    for payment in payments:
        day = str(payment["payment_date"] or "")[:10]
        if not after < day <= date.today().isoformat():
            continue
        available = cents(payment["amount"])
        if available < 0:
            raise ValueError("存在退款或冲销，请人工核对后处理")
        while available and index < len(order):
            i = order[index]
            used = min(remaining[i], available)
            rows[i]["links"].append({"id": payment["id"], "date": day, "amount": used / 100})
            rows[i]["received"] = day
            available -= used
            total += used
            remaining[i] -= used
            if not remaining[i]:
                index += 1
        surplus += available
    for i, row in enumerate(rows):
        row["applied"] = (cents(row["amt"]) - remaining[i]) / 100
    return {"nodes": rows, "applied": total / 100, "surplus": surplus / 100, "after": after}


def attach_allocations(cur, items):
    plans = {}
    for item in items:
        try:
            nodes = item.get("payback_plan")
            if isinstance(nodes, str):
                nodes = json.loads(nodes)
            if isinstance(nodes, list) and nodes and isinstance(nodes[0], dict) and nodes[0].get("auto_after"):
                plans[item["contract_id"]] = (item, nodes)
        except ValueError:
            continue
    ids = list(plans)
    for start in range(0, len(ids), 500):
        batch = ids[start:start+500]
        marks = ",".join("?" for _ in batch)
        payments = defaultdict(list)
        cur.execute(f"""SELECT id, contract_id, payment_date, amount FROM payment_records
                        WHERE contract_id IN ({marks}) ORDER BY contract_id, payment_date, id""", batch)
        for row in cur.fetchall():
            payments[row["contract_id"]].append(row)
        for cid in batch:
            item, nodes = plans[cid]
            try:
                item["allocation"] = allocate(nodes, payments[cid])
            except ValueError as exc:
                item["allocation"] = {"error": str(exc)}
