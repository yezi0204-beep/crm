"""项目采购 / 技术外协明细。

明细逐笔登记（事项、供应商/外协单位、金额、已付、发生日期、备注），
保存后自动按类型汇总回写合同的实际成本：
- cost_type = procurement → contracts.actual_cost_procurement（采购费）
- cost_type = outsource   → contracts.actual_cost_outsource（外协费）
从而项目成本核算表中的实际成本、毛利与成本率自动体现。
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timedelta

from flask import Blueprint, request, jsonify

from extensions import get_db, token_required, user_can, record_operation_log

project_external_bp = Blueprint('project_external', __name__)

COST_TYPES = {'procurement': '采购', 'outsource': '技术外协'}
FIELD_MAP = {'procurement': 'actual_cost_procurement', 'outsource': 'actual_cost_outsource'}
LOCKED_STATUS = ('pending_dept', 'pending_finance', 'approved')


def _can_edit(username, owner_id):
    if owner_id == username:
        return True
    return any(user_can(username, code) for code in
               ('cost.actual.manage', 'cost.plan.manage', 'workhour.manage', 'data.view_all'))


def _sync_totals(cursor, contract_id, changed):
    """按类型汇总明细并回写合同实际成本，返回两类合计。"""
    cursor.execute("""
        SELECT cost_type, COALESCE(SUM(amount), 0) AS total, COALESCE(SUM(paid_amount), 0) AS paid
        FROM project_external_costs WHERE contract_id = ? GROUP BY cost_type FOR UPDATE
    """, (contract_id,))
    totals = {'procurement': 0.0, 'outsource': 0.0}
    paid = {'procurement': 0.0, 'outsource': 0.0}
    for r in cursor.fetchall():
        if r['cost_type'] in totals:
            totals[r['cost_type']] = round(float(r['total'] or 0), 2)
            paid[r['cost_type']] = round(float(r['paid'] or 0), 2)
    field = FIELD_MAP[changed]
    cursor.execute(f"UPDATE contracts SET {field} = ? WHERE id = ?", (totals[changed], contract_id))
    cursor.execute("SELECT actual_cost_procurement, actual_cost_outsource FROM contracts WHERE id = ?", (contract_id,))
    contract = cursor.fetchone()
    for kind, column in FIELD_MAP.items():
        totals[kind] = float(contract[column] or 0)
    return {'amount': totals, 'paid': paid}


def _check_editable(cursor, contract_id, username, kind):
    cursor.execute("SELECT owner_id, cost_status, actual_cost_procurement, actual_cost_outsource FROM contracts WHERE id = ? FOR UPDATE", (contract_id,))
    row = cursor.fetchone()
    if not row:
        return None, (jsonify({'code': 404, 'message': '项目（合同）不存在', 'data': None}), 404)
    if row['cost_status'] in LOCKED_STATUS:
        return None, (jsonify({'code': 400, 'message': '该项目成本已提交审核或已终审，采购/外协明细已锁定', 'data': None}), 400)
    if not _can_edit(username, row['owner_id']):
        return None, (jsonify({'code': 403, 'message': '无权维护该项目的采购/外协明细', 'data': None}), 403)
    cursor.execute("SELECT COALESCE(SUM(amount),0) AS total FROM project_external_costs "
                   "WHERE contract_id = ? AND cost_type = ? FOR UPDATE", (contract_id, kind))
    if _clean_amount(row[FIELD_MAP[kind]]) != _clean_amount(cursor.fetchone()['total']):
        return None, jsonify({'code': 409, 'message': '该类成本与明细合计不一致，请先核对历史金额', 'data': None})
    return row, None


def _clean_amount(val):
    if val is None or val == '':
        return Decimal('0.00')
    try:
        n = Decimal(str(val))
        if not n.is_finite() or n < 0:
            raise ValueError
        n = n.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if n >= 10 ** 16:
            raise ValueError
        return n
    except (ValueError, InvalidOperation):
        raise ValueError('金额必须为有效的非负数，整数部分最多16位') from None


def _item_payload(data):
    title = (data.get('title') or '').strip()
    return {
        'title': title,
        'counterparty': (data.get('counterparty') or '').strip() or None,
        'amount': _clean_amount(data.get('amount')),
        'paid_amount': _clean_amount(data.get('paid_amount')),
        'occur_date': (data.get('occur_date') or '').strip() or None,
        'remark': (data.get('remark') or '').strip() or None,
    }


@project_external_bp.route('/api/projects/<int:contract_id>/external-costs', methods=['GET'])
@token_required
def list_external_costs(contract_id):
    cost_type = request.args.get('type')
    if cost_type and cost_type not in COST_TYPES:
        return jsonify({'code': 400, 'message': '无效的费用类型', 'data': None})

    db = get_db()
    cursor = db.cursor()
    sql = ("SELECT id, contract_id, cost_type, title, counterparty, amount, paid_amount, "
           "occur_date, remark, created_by, created_at FROM project_external_costs WHERE contract_id = ?")
    params = [contract_id]
    if cost_type:
        sql += " AND cost_type = ?"
        params.append(cost_type)
    sql += " ORDER BY occur_date DESC, id DESC"
    cursor.execute(sql, tuple(params))
    items = []
    for r in cursor.fetchall():
        it = dict(r)
        if it.get('occur_date'):
            it['occur_date'] = str(it['occur_date'])
        it['amount'] = round(float(it.get('amount') or 0), 2)
        it['paid_amount'] = round(float(it.get('paid_amount') or 0), 2)
        if it.get('created_at'):
            it['created_at'] = str(it['created_at'])
        items.append(it)
    cursor.execute("""
        SELECT cost_type, COALESCE(SUM(amount),0) AS total, COALESCE(SUM(paid_amount),0) AS paid
        FROM project_external_costs WHERE contract_id = ? GROUP BY cost_type
    """, (contract_id,))
    totals = {'procurement': {'amount': 0, 'paid': 0}, 'outsource': {'amount': 0, 'paid': 0}}
    for r in cursor.fetchall():
        if r['cost_type'] in totals:
            totals[r['cost_type']] = {
                'amount': round(float(r['total'] or 0), 2),
                'paid': round(float(r['paid'] or 0), 2),
            }
    return jsonify({'code': 200, 'message': 'success',
                    'data': {'items': items, 'totals': totals}})


@project_external_bp.route('/api/projects/<int:contract_id>/external-costs', methods=['POST'])
@token_required
def create_external_cost(contract_id):
    username = request.current_user['username']
    data = request.get_json(silent=True) or {}
    cost_type = data.get('cost_type')
    if cost_type not in COST_TYPES:
        return jsonify({'code': 400, 'message': '费用类型必须为 procurement 或 outsource', 'data': None})

    db = get_db()
    cursor = db.cursor()
    _, err = _check_editable(cursor, contract_id, username, cost_type)
    if err:
        return err

    try:
        p = _item_payload(data)
    except ValueError as exc:
        return jsonify({'code': 400, 'message': str(exc), 'data': None})
    if not p['title']:
        return jsonify({'code': 400, 'message': '事项名称不能为空', 'data': None})
    if p['amount'] <= 0:
        return jsonify({'code': 400, 'message': '金额必须大于 0', 'data': None})
    if p['paid_amount'] > p['amount']:
        return jsonify({'code': 400, 'message': '已付金额不能大于金额', 'data': None})

    cursor.execute("""
        INSERT INTO project_external_costs
            (contract_id, cost_type, title, counterparty, amount, paid_amount, occur_date, remark, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (contract_id, cost_type, p['title'], p['counterparty'], p['amount'],
          p['paid_amount'], p['occur_date'], p['remark'], username))
    item_id = cursor.lastrowid
    totals = _sync_totals(cursor, contract_id, cost_type)
    db.commit()

    record_operation_log(username, '新增', '项目成本',
                         f'{COST_TYPES[cost_type]}明细：{p["title"]} {p["amount"]} 元（合同ID:{contract_id}）')
    return jsonify({'code': 200, 'message': '已添加', 'data': {'id': item_id, 'totals': totals}})


@project_external_bp.route('/api/external-costs/<int:item_id>', methods=['PUT'])
@token_required
def update_external_cost(item_id):
    username = request.current_user['username']
    data = request.get_json(silent=True) or {}

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT contract_id, cost_type FROM project_external_costs WHERE id = ?", (item_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '明细不存在', 'data': None})

    _, err = _check_editable(cursor, row['contract_id'], username, row['cost_type'])
    if err:
        return err

    try:
        p = _item_payload(data)
    except ValueError as exc:
        return jsonify({'code': 400, 'message': str(exc), 'data': None})
    if not p['title']:
        return jsonify({'code': 400, 'message': '事项名称不能为空', 'data': None})
    if p['amount'] <= 0:
        return jsonify({'code': 400, 'message': '金额必须大于 0', 'data': None})
    if p['paid_amount'] > p['amount']:
        return jsonify({'code': 400, 'message': '已付金额不能大于金额', 'data': None})

    cursor.execute("""
        UPDATE project_external_costs SET
            title = ?, counterparty = ?, amount = ?, paid_amount = ?, occur_date = ?, remark = ?
        WHERE id = ?
    """, (p['title'], p['counterparty'], p['amount'], p['paid_amount'],
          p['occur_date'], p['remark'], item_id))
    totals = _sync_totals(cursor, row['contract_id'], row['cost_type'])
    db.commit()

    record_operation_log(username, '编辑', '项目成本',
                         f'{COST_TYPES.get(row["cost_type"], "外协")}明细：{p["title"]} {p["amount"]} 元（ID:{item_id}）')
    return jsonify({'code': 200, 'message': '已保存', 'data': {'totals': totals}})


@project_external_bp.route('/api/external-costs/<int:item_id>', methods=['DELETE'])
@token_required
def delete_external_cost(item_id):
    username = request.current_user['username']

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT contract_id, cost_type, title, amount FROM project_external_costs WHERE id = ?", (item_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '明细不存在', 'data': None})

    _, err = _check_editable(cursor, row['contract_id'], username, row['cost_type'])
    if err:
        return err

    cursor.execute("DELETE FROM project_external_costs WHERE id = ?", (item_id,))
    totals = _sync_totals(cursor, row['contract_id'], row['cost_type'])
    db.commit()

    record_operation_log(username, '删除', '项目成本',
                         f'{COST_TYPES.get(row["cost_type"], "外协")}明细：{row["title"]}（ID:{item_id}）')
    return jsonify({'code': 200, 'message': '已删除', 'data': {'totals': totals}})


# ============================================================
# 项目成本明细账（只读聚合）
# ============================================================
CATEGORY_NAMES = {
    'labor': '人工成本',
    'procurement': '采购费',
    'outsource': '外协费',
    'travel': '差旅费',
    'entertain': '业务招待费',
    'manage': '管理费',
    'other': '其他费用',
    'tax': '税费',
}
ACTUAL_FIELDS = {
    'labor': 'actual_cost_labor',
    'procurement': 'actual_cost_procurement',
    'outsource': 'actual_cost_outsource',
    'travel': 'actual_cost_travel',
    'entertain': 'actual_cost_entertain',
    'manage': 'actual_cost_manage',
    'other': 'actual_cost_other',
    'tax': 'actual_cost_tax',
}


def _date_str(v):
    if not v:
        return ''
    return str(v)[:10]


def _month_end(month):
    """'YYYY-MM' → 该月最后一天 'YYYY-MM-DD'。"""
    try:
        y, m = int(str(month)[:4]), int(str(month)[5:7])
    except (TypeError, ValueError):
        return ''
    if not (1 <= m <= 12):
        return ''
    if m == 12:
        return f'{y}-12-31'
    nxt = datetime(y + (1 if m == 12 else 0), m + 1, 1)
    return str(nxt - timedelta(days=1))[:10]


def _ledger_item(date, kind, summary, amount, remark=None, paid=None):
    it = {
        'date': date or None,
        'display_date': date or '—',
        'kind': kind,
        'category': CATEGORY_NAMES.get(kind, kind),
        'summary': summary,
        'amount': round(float(amount or 0), 2),
        'paid': None if paid is None else round(float(paid or 0), 2),
        'remark': remark or None,
    }
    return it


@project_external_bp.route('/api/projects/<int:contract_id>/cost-ledger', methods=['GET'])
@token_required
def cost_ledger(contract_id):
    """项目开始后（默认自合同签订日）的实际成本流水 + 累计金额。

    数据来源：
    - 人工：dept_hour_allocations × dept_month_costs 按「月份+部门」分摊；
    - 采购 / 技术外协：project_external_costs 逐笔；
    - 差旅 / 招待 / 管理 / 其他 / 税费：合同实际成本字段聚合为一条；
    - 实际成本字段大于明细合计时，补一条「手工汇总」差额，保证账实一致。
    """
    from .workcost import COST_SUM_SQL

    start = (request.args.get('start_date') or '').strip()
    end = (request.args.get('end_date') or '').strip()

    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        SELECT c.id, c.contract_no, c.contract_name, c.party_a, c.sign_date,
               c.owner_id, u.name AS owner_name, c.total_amt, c.cost_status,
               c.actual_cost_labor, c.actual_cost_travel, c.actual_cost_entertain,
               c.actual_cost_outsource, c.actual_cost_manage, c.actual_cost_tax,
               c.actual_cost_other, c.actual_cost_procurement
        FROM contracts c
        LEFT JOIN users u ON c.owner_id = u.username
        WHERE c.id = ?
    """, (contract_id,))
    crow = cursor.fetchone()
    if not crow:
        return jsonify({'code': 404, 'message': '项目（合同）不存在', 'data': None})

    contract = dict(crow)
    contract['sign_date'] = _date_str(contract.get('sign_date'))
    contract['total_amt'] = round(float(contract.get('total_amt') or 0), 2)
    sheet = {k: round(float(contract.get(f) or 0), 2) for k, f in ACTUAL_FIELDS.items()}

    def in_range(d):
        if start and d and d < start:
            return False
        if end and d and d > end:
            return False
        return True

    items = []

    # 1) 人工成本：按月份 + 部门分摊
    cursor.execute(f"""
        SELECT m.month, m.dept, COALESCE(SUM(a.hours), 0) AS hours,
               COALESCE(SUM(a.hours * ({COST_SUM_SQL}) / NULLIF(m.total_hours, 0)), 0) AS cost
        FROM dept_hour_allocations a
        JOIN dept_month_costs m ON a.cost_id = m.id
        WHERE a.ref_type = 'contract' AND a.contract_id = ?
        GROUP BY m.month, m.dept
        ORDER BY m.month, m.dept
    """, (contract_id,))
    labor_rows = []
    labor_hours = 0.0
    for r in cursor.fetchall():
        hours = round(float(r['hours'] or 0), 2)
        cost = round(float(r['cost'] or 0), 2)
        if cost <= 0 and hours <= 0:
            continue
        labor_hours += hours
        d = _month_end(r['month'])
        labor_rows.append(_ledger_item(
            d, 'labor', f"{r['month']} {r['dept']}（{hours:g} 工时）", cost,
            remark=f"月度单工时成本 × {hours:g} 工时"
        ))
    for it in labor_rows:
        if in_range(it['date']):
            items.append(it)
    # 实际人工成本字段大于工时分摊合计时，补差额（如手工补录）
    alloc_labor_total = round(sum(it['amount'] for it in labor_rows), 2)
    if sheet['labor'] > alloc_labor_total + 0.01:
        d = contract['sign_date'] or ''
        items.append(_ledger_item(
            d, 'labor', '人工成本（实际汇总补录）', sheet['labor'] - alloc_labor_total,
            remark='实际成本中的人工成本高于工时分摊合计，差额部分'
        ))
    elif not labor_rows and sheet['labor'] > 0:
        items.append(_ledger_item(
            contract['sign_date'] or '', 'labor', '人工成本（实际汇总）', sheet['labor'],
            remark='未录入工时分摊，按实际成本汇总列示'
        ))

    # 2) 采购 / 技术外协：逐笔明细
    detail_sum = {'procurement': 0.0, 'outsource': 0.0}
    cursor.execute("""
        SELECT id, cost_type, title, counterparty, amount, paid_amount, occur_date, remark, created_at
        FROM project_external_costs WHERE contract_id = ?
        ORDER BY occur_date IS NULL, occur_date, id
    """, (contract_id,))
    for r in cursor.fetchall():
        ctype = r['cost_type']
        if ctype not in detail_sum:
            continue
        amt = round(float(r['amount'] or 0), 2)
        paid = round(float(r['paid_amount'] or 0), 2)
        detail_sum[ctype] += amt
        d = _date_str(r['occur_date']) or _date_str(r['created_at'])
        if not in_range(d):
            continue
        summary = r['title'] or CATEGORY_NAMES[ctype]
        if r['counterparty']:
            summary = f"{summary} · {r['counterparty']}"
        items.append(_ledger_item(d, ctype, summary, amt, remark=r['remark'], paid=paid))

    # 明细未覆盖的部分（历史手工填写的实际成本）补汇总行
    for ctype in ('procurement', 'outsource'):
        diff = round(sheet[ctype] - detail_sum[ctype], 2)
        if diff > 0.01:
            items.append(_ledger_item(
                contract['sign_date'] or '', ctype,
                f"{CATEGORY_NAMES[ctype]}（实际汇总）", diff,
                remark='实际成本中未逐笔登记的金额'
            ))

    # 3) 差旅 / 招待 / 管理 / 其他 / 税费：实际成本汇总
    for kind in ('travel', 'entertain', 'manage', 'other', 'tax'):
        amt = sheet[kind]
        if amt <= 0.01:
            continue
        items.append(_ledger_item(
            contract['sign_date'] or '', kind,
            f"{CATEGORY_NAMES[kind]}（实际汇总）", amt,
            remark='按项目实际成本汇总列示'
        ))

    # 排序：有日期的按日期升序（同日按类别顺序），无日期的汇总行置末尾
    kind_order = {k: i for i, k in enumerate(CATEGORY_NAMES)}
    items.sort(key=lambda x: (x['date'] or '9999-12-31', kind_order.get(x['kind'], 99)))

    running = 0.0
    for it in items:
        if it['date']:
            running = round(running + it['amount'], 2)
            it['cumulative'] = running
        else:
            it['cumulative'] = None

    totals = {k: 0.0 for k in CATEGORY_NAMES}
    paid = {'procurement': 0.0, 'outsource': 0.0}
    for it in items:
        totals[it['kind']] = round(totals[it['kind']] + it['amount'], 2)
        if it['kind'] in paid and it['paid'] is not None:
            paid[it['kind']] = round(paid[it['kind']] + it['paid'], 2)
    grand_total = round(sum(totals.values()), 2)

    summary = {
        **totals,
        'total': grand_total,
        'paid_procurement': paid['procurement'],
        'paid_outsource': paid['outsource'],
        'paid_total': round(paid['procurement'] + paid['outsource'], 2),
        'labor_hours': round(labor_hours, 2),
        'item_count': len(items),
        'sheet_total_excl_tax': round(sum(v for k, v in sheet.items() if k != 'tax'), 2),
        'sheet_total': round(sum(sheet.values()), 2),
    }

    return jsonify({'code': 200, 'message': 'success', 'data': {
        'contract': contract,
        'start_date': start or None,
        'end_date': end or None,
        'items': items,
        'summary': summary,
    }})


def register_routes(app):
    app.register_blueprint(project_external_bp)