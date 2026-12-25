"""客户候选只用于提示。不会自动合并、转移或扩展客户归属。"""


def _normalized(expr, pairs):
    for old, new in pairs:
        expr = f"REPLACE({expr}, '{old}', '{new}')"
    return f"LOWER({expr})"


def candidates(cursor, data, username, view_all=False, assignee=None):
    company = str(data.get("company") or "").strip()
    phone = str(data.get("phone") or "").strip()
    spaces = [(' ', ''), ('　', '')]
    checks, params = [], []
    for field, value, pairs in (
        ('company', company, spaces + [('（', '('), ('）', ')')]),
        ('phone', phone, spaces + [('-', ''), ('(', ''), (')', '')]),
    ):
        if not value or value in ('未知', '暂无', '无', '-', '未填写'):
            continue
        if field == 'phone' and sum(c.isdigit() for c in value) < 7:
            continue
        checks.append(_normalized('c.' + field, pairs) + '=' + _normalized('?', pairs))
        params.append(value)
    if not checks:
        return []
    visible = '1=1' if view_all else """(c.owner_id=? OR EXISTS (
        SELECT 1 FROM customer_owners co WHERE co.customer_id=c.id AND co.username=?))"""
    access = """(c.owner_id=? OR EXISTS (
        SELECT 1 FROM customer_owners co WHERE co.customer_id=c.id AND co.username=?))"""
    cursor.execute(f"""SELECT c.id, c.company, c.name, {access} AS reusable
        FROM customers c WHERE {visible} AND ({" OR ".join(checks)})
        ORDER BY reusable DESC, c.id LIMIT 20""",
        [assignee or username] * 2 + ([] if view_all else [username]*2) + params)
    return [dict(row) for row in cursor.fetchall()]
