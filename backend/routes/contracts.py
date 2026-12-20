import os
import json
import uuid
from io import BytesIO
from datetime import datetime
from flask import request, jsonify, send_from_directory
from extensions import (
    get_db, verify_token, record_operation_log,
    token_required, admin_required, user_can, UPLOAD_DIR,
)
from services.settlement import auto_complete_if_paid_off

from . import contracts_bp

# 合同附件允许的扩展名白名单
CONTRACT_FILE_EXTENSIONS = {'pdf', 'doc', 'docx', 'xls', 'xlsx', 'jpg', 'jpeg', 'png', 'zip', 'rar'}


def _is_appcenter_director(username):
    """是否应用中心主任（预计工时字段仅其可见/可编辑）。查库取部门，避免 token 内部门过期。"""
    db = get_db()
    row = db.execute(
        "SELECT role, department FROM users WHERE username=?", (username,)
    ).fetchone()
    return bool(row and row['role'] == '主任' and row['department'] == '应用中心')


@contracts_bp.route('/api/contracts', methods=['GET'])
@token_required
def get_contracts():
    payload = request.current_user
    username = payload['username']
    role = payload['role']
    sort_field = request.args.get('sort_field', 'sign_date')
    sort_order = request.args.get('sort_order', 'desc')

    db = get_db()
    cursor = db.cursor()

    valid_fields = ['sign_date', 'total_amt', 'paid_amt', 'contract_name', 'contract_no', 'pending_amt']
    if sort_field not in valid_fields:
        sort_field = 'sign_date'

    sort_direction = 'DESC' if sort_order.lower() in ['desc', 'descending'] else 'ASC'
    order_by_clause = sort_field + " " + sort_direction

    # 历史合同筛选：legacy=1 仅历史合同；legacy=0 仅正常合同；缺省全部
    legacy = request.args.get('legacy', '')

    # 关联名：customer_name（客户公司名）、business_title（关联商机标题）
    # 权限：持有 data.view_all（主任/院长）或 contracts.view_all（默认含应用中心）→ 查全部；其他 → 仅自己
    can_view_all = user_can(username, 'data.view_all') or user_can(username, 'contracts.view_all')

    where_parts = []
    params = []
    if not can_view_all:
        where_parts.append("c.owner_id = ?")
        params.append(username)
    if legacy == '1':
        where_parts.append("c.is_legacy = 1")
    elif legacy == '0':
        where_parts.append("COALESCE(c.is_legacy, 0) = 0")
    where_sql = ("WHERE " + " AND ".join(where_parts) + " ") if where_parts else ""

    if sort_field == 'pending_amt':
        extra_col = (", (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=c.id), 0) "
                     "+ COALESCE(c.tax_amount, 0) - COALESCE(c.paid_amt, 0)) as pending_amt ")
        order_sql = "ORDER BY pending_amt " + sort_direction
    else:
        extra_col = " "
        order_sql = "ORDER BY c." + order_by_clause

    cursor.execute(
        "SELECT c.*, u.name as owner_name, u.department as owner_department, cu.company as customer_name, b.title as business_title"
        + extra_col +
        "FROM contracts c "
        "LEFT JOIN users u ON c.owner_id = u.username "
        "LEFT JOIN customers cu ON c.cust_id = cu.id "
        "LEFT JOIN business b ON c.b_id = b.id "
        + where_sql + order_sql,
        params
    )

    rows = cursor.fetchall()
    contracts = []
    for row in rows:
        item = dict(row)
        contracts.append(item)

    # —— 关键修复：income/待验收额/验收日期 与验收管理数据源对齐 ——
    # 不再信任 contracts.income 列（历史脏数据漏回填为 0），改为实时从
    # contract_acceptances 表汇总（与验收管理 / 考核完全同源）
    if contracts:
        ids = [c['id'] for c in contracts]
        placeholders = ','.join('?' * len(ids))
        cursor.execute(
            "SELECT contract_id, COALESCE(SUM(acceptance_amount), 0) as acc_sum, "
            "MAX(acceptance_date) as acc_date "
            f"FROM contract_acceptances WHERE contract_id IN ({placeholders}) "
            "GROUP BY contract_id",
            ids
        )
        acc_map = {r['contract_id']: (float(r['acc_sum']), r['acc_date']) for r in cursor.fetchall()}
        for c in contracts:
            cid = c['id']
            tax_amt = float(c.get('tax_amount') or 0)
            if cid in acc_map:
                acc_sum, acc_date = acc_map[cid]
                # 含税收入 = 累计验收额 + 税额
                income_with_tax = acc_sum + tax_amt
                c['income'] = income_with_tax
                c['pending_acceptance_amount'] = float(c.get('total_amt') or 0) - income_with_tax
                if acc_date:
                    c['acceptance_date'] = acc_date
            else:
                acc_sum = 0
                c['income'] = 0
            # 待回款 = 收入金额(累计验收额) + 税额 - 已回款金额 = 含税收入 - 已回款
            c['pending_amt'] = max(0, acc_sum + tax_amt - float(c.get('paid_amt') or 0))

    # 补充团队成员（项目分配表）
    if contracts:
        cids = [c['id'] for c in contracts]
        ph = ','.join('?' * len(cids))
        cursor.execute(f"""
            SELECT pa.project_id, u.name FROM project_assignments pa
            LEFT JOIN users u ON pa.user_id = u.username
            WHERE pa.project_type = 'contract' AND pa.project_id IN ({ph})
        """, cids)
        member_map = {}
        for r in cursor.fetchall():
            member_map.setdefault(r['project_id'], []).append(r['name'])
        for c in contracts:
            c['team_members'] = member_map.get(c['id'], [])

    return jsonify({'code': 200, 'message': 'success', 'data': contracts})


@contracts_bp.route('/api/contracts/check-no', methods=['GET'])
@token_required
def check_contract_no():
    contract_no = request.args.get('contract_no', '')
    exclude_id = request.args.get('exclude_id', type=int, default=None)

    db = get_db()
    cursor = db.cursor()

    if exclude_id:
        cursor.execute("SELECT COUNT(*) FROM contracts WHERE contract_no = ? AND id != ?", (contract_no, exclude_id))
    else:
        cursor.execute("SELECT COUNT(*) FROM contracts WHERE contract_no = ?", (contract_no,))

    count = cursor.fetchone()[0]

    return jsonify({'code': 200, 'message': 'success', 'data': {'exists': count > 0}})


@contracts_bp.route('/api/contracts/<int:contract_id>', methods=['GET'])
@token_required
def get_contract(contract_id):
    db = get_db()
    cursor = db.cursor()
    cursor.execute(
        "SELECT ct.*, u.name as owner_name, u.department as owner_department, cu.company as customer_name, b.title as business_title "
        "FROM contracts ct "
        "LEFT JOIN users u ON ct.owner_id = u.username "
        "LEFT JOIN customers cu ON ct.cust_id = cu.id "
        "LEFT JOIN business b ON ct.b_id = b.id "
        "WHERE ct.id = ?",
        (contract_id,)
    )
    row = cursor.fetchone()

    if row:
        return jsonify({'code': 200, 'message': 'success', 'data': dict(row)})
    return jsonify({'code': 404, 'message': '合同不存在', 'data': None})


@contracts_bp.route('/api/contracts', methods=['POST'])
@token_required
def create_contract():
    payload = request.current_user
    data = request.get_json(silent=True) or {}
    username = payload['username']

    db = get_db()
    cursor = db.cursor()

    if not (data.get('contract_name') or '').strip():
        return jsonify({'code': 400, 'message': '合同名称不能为空', 'data': None})

    try:
        contract_no = data.get('contract_no')
        if not contract_no or contract_no.strip() == '':
            cursor.execute("SELECT MAX(id) FROM contracts")
            max_id = cursor.fetchone()[0] or 0
            contract_no = f"HT{datetime.now().strftime('%Y%m%d%H%M%S')}{str(max_id + 1).zfill(3)}"

        cursor.execute("SELECT COUNT(*) FROM contracts WHERE contract_no = ?", (contract_no,))
        if cursor.fetchone()[0] > 0:
            contract_no = f"HT{datetime.now().strftime('%Y%m%d%H%M%S')}{str(max_id + 1).zfill(3)}{str(uuid.uuid4().hex[:3])}"

        # 关联客户/商机，并做一致性兜底：若传了 b_id，以商机的 cust_id 为准，防数据撕裂
        b_id = data.get('b_id')
        b_id = b_id if b_id else None  # 规范化空字符串为 None
        cust_id = data.get('cust_id')
        cust_id = cust_id if cust_id else None  # 规范化空字符串为 None
        if b_id:
            cursor.execute("SELECT cust_id FROM business WHERE id = ?", (b_id,))
            brow = cursor.fetchone()
            if brow and brow['cust_id']:
                cust_id = brow['cust_id']

        cursor.execute("""
            INSERT INTO contracts
            (b_id, cust_id, contract_no, party_a, project_order_no, total_amt, paid_amt, sign_date, owner_id, status,
             contract_name, classification, is_audit, pending_acceptance_amount,
             cost, gross_profit, acceptance_date, expected_income_date,
             expected_income_year, business_type, total_cost, acceptance_nodes, payment_nodes, note, is_framework,
             income, tax_amount, business_direction, estimated_gross_profit,
             cost_labor, cost_travel, cost_entertain, cost_outsource, cost_manage, cost_tax,
             cost_procurement, cost_other)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            b_id, cust_id, contract_no, data.get('party_a'), data.get('project_order_no'),
            _num(data.get('total_amt')), 0, data.get('sign_date'), data.get('owner_id'), '执行中',
            data.get('contract_name'), data.get('classification'), data.get('is_audit'), _num(data.get('pending_acceptance_amount')),
            _num(data.get('cost')), _num(data.get('gross_profit')), data.get('acceptance_date'), data.get('expected_income_date'),
            _num(data.get('expected_income_year'), None), data.get('business_type'), data.get('acceptance_nodes'), data.get('payment_nodes'),
            data.get('note'), 1 if data.get('is_framework') else 0,
            _num(data.get('income'), 0), _num(data.get('tax_amount'), 0), data.get('business_direction'),
            _num(data.get('estimated_gross_profit'), 0),
            _num(data.get('cost_labor', 0)), _num(data.get('cost_travel', 0)), _num(data.get('cost_entertain', 0)),
            _num(data.get('cost_outsource', 0)), _num(data.get('cost_manage', 0)), _num(data.get('cost_tax', 0)),
            _num(data.get('cost_procurement', 0)), _num(data.get('cost_other', 0))
        ))
        db.commit()
        contract_id = cursor.lastrowid

        record_operation_log(username, '创建', '合同', f'创建合同：{data.get("contract_name")}（{contract_no}）')

        return jsonify({'code': 200, 'message': '合同创建成功', 'data': {'id': contract_id, 'contract_no': contract_no}})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@contracts_bp.route('/api/contracts/<int:contract_id>', methods=['PUT'])
@token_required
def update_contract(contract_id):
    """编辑合同：管理员可编辑任何合同；合同负责人可编辑自己负责的合同，但不能改负责人。"""
    payload = request.current_user
    data = request.get_json(silent=True) or {}
    username = payload['username']

    db = get_db()
    cursor = db.cursor()

    # 检查权限：管理员 OR 合同负责人
    cursor.execute("SELECT owner_id, is_legacy FROM contracts WHERE id=?", (contract_id,))
    contract_row = cursor.fetchone()
    if not contract_row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})

    is_admin = user_can(username, 'data.view_all')
    is_owner = (contract_row['owner_id'] == username)

    if not is_admin and not is_owner:
        return jsonify({'code': 403, 'message': '无权编辑非自己负责的合同', 'data': None})

    # 负责人不能通过编辑修改合同负责人（强制保留原值）
    effective_owner_id = data.get('owner_id') if is_admin else contract_row['owner_id']

    # 必填校验：防止缺字段/空名称的请求把整行覆盖为 NULL（编辑为全字段覆盖）
    name = (data.get('contract_name') or '').strip() if data.get('contract_name') else ''
    if not name:
        return jsonify({'code': 400, 'message': '合同名称不能为空，已取消保存', 'data': None})
    contract_no = (data.get('contract_no') or '').strip() if data.get('contract_no') else ''
    if not contract_no:
        return jsonify({'code': 400, 'message': '合同编号不能为空，已取消保存', 'data': None})

    try:
        # 关联客户/商机，并做一致性兜底：若传了 b_id，以商机的 cust_id 为准，防数据撕裂
        b_id = data.get('b_id')
        b_id = b_id if b_id else None  # 规范化空字符串为 None
        cust_id = data.get('cust_id')
        cust_id = cust_id if cust_id else None  # 规范化空字符串为 None
        if b_id:
            cursor.execute("SELECT cust_id FROM business WHERE id = ?", (b_id,))
            brow = cursor.fetchone()
            if brow and brow['cust_id']:
                cust_id = brow['cust_id']

        cursor.execute("""
            UPDATE contracts SET
                contract_name=?, contract_no=?, party_a=?, project_order_no=?, total_amt=?, sign_date=?,
                classification=?, is_audit=?, pending_acceptance_amount=?,
                cost=?, gross_profit=?, acceptance_date=?, expected_income_date=?,
                expected_income_year=?, business_type=?, status=?, owner_id=?,
                cust_id=?, b_id=?,
                acceptance_nodes=?, payment_nodes=?, note=?, is_framework=?,
                income=?, tax_amount=?, business_direction=?, estimated_gross_profit=?,
                cost_labor=?, cost_travel=?, cost_entertain=?, cost_outsource=?, cost_manage=?, cost_tax=?,
                cost_procurement=?, cost_other=?
            WHERE id=?
        """, (
            data.get('contract_name'), data.get('contract_no'), data.get('party_a'), data.get('project_order_no'),
            _num(data.get('total_amt')), data.get('sign_date'), data.get('classification'), data.get('is_audit'),
            _num(data.get('pending_acceptance_amount')), _num(data.get('cost')), _num(data.get('gross_profit')),
            data.get('acceptance_date'), data.get('expected_income_date'), _num(data.get('expected_income_year'), None),
            data.get('business_type'), data.get('status'), effective_owner_id,
            cust_id, b_id,
            data.get('acceptance_nodes'), data.get('payment_nodes'), data.get('note'),
            1 if data.get('is_framework') else 0,
            _num(data.get('income', 0)), _num(data.get('tax_amount', 0)), data.get('business_direction'),
            _num(data.get('estimated_gross_profit', 0)),
            _num(data.get('cost_labor', 0)), _num(data.get('cost_travel', 0)), _num(data.get('cost_entertain', 0)),
            _num(data.get('cost_outsource', 0)), _num(data.get('cost_manage', 0)), _num(data.get('cost_tax', 0)),
            _num(data.get('cost_procurement', 0)), _num(data.get('cost_other', 0)),
            contract_id
        ))
        # 待回款归零联动：编辑合同额/回款额后自动完成
        auto_complete_if_paid_off(cursor, contract_id)
        # 预计工时：可编辑
        if 'estimated_hours' in data:
            eh = data.get('estimated_hours')
            eh = float(eh) if eh not in (None, '') else None
            if eh is not None and eh < 0:
                return jsonify({'code': 400, 'message': '预计工时不能为负数', 'data': None})
            cursor.execute("UPDATE contracts SET estimated_hours=? WHERE id=?", (eh, contract_id))
        # 历史合同标记：仅管理员（主任/院长）可修改，普通负责人忽略该字段
        legacy_change = None
        if 'is_legacy' in data and is_admin:
            new_legacy = 1 if data.get('is_legacy') else 0
            old_legacy = 1 if contract_row.get('is_legacy') else 0
            if new_legacy != old_legacy:
                cursor.execute("UPDATE contracts SET is_legacy=? WHERE id=?", (new_legacy, contract_id))
                legacy_change = new_legacy
        db.commit()

        record_operation_log(username, '编辑', '合同', f'编辑合同：{data.get("contract_name")}（ID:{contract_id}）')
        if legacy_change is not None:
            record_operation_log(
                username,
                '标记历史合同' if legacy_change else '取消历史合同标记',
                '合同',
                f'合同：{data.get("contract_name")}（ID:{contract_id}）{"标记为历史合同，不计入个人业绩" if legacy_change else "取消历史合同标记"}')

        return jsonify({'code': 200, 'message': '合同更新成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


def _num(val, default=0):
    """空字符串/None → default，否则 float。"""
    if val is None or val == '':
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


COST_FIELDS = ('cost_labor', 'cost_travel', 'cost_entertain',
               'cost_outsource', 'cost_manage', 'cost_tax',
               'cost_procurement', 'cost_other')
ACTUAL_COST_FIELDS = ('actual_cost_labor', 'actual_cost_travel', 'actual_cost_entertain',
                      'actual_cost_outsource', 'actual_cost_manage', 'actual_cost_tax',
                      'actual_cost_procurement', 'actual_cost_other')


@contracts_bp.route('/api/contracts/<int:contract_id>/cost', methods=['PUT'])
@token_required
def update_contract_cost(contract_id):
    """项目成本核算：更新计划成本和/或实际成本（元）与各项备注（JSON），不触碰合同其他字段。

    权限分流：
    - 计划列（COST_FIELDS/cost_remark）需 workhour.manage 或 data.view_all 或 cost.plan.manage
    - 实际列（ACTUAL_COST_FIELDS/actual_cost_remark）需 cost.actual.manage 或 workhour.manage 或 data.view_all 或 cost.plan.manage
    - payload 只含哪些字段就只校验和写入哪些（动态 SET），避免越权覆盖
    """
    payload = request.current_user
    username = payload['username']
    data = request.get_json(silent=True) or {}

    # 判断 payload 含哪些类型的字段
    has_plan = any(f in data for f in COST_FIELDS) or 'cost_remark' in data
    has_actual = any(f in data for f in ACTUAL_COST_FIELDS) or 'actual_cost_remark' in data

    if not has_plan and not has_actual:
        return jsonify({'code': 400, 'message': '无成本字段需要更新', 'data': None})

    # 权限分流
    can_plan = (user_can(username, 'workhour.manage') or user_can(username, 'data.view_all')
                or user_can(username, 'cost.plan.manage'))
    can_actual = can_plan or user_can(username, 'cost.actual.manage')

    if has_plan and not can_plan:
        return jsonify({'code': 403, 'message': '无权编辑计划成本', 'data': None})
    if has_actual and not can_actual:
        return jsonify({'code': 403, 'message': '无权编辑实际成本', 'data': None})

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, contract_name, contract_no, cost_status, owner_id FROM contracts WHERE id=? FOR UPDATE", (contract_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})

    # 审批进行中（pending_dept / pending_finance / approved）不可编辑；draft 或 rejected 可编辑
    status = row.get('cost_status') or 'draft'
    if status in ('pending_dept', 'pending_finance'):
        return jsonify({'code': 400, 'message': f'成本核算正在{("部门" if status=="pending_dept" else "财务")}审核中，不可修改，请等审核完成', 'data': None})
    if status == 'approved':
        return jsonify({'code': 400, 'message': '成本核算已终审通过，如需修改请驳回或另发', 'data': None})
    # 非 owner 且非管理角色：即使 draft 也只能看不能改（但 can_plan 权限判断已在上文拦住）

    set_clauses = []
    set_values = []
    log_parts = []

    # 计划列
    if has_plan:
        for f in COST_FIELDS:
            if f not in data:
                continue
            try:
                v = round(_num(data.get(f), 0), 2)
            except (TypeError, ValueError):
                return jsonify({'code': 400, 'message': '计划成本金额必须为数字', 'data': None})
            if v < 0:
                return jsonify({'code': 400, 'message': '成本金额不能为负数', 'data': None})
            set_clauses.append(f"{f}=?")
            set_values.append(v)
        if 'cost_remark' in data:
            remark = data['cost_remark']
            if remark is not None and not isinstance(remark, str):
                remark = json.dumps(remark, ensure_ascii=False)
            set_clauses.append("cost_remark=?")
            set_values.append(remark)
        log_parts.append('计划成本')

    # 实际列
    if has_actual:
        cursor.execute("SELECT DISTINCT cost_type FROM project_external_costs WHERE contract_id = ? FOR UPDATE", (contract_id,))
        managed = {'actual_cost_' + r['cost_type'] for r in cursor.fetchall()}
        for f in ACTUAL_COST_FIELDS:
            if f not in data or f in managed:
                continue
            try:
                v = round(_num(data.get(f), 0), 2)
            except (TypeError, ValueError):
                return jsonify({'code': 400, 'message': '实际成本金额必须为数字', 'data': None})
            if v < 0:
                return jsonify({'code': 400, 'message': '成本金额不能为负数', 'data': None})
            set_clauses.append(f"{f}=?")
            set_values.append(v)
        if 'actual_cost_remark' in data:
            a_remark = data['actual_cost_remark']
            if a_remark is not None and not isinstance(a_remark, str):
                a_remark = json.dumps(a_remark, ensure_ascii=False)
            # 工时强校验：人工实际成本 > 0 时，备注中的 labor.hours 必须 > 0
            if a_remark:
                try:
                    rk = json.loads(a_remark) if isinstance(a_remark, str) else a_remark
                    labor_actual = float(data.get('actual_cost_labor') or 0)
                    labor_rk = rk.get('labor') if isinstance(rk, dict) else None
                    labor_hours = 0
                    if isinstance(labor_rk, dict):
                        labor_hours = float(labor_rk.get('hours') or 0)
                    elif isinstance(labor_rk, (int, float)):
                        labor_hours = float(labor_rk)
                    if labor_actual > 0 and labor_hours <= 0:
                        return jsonify({'code': 400, 'message': '人工实际成本需备注工时（在备注中填写 labor.hours）', 'data': None})
                except (json.JSONDecodeError, TypeError, ValueError):
                    pass  # 备注格式不规范时不阻断保存
            set_clauses.append("actual_cost_remark=?")
            set_values.append(a_remark)
        log_parts.append('实际成本')

    if not set_clauses:
        return jsonify({'code': 200, 'message': '无字段需要更新', 'data': None})

    try:
        set_values.append(contract_id)
        cursor.execute(f"UPDATE contracts SET {', '.join(set_clauses)} WHERE id=?", set_values)
        db.commit()
        record_operation_log(username, '编辑', '项目成本核算',
                             f'保存{"+".join(log_parts)}：{row["contract_name"]}（{row["contract_no"]}）')
        return jsonify({'code': 200, 'message': '成本核算保存成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


# ------------------------------------------------------------
# 项目成本核算审批流程
# 状态流转: draft → pending_dept → pending_finance → approved
#                     ↓                ↓
#                   rejected         rejected
# ------------------------------------------------------------

def _get_contract_cost_basics(contract_id):
    """取合同的 owner_id + 部门负责人 + 财务人，用于审批权限判断。每次查询独立游标避免结果集覆盖。"""
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, owner_id, cost_status FROM contracts WHERE id=?", (contract_id,))
    row = cursor.fetchone()
    if not row:
        return None, None, None, None
    owner = row['owner_id'] or ''
    # 查 owner 所在部门
    cursor.execute("SELECT department FROM users WHERE username=?", (owner,))
    owner_row = cursor.fetchone()
    dept = owner_row['department'] if owner_row else ''
    # 部门负责人（同部门 + 主任）
    cursor.execute("SELECT username, name FROM users WHERE department=? AND role='主任' AND status='在职' LIMIT 1", (dept,))
    dept_leader = cursor.fetchone()
    # 财务（role=财务）
    cursor.execute("SELECT username, name FROM users WHERE role='财务' AND status='在职' LIMIT 1")
    finance = cursor.fetchone()
    return row, dept_leader, finance, owner


@contracts_bp.route('/api/contracts/<int:contract_id>/cost/submit', methods=['POST'])
@token_required
def submit_cost(contract_id):
    """项目负责人（owner）提交成本核算进入部门负责人审核。状态 draft/rejected → pending_dept。"""
    payload = request.current_user
    username = payload['username']
    db = get_db()
    cursor = db.cursor()

    row, dept_leader, finance, owner = _get_contract_cost_basics(contract_id)
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    if row['owner_id'] != username:
        return jsonify({'code': 403, 'message': '仅项目负责人可提交成本核算', 'data': None})
    if row['cost_status'] not in ('draft', 'rejected', None, ''):
        return jsonify({'code': 400, 'message': f'当前状态 {row["cost_status"]} 不可提交', 'data': None})
    if not dept_leader:
        return jsonify({'code': 400, 'message': '无法定位该项目的部门负责人，请在用户管理中设置', 'data': None})

    cursor.execute("""
        UPDATE contracts SET
          cost_status='pending_dept',
          cost_submitted_by=?, cost_submitted_at=NOW(),
          cost_dept_approved_by=NULL, cost_dept_approved_at=NULL, cost_dept_reject_reason=NULL,
          cost_fin_approved_by=NULL, cost_fin_approved_at=NULL, cost_fin_reject_reason=NULL
        WHERE id=?
    """, (username, contract_id))
    db.commit()
    record_operation_log(username, '提交', '项目成本审核',
                         f'提交审核：合同 #{contract_id}，项目负责人={owner}，送部门负责人={dept_leader["name"]}')
    return jsonify({'code': 200, 'message': '已提交部门负责人审核', 'data': None})


@contracts_bp.route('/api/contracts/<int:contract_id>/cost/dept-approve', methods=['POST'])
@token_required
def dept_approve_cost(contract_id):
    """部门负责人审核通过 → 进入财务审核：pending_dept → pending_finance。"""
    payload = request.current_user
    username = payload['username']
    db = get_db()
    cursor = db.cursor()

    row, dept_leader, finance, owner = _get_contract_cost_basics(contract_id)
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    if not dept_leader or dept_leader['username'] != username:
        return jsonify({'code': 403, 'message': '仅该项目所属部门的主任可审核', 'data': None})
    if row['cost_status'] != 'pending_dept':
        return jsonify({'code': 400, 'message': f'当前状态 {row["cost_status"]} 不可审核', 'data': None})

    cursor.execute("""
        UPDATE contracts SET
          cost_status='pending_finance',
          cost_dept_approved_by=?, cost_dept_approved_at=NOW(), cost_dept_reject_reason=NULL
        WHERE id=?
    """, (username, contract_id))
    db.commit()
    fin_name = finance['name'] if finance else '财务'
    record_operation_log(username, '部门审核通过', '项目成本审核',
                         f'部门负责人通过 → 送 {fin_name} 终审：合同 #{contract_id}')
    return jsonify({'code': 200, 'message': f'已通过，送 {fin_name} 终审', 'data': None})


@contracts_bp.route('/api/contracts/<int:contract_id>/cost/dept-reject', methods=['POST'])
@token_required
def dept_reject_cost(contract_id):
    """部门负责人驳回：pending_dept → rejected，退回项目负责人修改。"""
    payload = request.current_user
    username = payload['username']
    data = request.get_json(silent=True) or {}
    reason = (data.get('reason') or '').strip()
    if not reason:
        return jsonify({'code': 400, 'message': '请填写驳回理由', 'data': None})

    db = get_db()
    cursor = db.cursor()
    row, dept_leader, finance, owner = _get_contract_cost_basics(contract_id)
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    if not dept_leader or dept_leader['username'] != username:
        return jsonify({'code': 403, 'message': '仅该项目所属部门的主任可驳回', 'data': None})
    if row['cost_status'] != 'pending_dept':
        return jsonify({'code': 400, 'message': f'当前状态 {row["cost_status"]} 不可驳回', 'data': None})

    cursor.execute("""
        UPDATE contracts SET
          cost_status='rejected',
          cost_dept_approved_by=?, cost_dept_approved_at=NOW(),
          cost_dept_reject_reason=?
        WHERE id=?
    """, (username, reason, contract_id))
    db.commit()
    record_operation_log(username, '部门驳回', '项目成本审核',
                         f'部门负责人驳回：合同 #{contract_id}，理由={reason}')
    return jsonify({'code': 200, 'message': '已驳回，请通知项目负责人修改', 'data': None})


@contracts_bp.route('/api/contracts/<int:contract_id>/cost/fin-approve', methods=['POST'])
@token_required
def fin_approve_cost(contract_id):
    """财务终审通过：pending_finance → approved。"""
    payload = request.current_user
    username = payload['username']
    db = get_db()
    cursor = db.cursor()

    row, dept_leader, finance, owner = _get_contract_cost_basics(contract_id)
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    if not finance or finance['username'] != username:
        return jsonify({'code': 403, 'message': '仅财务人员可终审', 'data': None})
    if row['cost_status'] != 'pending_finance':
        return jsonify({'code': 400, 'message': f'当前状态 {row["cost_status"]} 不可终审', 'data': None})

    cursor.execute("""
        UPDATE contracts SET
          cost_status='approved',
          cost_fin_approved_by=?, cost_fin_approved_at=NOW(), cost_fin_reject_reason=NULL
        WHERE id=?
    """, (username, contract_id))
    db.commit()
    record_operation_log(username, '财务终审通过', '项目成本审核',
                         f'财务终审通过：合同 #{contract_id}')
    return jsonify({'code': 200, 'message': '终审通过', 'data': None})


@contracts_bp.route('/api/contracts/<int:contract_id>/cost/fin-reject', methods=['POST'])
@token_required
def fin_reject_cost(contract_id):
    """财务驳回：pending_finance → rejected，退回项目负责人修改。"""
    payload = request.current_user
    username = payload['username']
    data = request.get_json(silent=True) or {}
    reason = (data.get('reason') or '').strip()
    if not reason:
        return jsonify({'code': 400, 'message': '请填写驳回理由', 'data': None})

    db = get_db()
    cursor = db.cursor()
    row, dept_leader, finance, owner = _get_contract_cost_basics(contract_id)
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    if not finance or finance['username'] != username:
        return jsonify({'code': 403, 'message': '仅财务人员可终审驳回', 'data': None})
    if row['cost_status'] != 'pending_finance':
        return jsonify({'code': 400, 'message': f'当前状态 {row["cost_status"]} 不可终审驳回', 'data': None})

    cursor.execute("""
        UPDATE contracts SET
          cost_status='rejected',
          cost_fin_approved_by=?, cost_fin_approved_at=NOW(),
          cost_fin_reject_reason=?
        WHERE id=?
    """, (username, reason, contract_id))
    db.commit()
    record_operation_log(username, '财务终审驳回', '项目成本审核',
                         f'财务驳回：合同 #{contract_id}，理由={reason}')
    return jsonify({'code': 200, 'message': '已驳回，请通知项目负责人修改', 'data': None})


@contracts_bp.route('/api/contracts/cost/export', methods=['GET'])
@token_required
def export_contract_costs():
    """导出项目成本核算 Excel。支持按单合同导出（contract_id）或全量。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
    from openpyxl.utils import get_column_letter

    payload = request.current_user
    username = payload['username']
    contract_id = request.args.get('contract_id', type=int)

    db = get_db()
    cursor = db.cursor()

    if contract_id:
        cursor.execute("""
            SELECT c.*, u.name AS owner_name
            FROM contracts c LEFT JOIN users u ON c.owner_id = u.username
            WHERE c.id=?
        """, (contract_id,))
        rows = [cursor.fetchone()] if cursor.rowcount > 0 else []
    else:
        # 列表权限：管理角色看全部；其他人只看自己负责的
        if user_can(username, 'data.view_all') or user_can(username, 'contracts.view_all') \
                or payload.get('role') in ('主任', '院长', '财务'):
            cursor.execute("""
                SELECT c.*, u.name AS owner_name
                FROM contracts c LEFT JOIN users u ON c.owner_id = u.username
                WHERE c.status <> '作废'
                ORDER BY c.cost_status, c.id DESC
            """)
        else:
            cursor.execute("""
                SELECT c.*, u.name AS owner_name
                FROM contracts c LEFT JOIN users u ON c.owner_id = u.username
                WHERE c.status <> '作废' AND c.owner_id=?
                ORDER BY c.cost_status, c.id DESC
            """, (username,))
        rows = cursor.fetchall()

    if not rows:
        return jsonify({'code': 400, 'message': '没有可导出的数据', 'data': None})

    status_label = {
        'draft': '草稿', 'pending_dept': '部门审核中',
        'pending_finance': '财务终审中', 'approved': '已终审', 'rejected': '已驳回',
        None: '草稿', '': '草稿'
    }
    thin = Side(style='thin', color='909399')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_font = Font(bold=True)
    head_align = Alignment(horizontal='center', vertical='center')
    label_align = Alignment(horizontal='center', vertical='center')
    num_align = Alignment(horizontal='right', vertical='center')
    remark_align = Alignment(horizontal='left', vertical='center', wrap_text=True)

    def _f(v):
        try:
            return round(float(v or 0), 2)
        except Exception:
            return 0

    def _parse_json(s):
        if not s:
            return {}
        try:
            v = json.loads(s)
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    # 与页面 ProjectCost.vue rows 定义保持一致
    SHEET_ROWS = [
        ('cost_labor', 'actual_cost_labor', 'labor', '人工成本', '直接成本'),
        ('cost_travel', 'actual_cost_travel', 'travel', '差旅费', '直接成本'),
        ('cost_entertain', 'actual_cost_entertain', 'entertain', '业务招待费', '直接成本'),
        ('cost_outsource', 'actual_cost_outsource', 'outsource', '外协费', '直接成本'),
        ('cost_procurement', 'actual_cost_procurement', 'procurement', '采购费', '直接成本'),
        ('cost_manage', 'actual_cost_manage', 'manage', '管理费', '间接成本'),
        ('cost_other', 'actual_cost_other', 'other', '其他费用', '间接成本'),
    ]

    def _remark_text(key, plan_rk, actual_rk):
        """备注列：计划备注 + 实际备注（人工行含工时/说明），与页面备注单元格内容对应。"""
        parts = []
        pv = plan_rk.get(key)
        pv = pv.get('text') if isinstance(pv, dict) else pv
        if pv and str(pv).strip():
            parts.append(str(pv).strip())
        av = actual_rk.get(key)
        if key == 'labor':
            seg = []
            if isinstance(av, dict):
                hours = av.get('hours')
                if hours:
                    try:
                        seg.append(f"工时：{float(hours):g}")
                    except Exception:
                        pass
                if av.get('desc'):
                    seg.append(str(av['desc']).strip())
                if av.get('text'):
                    seg.append(str(av['text']).strip())
            elif av and str(av).strip():
                seg.append(str(av).strip())
            if seg:
                parts.append('实际：' + '，'.join(seg))
        else:
            t = av.get('text') if isinstance(av, dict) else av
            if t and str(t).strip():
                parts.append('实际：' + str(t).strip())
        return '\n'.join(parts)

    def _fmt_ts(v):
        return str(v)[:19].replace('T', ' ') if v else ''

    def _build_cost_sheet(ws, it):
        """按页面「软件系统研发任务成本核算」竖版核算单格式填充一个工作表。"""
        plan_rk = _parse_json(it.get('cost_remark'))
        actual_rk = _parse_json(it.get('actual_cost_remark'))

        plan_total = round(sum(_f(it.get(k[0])) for k in SHEET_ROWS), 2)
        actual_total = round(sum(_f(it.get(k[1])) for k in SHEET_ROWS), 2)
        investment = _f(it.get('total_amt'))
        plan_tax = _f(it.get('cost_tax'))
        actual_tax = _f(it.get('actual_cost_tax'))
        plan_profit = round(investment - plan_total - plan_tax, 2)
        actual_profit = round(investment - actual_total - actual_tax, 2)
        plan_rate = f"{(plan_profit / investment * 100):.2f}%" if investment > 0 else '—'
        actual_rate = f"{(actual_profit / investment * 100):.2f}%" if investment > 0 else '—'

        # 第1行：标题
        ws.merge_cells('A1:E1')
        t = ws.cell(row=1, column=1, value='软件系统研发任务成本核算')
        t.font = Font(bold=True, size=16)
        t.alignment = head_align
        # 第2行：单位
        ws.merge_cells('A2:E2')
        u = ws.cell(row=2, column=1, value='（单位：元）')
        u.alignment = head_align
        # 第3行：项目信息
        ws.merge_cells('A3:E3')
        info = (f"合同编号：{it.get('contract_no') or '—'}    "
                f"项目名称：{it.get('contract_name') or '—'}    "
                f"客户：{it.get('party_a') or '—'}    "
                f"负责人：{it.get('owner_name') or it.get('owner_id') or '—'}    "
                f"审批状态：{status_label.get(it.get('cost_status'), it.get('cost_status') or '草稿')}")
        ic = ws.cell(row=3, column=1, value=info)
        ic.alignment = Alignment(horizontal='left', vertical='center')
        ic.font = Font(color='606266')

        # 第4-5行：表头
        ws.merge_cells('A4:B4')
        ws.merge_cells('C4:D4')
        ws.merge_cells('E4:E5')
        for coord, val in [('A4', '要素'), ('C4', '总体情况'), ('E4', '备注'),
                           ('A5', '大类'), ('B5', '明细'), ('C5', '计划'), ('D5', '实际')]:
            c = ws[coord]
            c.value = val
            c.font = head_font
            c.alignment = head_align
            c.fill = PatternFill('solid', fgColor='f5f7fa')
        for r in (4, 5):
            for col in range(1, 6):
                ws.cell(row=r, column=col).border = border

        # 数据行（第6行起）：直接成本(5行合并大类) + 间接成本(2行合并大类)
        row = 6
        cat_start = {}
        for idx, (pk, ak, rk, name, cat) in enumerate(SHEET_ROWS):
            r = row + idx
            if cat not in cat_start:
                cat_start[cat] = r
            ws.cell(row=r, column=2, value=name)
            ws.cell(row=r, column=3, value=_f(it.get(pk))).number_format = '0.00'
            ws.cell(row=r, column=4, value=_f(it.get(ak))).number_format = '0.00'
            ws.cell(row=r, column=5, value=_remark_text(rk, plan_rk, actual_rk))
        ws.merge_cells(start_row=cat_start['直接成本'], start_column=1,
                       end_row=cat_start['直接成本'] + 4, end_column=1)
        ws.merge_cells(start_row=cat_start['间接成本'], start_column=1,
                       end_row=cat_start['间接成本'] + 1, end_column=1)
        for cat, r0 in cat_start.items():
            c = ws.cell(row=r0, column=1, value=cat)
            c.alignment = label_align
        for idx in range(7):
            r = row + idx
            ws.cell(row=r, column=2).alignment = label_align
            for col in (3, 4):
                ws.cell(row=r, column=col).alignment = num_align
            ws.cell(row=r, column=5).alignment = remark_align
            for col in range(1, 6):
                ws.cell(row=r, column=col).border = border

        # 汇总行：成本合计 / 投资金额 / 税费 / 净利润 / 净利润率
        r = row + 7
        summary = [
            ('成本合计', plan_total, actual_total, '', '0.00'),
            ('投资金额', investment, '—', '取合同总额', '0.00'),
            ('税费', plan_tax, actual_tax,
             _remark_text('tax', plan_rk, actual_rk), '0.00'),
            ('净利润', plan_profit, actual_profit, '', '0.00'),
            ('净利润率', plan_rate, actual_rate, '', None),
        ]
        for label, pv, av, remark, nf in summary:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
            lc = ws.cell(row=r, column=1, value=label)
            lc.font = head_font
            lc.alignment = label_align
            pc = ws.cell(row=r, column=3, value=pv)
            ac = ws.cell(row=r, column=4, value=av)
            for c in (pc, ac):
                c.alignment = num_align
                c.font = head_font
                if nf:
                    c.number_format = nf
            # 净利润为负标红，与页面 neg 样式一致
            if label in ('净利润', '净利润率'):
                if isinstance(pv, (int, float)) and pv < 0:
                    pc.font = Font(bold=True, color='f56c6c')
                if isinstance(av, (int, float)) and av < 0:
                    ac.font = Font(bold=True, color='f56c6c')
            if remark:
                rc = ws.cell(row=r, column=5, value=remark)
                rc.alignment = remark_align
            for col in range(1, 6):
                ws.cell(row=r, column=col).border = border
            r += 1

        # 拟制/审核行
        draft_by = it.get('cost_submitted_by') or it.get('owner_name') or it.get('owner_id') or '—'
        audit_parts = []
        if it.get('cost_dept_approved_by'):
            audit_parts.append(f"部门-{it['cost_dept_approved_by']}（{_fmt_ts(it.get('cost_dept_approved_at'))}）")
        if it.get('cost_fin_approved_by'):
            audit_parts.append(f"财务-{it['cost_fin_approved_by']}（{_fmt_ts(it.get('cost_fin_approved_at'))}）")
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=5)
        sc = ws.cell(row=r, column=1,
                     value=f"拟制：{draft_by}        审核：{'、'.join(audit_parts) if audit_parts else '—'}")
        sc.alignment = Alignment(horizontal='left', vertical='center')
        r += 1

        # 说明行（与页面 sheet-hint 一致）
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=5)
        hc = ws.cell(row=r, column=1,
                     value=('说明：成本合计 = 人工费 + 差旅费 + 业务招待费 + 外协费 + 管理费（不含税费）；'
                            '净利润 = 投资金额 − 成本合计 − 税费；净利润率 = 净利润 ÷ 投资金额。'
                            '金额单位元，精确到分（0.01元）。'))
        hc.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
        hc.font = Font(color='909399', size=9)

        # 列宽与行高
        for col, w in zip('ABCDE', (10, 14, 14, 14, 45)):
            ws.column_dimensions[col].width = w
        ws.row_dimensions[3].height = 20
        for idx in range(7):
            ws.row_dimensions[row + idx].height = 30

    wb = Workbook()
    ws = wb.active
    used_names = set()
    for i, it in enumerate(rows):
        if i == 0:
            cur_ws = ws
        else:
            cur_ws = wb.create_sheet()
        # Sheet 名：合同编号/名称，去非法字符，最长 28，保证唯一
        base = (it.get('contract_no') or it.get('contract_name') or f"合同{it.get('id')}") or f"合同{it.get('id')}"
        base = ''.join(ch for ch in str(base)[:28] if ch not in '[]:*?/\\')
        name = base or f"合同{it.get('id')}"
        while name in used_names:
            name = f"{name[:24]}_{i}"
        used_names.add(name)
        cur_ws.title = name
        _build_cost_sheet(cur_ws, it)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    if contract_id and rows:
        no = str(rows[0].get('contract_no') or rows[0].get('id') or '')
        no = ''.join(ch for ch in no if ch not in '[]:*?/\\')
        filename = f'项目成本核算_{no}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
    else:
        filename = f'项目成本核算_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
    from flask import send_file
    return send_file(buf,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True,
                     download_name=filename)


@contracts_bp.route('/api/contracts/<int:contract_id>/owner', methods=['PATCH', 'POST'])
@token_required
def update_contract_owner(contract_id):
    payload = request.current_user

    if not user_can(payload['username'], 'data.view_all'):
        return jsonify({'code': 403, 'message': '无权修改负责人', 'data': None})

    data = request.get_json(silent=True) or {}
    if not data:
        return jsonify({'code': 400, 'message': '请求数据为空', 'data': None})

    owner_id = data.get('owner_id')

    if not owner_id:
        return jsonify({'code': 400, 'message': '请选择负责人', 'data': None})

    db = get_db()
    cursor = db.cursor()

    try:
        cursor.execute("UPDATE contracts SET owner_id = ? WHERE id = ?", (owner_id, contract_id))
        db.commit()

        return jsonify({'code': 200, 'message': '负责人修改成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


# ==================== 合同销售分成 ====================

@contracts_bp.route('/api/contracts/<int:contract_id>/commissions', methods=['GET'])
@token_required
def get_contract_commissions(contract_id):
    """获取合同的销售分成列表。"""
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT id, total_amt, contract_name, owner_id FROM contracts WHERE id=?", (contract_id,))
    c = cur.fetchone()
    if not c:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    cur.execute(
        "SELECT cc.username, cc.ratio, u.name "
        "FROM contract_commissions cc LEFT JOIN users u ON cc.username = u.username "
        "WHERE cc.contract_id=? ORDER BY cc.ratio DESC",
        (contract_id,)
    )
    rows = [{'username': r['username'], 'name': r['name'] or r['username'], 'ratio': float(r['ratio'])}
            for r in cur.fetchall()]
    return jsonify({
        'code': 200, 'message': 'OK',
        'data': {
            'contract_id': contract_id,
            'contract_name': c['contract_name'],
            'total_amt': float(c['total_amt'] or 0),
            'owner_id': c['owner_id'],
            'commissions': rows,
        }
    })


@contracts_bp.route('/api/contracts/<int:contract_id>/commissions', methods=['POST'])
@token_required
def save_contract_commissions(contract_id):
    """保存合同销售分成（整体替换）。仅主任/院长。
    body: {commissions: [{username, ratio}, ...]}  ratio之和必须=100
    """
    payload = request.current_user
    if not user_can(payload['username'], 'data.view_all'):
        return jsonify({'code': 403, 'message': '无权设置分成', 'data': None})
    data = request.get_json(silent=True) or {}
    items = data.get('commissions') or []
    if not isinstance(items, list):
        return jsonify({'code': 400, 'message': 'commissions 必须是数组', 'data': None})
    # 校验
    total_ratio = 0
    seen = set()
    for item in items:
        u = (item.get('username') or '').strip()
        r = float(item.get('ratio') or 0)
        if not u:
            return jsonify({'code': 400, 'message': '分成人员用户名不能为空', 'data': None})
        if r < 0 or r > 100:
            return jsonify({'code': 400, 'message': f'比例 {r}% 超出范围(0-100)', 'data': None})
        if u in seen:
            return jsonify({'code': 400, 'message': f'人员 {u} 重复', 'data': None})
        seen.add(u)
        total_ratio += r
    if items and abs(total_ratio - 100.0) > 0.01:
        return jsonify({'code': 400, 'message': f'分成比例之和为 {total_ratio}%，必须等于 100%', 'data': None})

    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT 1 FROM contracts WHERE id=?", (contract_id,))
    if not cur.fetchone():
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    operator = payload['username']
    try:
        # 整体替换：先删后插
        cur.execute("DELETE FROM contract_commissions WHERE contract_id=?", (contract_id,))
        for item in items:
            u = (item.get('username') or '').strip()
            r = float(item.get('ratio') or 0)
            cur.execute(
                "INSERT INTO contract_commissions (contract_id, username, ratio, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (contract_id, u, r, operator, now)
            )
        db.commit()
        try:
            record_operation_log(operator, '设置分成', '合同管理',
                                 f'合同ID={contract_id} 设置销售分成：'
                                 + ', '.join(f"{it['username']}={it.get('ratio',0)}%" for it in items)
                                 if items else f'合同ID={contract_id} 清除分成')
        except Exception:
            pass
        return jsonify({'code': 200, 'message': '分成保存成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


# ==================== 框架合同验收记录 ====================

def _sync_contract_acceptance_fields(cur, contract_id):
    """根据验收记录同步合同的 income/待验收额/验收日期/税额，确保合同管理与验收管理数据联动。
    税额为验收记录级字段：合同税额 = SUM(记录税额)
    含税收入 = SUM(acceptance_amount) + SUM(记录税额)
    待验收合同额 = 合同额 - 含税收入
    验收日期 = 最近一次验收日期
    """
    cur.execute(
        "SELECT COALESCE(SUM(acceptance_amount), 0), COALESCE(SUM(tax_amount), 0), MAX(acceptance_date) "
        "FROM contract_acceptances WHERE contract_id=?",
        (contract_id,)
    )
    row = cur.fetchone()
    acc_total = float(row[0] or 0)
    acc_tax = float(row[1] or 0)
    latest_date = row[2]
    cur.execute("SELECT COALESCE(total_amt, 0) FROM contracts WHERE id=?", (contract_id,))
    crow = cur.fetchone()
    if not crow:
        return
    total_amt = float(crow[0] or 0)
    income_with_tax = acc_total + acc_tax
    cur.execute(
        "UPDATE contracts SET income=?, pending_acceptance_amount=?, acceptance_date=?, tax_amount=? WHERE id=?",
        (income_with_tax, total_amt - income_with_tax, latest_date, acc_tax, contract_id)
    )
    auto_complete_if_paid_off(cur, contract_id, strict=True)


@contracts_bp.route('/api/contracts/<int:contract_id>/acceptances', methods=['GET'])
@token_required
def get_acceptances(contract_id):
    """获取框架合同的验收记录列表（含每次验收的分成分配）。"""
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT id, is_framework, total_amt, contract_name FROM contracts WHERE id=?", (contract_id,))
    c = cur.fetchone()
    if not c:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    cur.execute(
        "SELECT id, acceptance_date, acceptance_amount, note, created_by, created_at "
        "FROM contract_acceptances WHERE contract_id=? ORDER BY acceptance_date DESC",
        (contract_id,)
    )
    rows = [dict(r) for r in cur.fetchall()]
    # 查每条验收的分成
    for r in rows:
        cur.execute(
            "SELECT username, ratio FROM acceptance_commissions WHERE acceptance_id=? ORDER BY ratio DESC",
            (r['id'],)
        )
        r['commissions'] = [{'username': cr['username'], 'ratio': float(cr['ratio'])} for cr in cur.fetchall()]
    total_accepted = sum(float(r['acceptance_amount'] or 0) for r in rows)
    return jsonify({
        'code': 200, 'message': 'OK',
        'data': {
            'contract_id': contract_id,
            'contract_name': c['contract_name'],
            'is_framework': int(c['is_framework'] or 0),
            'total_amt': float(c['total_amt'] or 0),
            'total_accepted': round(total_accepted, 2),
            'acceptances': rows,
        }
    })


@contracts_bp.route('/api/contracts/<int:contract_id>/acceptances', methods=['POST'])
@token_required
def add_acceptance(contract_id):
    """新增一条验收记录（可同时传入分成）。
    body: {acceptance_date, acceptance_amount, note, commissions: [{username, ratio}]}
    管理员或合同负责人可用。
    """
    payload = request.current_user
    username = payload['username']
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT owner_id FROM contracts WHERE id=?", (contract_id,))
    c = cur.fetchone()
    if not c:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    if not user_can(username, 'data.view_all') and c['owner_id'] != username:
        return jsonify({'code': 403, 'message': '无权操作非自己负责的合同验收', 'data': None})

    data = request.get_json(silent=True) or {}
    acc_date = (data.get('acceptance_date') or '').strip()
    acc_amt = float(data.get('acceptance_amount') or 0)
    if not acc_date:
        return jsonify({'code': 400, 'message': '验收日期不能为空', 'data': None})
    if acc_amt == 0:
        return jsonify({'code': 400, 'message': '收入不能为0（正数为验收，负数为核减）', 'data': None})
    commissions = data.get('commissions') or []
    # 校验分成
    total_ratio = 0
    seen = set()
    for item in commissions:
        u = (item.get('username') or '').strip()
        r = float(item.get('ratio') or 0)
        if not u:
            return jsonify({'code': 400, 'message': '分成人员用户名不能为空', 'data': None})
        if u in seen:
            return jsonify({'code': 400, 'message': f'人员 {u} 重复', 'data': None})
        seen.add(u)
        total_ratio += r
    if commissions and abs(total_ratio - 100.0) > 0.01:
        return jsonify({'code': 400, 'message': f'分成比例之和为 {total_ratio}%，必须等于 100%', 'data': None})

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    operator = payload['username']
    # 记录级税额：显式传入则用传入值；未传入且为该合同首条验收时继承合同现有税额，避免丢失
    tax_in = data.get('tax_amount')
    try:
        acc_tax = float(tax_in) if tax_in not in (None, '') else None
    except (TypeError, ValueError):
        acc_tax = None
    if acc_tax is None:
        cur.execute("SELECT COUNT(*) AS n FROM contract_acceptances WHERE contract_id=?", (contract_id,))
        is_first = int(cur.fetchone()['n'] or 0) == 0
        if is_first:
            cur.execute("SELECT COALESCE(tax_amount, 0) AS t FROM contracts WHERE id=?", (contract_id,))
            acc_tax = float(cur.fetchone()['t'] or 0)
        else:
            acc_tax = 0.0
    try:
        cur.execute(
            "INSERT INTO contract_acceptances (contract_id, acceptance_date, acceptance_amount, tax_amount, note, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (contract_id, acc_date, acc_amt, acc_tax, data.get('note', ''), operator, now)
        )
        acc_id = cur.lastrowid
        # 写入验收级分成
        for item in commissions:
            u = (item.get('username') or '').strip()
            r = float(item.get('ratio') or 0)
            cur.execute(
                "INSERT INTO acceptance_commissions (acceptance_id, username, ratio, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (acc_id, u, r, operator, now)
            )
        # 联动同步：更新合同的收入/待验收额/验收日期
        _sync_contract_acceptance_fields(cur, contract_id)
        db.commit()
        try:
            record_operation_log(operator, '新增验收', '合同管理',
                                 f'合同ID={contract_id} 验收日期={acc_date} 金额={acc_amt}'
                                 + (f' 分成={commissions}' if commissions else ''))
        except Exception:
            pass
        return jsonify({'code': 200, 'message': '验收记录添加成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@contracts_bp.route('/api/contracts/acceptances/<int:acc_id>', methods=['PUT'])
@token_required
def update_acceptance(acc_id):
    """编辑一条验收记录（日期/金额/验收情况，可选分成）。

    body: {acceptance_date, acceptance_amount, note, commissions?: [{username, ratio}]}
    仅可修改记录自身字段，不允许变更所属合同。
    """
    payload = request.current_user
    if not user_can(payload['username'], 'data.view_all'):
        return jsonify({'code': 403, 'message': '无权编辑验收记录', 'data': None})
    db = get_db()
    cur = db.cursor()
    cur.execute(
        "SELECT id, contract_id, acceptance_date, acceptance_amount, note "
        "FROM contract_acceptances WHERE id=?",
        (acc_id,)
    )
    row = cur.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '验收记录不存在', 'data': None})
    contract_id = row['contract_id']

    data = request.get_json(silent=True) or {}
    acc_date = (data.get('acceptance_date') or '').strip()
    try:
        acc_amt = float(data.get('acceptance_amount') if data.get('acceptance_amount') is not None else row['acceptance_amount'])
    except (TypeError, ValueError):
        return jsonify({'code': 400, 'message': '收入金额格式不正确', 'data': None})
    note = data.get('note', row['note'] or '')
    if not acc_date:
        return jsonify({'code': 400, 'message': '验收日期不能为空', 'data': None})
    if acc_amt == 0:
        return jsonify({'code': 400, 'message': '收入不能为0（正数为验收，负数为核减）', 'data': None})

    commissions = data.get('commissions')
    if commissions is not None:
        total_ratio = 0
        seen = set()
        for item in commissions:
            u = (item.get('username') or '').strip()
            r = float(item.get('ratio') or 0)
            if not u:
                return jsonify({'code': 400, 'message': '分成人员用户名不能为空', 'data': None})
            if u in seen:
                return jsonify({'code': 400, 'message': f'人员 {u} 重复', 'data': None})
            seen.add(u)
            total_ratio += r
        if commissions and abs(total_ratio - 100.0) > 0.01:
            return jsonify({'code': 400, 'message': f'分成比例之和为 {total_ratio}%，必须等于 100%', 'data': None})

    try:
        cur.execute(
            "UPDATE contract_acceptances SET acceptance_date=?, acceptance_amount=?, note=? WHERE id=?",
            (acc_date, acc_amt, note, acc_id)
        )
        # 可选：同步更新税额（记录级）与合同的业务方向（合同级）
        tax_amount = data.get('tax_amount')
        business_direction = (data.get('business_direction') or '').strip()
        if tax_amount is not None:
            try:
                tax_amount = float(tax_amount)
            except (TypeError, ValueError):
                tax_amount = None
        # 税额仅修改当前这条验收记录，不影响同合同其他记录
        if tax_amount is not None:
            cur.execute("UPDATE contract_acceptances SET tax_amount=? WHERE id=?", (tax_amount, acc_id))
        if business_direction:
            cur.execute("UPDATE contracts SET business_direction=? WHERE id=?", (business_direction, contract_id))
        # 传入 commissions 时整体替换该验收的分成
        if commissions is not None:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            cur.execute("DELETE FROM acceptance_commissions WHERE acceptance_id=?", (acc_id,))
            for item in commissions:
                u = (item.get('username') or '').strip()
                r = float(item.get('ratio') or 0)
                cur.execute(
                    "INSERT INTO acceptance_commissions (acceptance_id, username, ratio, created_by, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (acc_id, u, r, payload['username'], now)
                )
        # 联动同步：重新计算合同的收入/待验收额/验收日期
        _sync_contract_acceptance_fields(cur, contract_id)
        db.commit()
        try:
            record_operation_log(payload['username'], '编辑验收', '合同管理',
                                 f'验收记录ID={acc_id} 合同ID={contract_id} '
                                 f'日期 {row["acceptance_date"]}→{acc_date} '
                                 f'金额 {row["acceptance_amount"]}→{acc_amt}')
        except Exception:
            pass
        return jsonify({'code': 200, 'message': '验收记录已更新', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@contracts_bp.route('/api/contracts/acceptances/<int:acc_id>', methods=['DELETE'])
@token_required
def delete_acceptance(acc_id):
    """删除一条验收记录（同时删除其分成）。"""
    payload = request.current_user
    if not user_can(payload['username'], 'data.view_all'):
        return jsonify({'code': 403, 'message': '无权删除验收记录', 'data': None})
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT contract_id, acceptance_amount FROM contract_acceptances WHERE id=?", (acc_id,))
    row = cur.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '验收记录不存在', 'data': None})
    try:
        cur.execute("DELETE FROM acceptance_commissions WHERE acceptance_id=?", (acc_id,))
        cur.execute("DELETE FROM contract_acceptances WHERE id=?", (acc_id,))
        # 联动同步：重新计算合同的收入/待验收额/验收日期
        _sync_contract_acceptance_fields(cur, row['contract_id'])
        db.commit()
        try:
            record_operation_log(payload['username'], '删除验收', '合同管理',
                                 f'删除验收记录 ID={acc_id}（合同ID={row["contract_id"]} 金额={row["acceptance_amount"]}）')
        except Exception:
            pass
        return jsonify({'code': 200, 'message': '删除成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


# ==================== 合同月度预计填报 ====================

@contracts_bp.route('/api/contracts/<int:contract_id>/forecast', methods=['GET'])
@token_required
def get_forecast(contract_id):
    """获取合同某年各月预计验收/回款填报数据。"""
    year = request.args.get('year', type=int) or datetime.now().year
    db = get_db()
    cur = db.cursor()
    cur.execute(
        "SELECT month, expected_acceptance, expected_payment, note "
        "FROM contract_monthly_forecast WHERE contract_id=? AND year=? ORDER BY month",
        (contract_id, year)
    )
    rows = cur.fetchall()
    return jsonify({'code': 200, 'data': [dict(r) for r in rows]})


@contracts_bp.route('/api/contracts/<int:contract_id>/forecast', methods=['POST'])
@token_required
def save_forecast(contract_id):
    """批量保存合同月度预计验收/回款填报。
    body: { year: 2026, items: [{ month: 9, expected_acceptance: 100000, expected_payment: 50000 }, ...] }
    权限：管理员或合同负责人可填报。
    """
    payload = request.current_user
    username = payload['username']
    data = request.get_json(silent=True) or {}
    year = data.get('year') or datetime.now().year
    items = data.get('items') or []

    db = get_db()
    cur = db.cursor()

    # 权限校验
    cur.execute("SELECT owner_id FROM contracts WHERE id=?", (contract_id,))
    row = cur.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})
    is_owner = row['owner_id'] == username
    can_manage = user_can(username, 'data.view_all') or user_can(username, 'contracts.view_all')
    if not (is_owner or can_manage):
        return jsonify({'code': 403, 'message': '仅合同负责人或管理员可填报', 'data': None})

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    try:
        for item in items:
            m = int(item.get('month', 0))
            if m < 1 or m > 12:
                continue
            # 填报单位为万元，精确到分（6位小数，0.000001万=0.01元）
            acc = round(float(item.get('expected_acceptance') or 0), 6)
            pay = round(float(item.get('expected_payment') or 0), 6)
            note = item.get('note', '')

            cur.execute(
                "SELECT id FROM contract_monthly_forecast WHERE contract_id=? AND year=? AND month=?",
                (contract_id, year, m)
            )
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    "UPDATE contract_monthly_forecast SET expected_acceptance=?, expected_payment=?, note=?, updated_by=?, updated_at=? "
                    "WHERE id=?",
                    (acc, pay, note, username, now, existing['id'])
                )
            else:
                cur.execute(
                    "INSERT INTO contract_monthly_forecast (contract_id, year, month, expected_acceptance, expected_payment, note, created_by, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (contract_id, year, m, acc, pay, note, username, now)
                )
        db.commit()
        try:
            record_operation_log(username, '填报月度预计', '合同管理',
                                 f'合同ID={contract_id} 年度={year} {len(items)}条记录')
        except Exception:
            pass
        return jsonify({'code': 200, 'message': '保存成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@contracts_bp.route('/api/contracts/import-parse', methods=['POST'])
@token_required
def import_parse_contracts():
    if 'file' not in request.files:
        return jsonify({'code': 400, 'message': '请选择文件', 'data': None})

    file = request.files['file']
    if file.filename == '':
        return jsonify({'code': 400, 'message': '请选择文件', 'data': None})

    if not file.filename.endswith(('.xlsx', '.xls')):
        return jsonify({'code': 400, 'message': '仅支持Excel文件（.xlsx/.xls）', 'data': None})

    try:
        from openpyxl import load_workbook

        wb = load_workbook(BytesIO(file.read()), data_only=True)
        ws = wb.active

        headers = [cell.value for cell in ws[1]]
        col_map = {}
        for idx, header in enumerate(headers):
            header = str(header).strip() if header else ''
            if header == '合同编号':
                col_map['contract_no'] = idx
            elif header == '合同名称':
                col_map['contract_name'] = idx
            elif header == '甲方':
                col_map['party_a'] = idx
            elif header == '项目令号':
                col_map['project_order_no'] = idx
            elif header == '合同总额(元)':
                col_map['total_amt'] = idx
            elif header == '签约日期':
                col_map['sign_date'] = idx
            elif header == '业态':
                col_map['business_type'] = idx
            elif header == '密级':
                col_map['classification'] = idx
            elif header == '负责人':
                col_map['owner_name'] = idx
            elif header == '验收节点':
                col_map['acceptance_nodes'] = idx
            elif header == '回款节点':
                col_map['payment_nodes'] = idx

        required_cols = ['contract_no', 'contract_name', 'total_amt']
        for col in required_cols:
            if col not in col_map:
                return jsonify({'code': 400, 'message': f'缺少必要列：{col}', 'data': None})

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT contract_no FROM contracts")
        existing_nos = set(row[0] for row in cursor.fetchall())

        rows = []
        batch_nos = set()
        valid_count = 0

        for row_idx in range(2, ws.max_row + 1):
            row_data = {}
            errors = []

            for key, idx in col_map.items():
                cell = ws.cell(row=row_idx, column=idx + 1)
                value = cell.value

                if key == 'total_amt':
                    if value is None:
                        errors.append('合同总额不能为空')
                    else:
                        try:
                            value = float(value)
                        except:
                            errors.append('合同总额格式错误')
                elif key == 'sign_date':
                    if value:
                        if isinstance(value, datetime):
                            value = value.strftime('%Y-%m-%d')
                        else:
                            value = str(value)[:10]

                row_data[key] = value

            contract_no = row_data.get('contract_no')
            if contract_no:
                contract_no = str(contract_no).strip()
                row_data['contract_no'] = contract_no

                if contract_no in existing_nos:
                    errors.append('合同编号已存在')
                if contract_no in batch_nos:
                    errors.append('批内合同编号重复')
                batch_nos.add(contract_no)

            contract_name = row_data.get('contract_name')
            if not contract_name:
                errors.append('合同名称不能为空')

            valid = len(errors) == 0
            if valid:
                valid_count += 1

            rows.append({
                'row_index': row_idx,
                'data': row_data,
                'valid': valid,
                'errors': errors
            })

        return jsonify({
            'code': 200,
            'message': '解析成功',
            'data': {
                'total': len(rows),
                'valid_count': valid_count,
                'invalid_count': len(rows) - valid_count,
                'rows': rows
            }
        })

    except Exception as e:
        return jsonify({'code': 500, 'message': f'解析失败：{str(e)}', 'data': None})


@contracts_bp.route('/api/contracts/import-execute', methods=['POST'])
@token_required
def import_execute_contracts():
    payload = request.current_user
    data = request.get_json(silent=True) or {}
    if not data or not isinstance(data, list):
        return jsonify({'code': 400, 'message': '数据格式错误', 'data': None})

    db = get_db()
    cursor = db.cursor()

    success_count = 0
    fail_count = 0
    results = []

    cursor.execute("SELECT contract_no FROM contracts")
    existing_nos = set(row[0] for row in cursor.fetchall())

    for item in data:
        row_data = item.get('data', {})
        row_index = item.get('row_index', 0)

        contract_no = row_data.get('contract_no')
        if not contract_no or contract_no in existing_nos:
            results.append({
                'row_index': row_index,
                'success': False,
                'message': '合同编号已存在或为空'
            })
            fail_count += 1
            continue

        try:
            cursor.execute("""
                INSERT INTO contracts
                (contract_no, party_a, project_order_no, total_amt, paid_amt, sign_date, owner_id, status,
                 contract_name, classification, is_audit, pending_acceptance_amount,
                 cost, gross_profit, acceptance_date, expected_income_date,
                 expected_income_year, business_type, total_cost, acceptance_nodes, payment_nodes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """, (
                contract_no,
                row_data.get('party_a'),
                row_data.get('project_order_no'),
                row_data.get('total_amt', 0) or 0,
                0,
                row_data.get('sign_date'),
                payload['username'],
                '执行中',
                row_data.get('contract_name'),
                row_data.get('classification'),
                0,
                0,
                0,
                0,
                '',
                '',
                None,
                row_data.get('business_type'),
                row_data.get('acceptance_nodes'),
                row_data.get('payment_nodes')
            ))

            existing_nos.add(contract_no)
            success_count += 1
            results.append({
                'row_index': row_index,
                'success': True,
                'message': '导入成功'
            })
        except Exception as e:
            fail_count += 1
            results.append({
                'row_index': row_index,
                'success': False,
                'message': str(e)
            })

    db.commit()

    return jsonify({
        'code': 200,
        'message': '导入完成',
        'data': {
            'total': len(data),
            'success_count': success_count,
            'fail_count': fail_count,
            'results': results
        }
    })


@contracts_bp.route('/api/contracts/<int:contract_id>', methods=['DELETE'])
@token_required
def delete_contract(contract_id):
    payload = request.current_user
    if not user_can(payload['username'], 'data.view_all'):
        return jsonify({'code': 403, 'message': '权限不足，仅主任和院长可删除合同', 'data': None})

    db = get_db()
    cursor = db.cursor()

    try:
        cursor.execute("SELECT contract_name, contract_no FROM contracts WHERE id=?", (contract_id,))
        row = cursor.fetchone()
        contract_info = f"{row['contract_name']}（{row['contract_no']}）" if row else f"ID:{contract_id}"

        cursor.execute("DELETE FROM payment_records WHERE contract_id = ?", (contract_id,))
        cursor.execute("DELETE FROM contracts WHERE id=?", (contract_id,))
        db.commit()

        record_operation_log(payload['username'], '删除', '合同', f'删除合同：{contract_info}')

        return jsonify({'code': 200, 'message': '合同删除成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@contracts_bp.route('/api/contracts/upload', methods=['POST'])
@token_required
def upload_contract_file():
    contract_id = request.form.get('contract_id', type=int)
    file_type = request.form.get('file_type')

    if file_type not in ('contract', 'tech'):
        return jsonify({'code': 400, 'message': '无效的文件类型', 'data': None})

    if 'file' not in request.files:
        return jsonify({'code': 400, 'message': '请选择文件', 'data': None})

    file = request.files['file']
    if file.filename == '':
        return jsonify({'code': 400, 'message': '请选择文件', 'data': None})

    # 扩展名白名单校验，防止上传可执行/脚本文件
    ext = os.path.splitext(file.filename)[1].lower().lstrip('.')
    if ext not in CONTRACT_FILE_EXTENSIONS:
        return jsonify({'code': 400, 'message': f'不支持的文件格式（允许：{"、".join(sorted(CONTRACT_FILE_EXTENSIONS))}）', 'data': None})

    os.makedirs(UPLOAD_DIR, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    # contract_id 为 int、file_type 已白名单校验、ext 已白名单校验，文件名无注入风险
    filename = f"{contract_id}_{file_type}_{timestamp}.{ext}"
    file_path = os.path.join(UPLOAD_DIR, filename)

    file.save(file_path)

    db = get_db()
    cursor = db.cursor()

    if file_type == 'contract':
        cursor.execute("UPDATE contracts SET contract_file_path = ? WHERE id = ?", (f"uploads/contracts/{filename}", contract_id))
    elif file_type == 'tech':
        cursor.execute("UPDATE contracts SET tech_agreement_file_path = ? WHERE id = ?", (f"uploads/contracts/{filename}", contract_id))

    db.commit()

    return jsonify({'code': 200, 'message': '文件上传成功', 'data': {'file_path': f"uploads/contracts/{filename}"}})


@contracts_bp.route('/api/contracts/<int:contract_id>/file', methods=['DELETE'])
@token_required
def delete_contract_file(contract_id):
    """删除合同附件：清空字段并移除物理文件。"""
    file_type = request.args.get('file_type')
    if file_type not in ('contract', 'tech'):
        return jsonify({'code': 400, 'message': '无效的文件类型', 'data': None})

    column = 'contract_file_path' if file_type == 'contract' else 'tech_agreement_file_path'
    db = get_db()
    row = db.execute(f"SELECT {column} AS path FROM contracts WHERE id = ?", (contract_id,)).fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})

    db.execute(f"UPDATE contracts SET {column} = NULL WHERE id = ?", (contract_id,))
    db.commit()

    stored = row['path'] or ''
    if stored:
        target = os.path.join(UPLOAD_DIR, os.path.basename(stored))
        try:
            if os.path.isfile(target):
                os.remove(target)
        except OSError:
            from flask import current_app
            current_app.logger.exception("合同附件清理失败 contract=%s file=%s", contract_id, stored)
            record_operation_log(request.current_user['username'], '清理失败', '合同附件',
                                 f'合同ID {contract_id} 已解除关联，需清理文件 {stored}')
            return jsonify({'code': 500, 'message': '附件已解除关联，文件清理失败，请联系管理员', 'data': None})

    label = '合同文本' if file_type == 'contract' else '技术协议'
    record_operation_log(request.current_user['username'], '删除', '合同附件',
                         f"合同ID {contract_id} 删除{label}：{stored}")
    return jsonify({'code': 200, 'message': '附件已删除', 'data': None})


@contracts_bp.route('/api/contracts/test-download', methods=['GET'])
def test_download_route():
    return jsonify({'code': 200, 'message': '测试路由工作正常', 'data': None})


@contracts_bp.route('/api/download-contract', methods=['GET'])
def download_contract_file():
    token = request.headers.get('Authorization', '').replace('Bearer ', '')
    if not token:
        token = request.args.get('token', '')
    payload = verify_token(token)
    if not payload:
        return jsonify({'code': 401, 'message': '登录已过期', 'data': None})

    contract_id = request.args.get('id', type=int)
    file_type = request.args.get('type')

    if not contract_id or not file_type:
        return jsonify({'code': 400, 'message': '参数错误', 'data': None})

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,))
    row = cursor.fetchone()

    if not row:
        return jsonify({'code': 404, 'message': '合同不存在', 'data': None})

    row_dict = dict(row)

    if file_type == 'contract':
        file_path = row_dict.get('contract_file_path')
    elif file_type == 'tech':
        file_path = row_dict.get('tech_agreement_file_path')
    else:
        return jsonify({'code': 400, 'message': '无效的文件类型', 'data': None})

    if not file_path:
        return jsonify({'code': 404, 'message': '文件不存在', 'data': None})

    filename = os.path.basename(file_path)
    full_path = os.path.join(UPLOAD_DIR, filename)

    if not os.path.exists(full_path):
        return jsonify({'code': 404, 'message': '文件不存在', 'data': None})

    return send_from_directory(UPLOAD_DIR, filename, as_attachment=False)


def register_routes(app):
    app.register_blueprint(contracts_bp)


# ==================== 验收管理 ====================

@contracts_bp.route('/api/acceptances', methods=['GET'])
@token_required
def get_acceptance_list():
    """验收列表：每笔验收记录一行，附带合同上下文与累计已验收额。"""
    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        SELECT ca.id AS acceptance_id, ca.acceptance_date, ca.acceptance_amount, ca.note,
               ca.tax_amount, ca.created_by, ca.created_at,
               c.id AS contract_id, c.contract_name, c.contract_no, c.party_a,
               c.total_amt, c.income, c.business_direction, c.status,
               (SELECT COALESCE(SUM(ca2.acceptance_amount), 0)
                FROM contract_acceptances ca2
                WHERE ca2.contract_id = c.id) AS cumulative_accepted
        FROM contract_acceptances ca
        JOIN contracts c ON ca.contract_id = c.id
        ORDER BY ca.acceptance_date DESC, c.sign_date DESC
    """)
    rows = [dict(r) for r in cursor.fetchall()]
    for r in rows:
        total = float(r.get('total_amt') or 0)
        cum = float(r.get('cumulative_accepted') or 0)
        r['pending_acceptance_amount'] = round(total - cum, 2)
    return jsonify({'code': 200, 'data': rows})


def _acceptance_key(contract, day, note):
    text = str(note or '').strip()
    if text.startswith('【验收单:') and '】' in text:
        return contract, 'doc', text.split('】', 1)[0][5:].strip().casefold()
    return contract, 'date', str(day)[:10]


def _import_note(data):
    number = str(data.get('document_no') or '').strip()
    note = str(data.get('note') or data.get('acceptance_note') or '').strip()
    return f'【验收单:{number}】{note}' if number else note


@contracts_bp.route('/api/acceptances/import', methods=['POST'])
@token_required
def import_acceptances():
    """导入验收数据：每行创建一笔验收记录（税额随记录保存），并可选更新合同级字段(业务方向)。
    必填：合同编号、验收日期、验收金额(元)。可选：验收情况、收入(元)、税额(元)、业务方向。
    """
    payload = request.current_user
    username = payload['username']

    data = request.get_json(silent=True)
    # 兼容前端发送裸数组或 {rows: [...]} 两种形式
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = data.get('rows') or data.get('data') or []
    else:
        rows = []
    if not rows:
        return jsonify({'code': 400, 'message': '无有效数据', 'data': None})

    db = get_db()
    cursor = db.cursor()

    # 预加载所有合同编号 → id 映射
    cursor.execute("SELECT id, contract_no FROM contracts WHERE contract_no IS NOT NULL")
    no_map = {r['contract_no']: r['id'] for r in cursor.fetchall()}

    # 防重复：同一合同 + 验收日期 已存在则跳过
    cursor.execute("SELECT contract_id, acceptance_date, note FROM contract_acceptances")
    existing = {_acceptance_key(r['contract_id'], r['acceptance_date'], r['note']) for r in cursor.fetchall()}

    def _parse_amt(val):
        if val is None or val == '':
            return None
        try:
            return float(val)  # 元，无需单位转换
        except Exception:
            return None

    def _parse_date(val):
        if not val:
            return None
        if isinstance(val, datetime):
            return val.strftime('%Y-%m-%d')
        return str(val)[:10]

    success_count = 0
    fail_count = 0
    results = []
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    affected_contracts = set()  # 记录受影响的合同，用于联动同步

    for item in rows:
        row_data = item.get('data', item) if isinstance(item, dict) else {}
        row_index = item.get('row_index', 0) if isinstance(item, dict) else 0

        contract_no = str(row_data.get('contract_no') or '').strip()
        if not contract_no:
            fail_count += 1
            results.append({'row_index': row_index, 'success': False, 'message': '合同编号为空'})
            continue

        contract_id = no_map.get(contract_no)
        if not contract_id:
            fail_count += 1
            results.append({'row_index': row_index, 'success': False, 'message': f'合同编号不存在：{contract_no}'})
            continue

        acc_date = _parse_date(row_data.get('acceptance_date'))
        acc_amt_yuan = _parse_amt(row_data.get('acceptance_amount'))
        if not acc_date:
            fail_count += 1
            results.append({'row_index': row_index, 'success': False, 'message': '验收日期为空或格式错误'})
            continue
        if acc_amt_yuan is None or acc_amt_yuan == 0:
            fail_count += 1
            results.append({'row_index': row_index, 'success': False, 'message': '收入为空或为0（正数验收，负数核减）'})
            continue

        note = _import_note(row_data)
        key = _acceptance_key(contract_id, acc_date, note)
        if key in existing:
            fail_count += 1
            results.append({'row_index': row_index, 'success': False, 'message': '验收单号或无单号验收日期重复'})
            continue


        try:
            # 记录级税额：显式传入则用传入值；未传入且为该合同首条验收时继承合同现有税额，避免丢失
            tax_yuan = _parse_amt(row_data.get('tax_amount'))
            if tax_yuan is None:
                cursor.execute("SELECT COUNT(*) AS n FROM contract_acceptances WHERE contract_id=?", (contract_id,))
                if int(cursor.fetchone()['n'] or 0) == 0:
                    cursor.execute("SELECT COALESCE(tax_amount, 0) AS t FROM contracts WHERE id=?", (contract_id,))
                    tax_yuan = float(cursor.fetchone()['t'] or 0)
                else:
                    tax_yuan = 0.0

            # 1) 创建验收记录（税额随记录保存）
            cursor.execute(
                "INSERT INTO contract_acceptances (contract_id, acceptance_date, acceptance_amount, tax_amount, note, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (contract_id, acc_date, acc_amt_yuan, tax_yuan, note, username, now)
            )
            existing.add(key)
            affected_contracts.add(contract_id)

            # 2) 可选：更新合同级字段（业务方向）。
            # 收入/待验收额/验收日期/合同税额由下方 _sync_contract_acceptance_fields 自动联动
            bd = str(row_data.get('business_direction') or '').strip()
            if bd:
                cursor.execute("UPDATE contracts SET business_direction=? WHERE id=?", (bd, contract_id))

            success_count += 1
            results.append({'row_index': row_index, 'success': True, 'message': '验收记录已创建'})
        except Exception as e:
            fail_count += 1
            results.append({'row_index': row_index, 'success': False, 'message': str(e)})

    # 联动同步：更新所有受影响合同的收入/待验收额/验收日期
    for cid in affected_contracts:
        try:
            _sync_contract_acceptance_fields(cursor, cid)
        except Exception:
            pass

    db.commit()
    if success_count > 0:
        record_operation_log(username, '导入', '验收管理', f'导入验收记录：成功{success_count}条，失败{fail_count}条')

    return jsonify({
        'code': 200,
        'message': '导入完成',
        'data': {
            'total': len(rows),
            'success_count': success_count,
            'fail_count': fail_count,
            'results': results
        }
    })


@contracts_bp.route('/api/acceptances/import-parse', methods=['POST'])
@token_required
def parse_acceptance_excel():
    """解析验收导入Excel文件，返回预览数据。"""
    if 'file' not in request.files:
        return jsonify({'code': 400, 'message': '请选择文件', 'data': None})

    file = request.files['file']
    if file.filename == '':
        return jsonify({'code': 400, 'message': '请选择文件', 'data': None})

    if not file.filename.endswith(('.xlsx', '.xls')):
        return jsonify({'code': 400, 'message': '仅支持Excel文件（.xlsx/.xls）', 'data': None})

    try:
        from openpyxl import load_workbook
        import re

        wb = load_workbook(BytesIO(file.read()), data_only=True)
        ws = wb.active

        def _norm(h):
            """规范化表头：去除所有空白字符（含全角空格、换行、制表符）。"""
            if h is None:
                return ''
            s = str(h)
            # 去除全角空格、普通空格、换行、回车、制表符及不可见字符
            s = re.sub(r'[\s\u3000\xa0\u200b\ufeff]+', '', s)
            return s

        # 字段匹配规则（精确匹配优先，再按包含关键词回退）
        # 收入即验收金额：收入列的值直接作为本次验收金额
        field_rules = [
            ('contract_no', ['合同编号', '合同号', '编号', '合同Code']),
            ('contract_name', ['合同名称', '合同名']),
            ('party_a', ['甲方']),
            ('total_amt', ['合同额(元)', '合同总额(元)', '合同额', '合同金额(元)', '合同金额', '合同总价(元)']),
            ('tax_amount', ['税额(元)', '税额', '税金']),
            ('acceptance_date', ['验收日期', '验收时间']),
            ('acceptance_amount', ['收入(元)', '收入', '验收金额(元)', '验收金额', '验收额(元)', '验收额', '本次验收金额']),
            ('document_no', ['验收单号', '验收单编号', '里程碑编号']),
            ('note', ['验收情况', '验收备注', '备注', '说明']),
            ('pending_acceptance_amount', ['待验收合同额(元)', '待验收合同额', '待验收金额(元)', '待验收']),
            ('business_direction', ['业务方向']),
        ]

        def _match_field(norm_header):
            """返回该规范化表头对应的字段 key，无匹配返回 None。"""
            # 先精确匹配
            for key, aliases in field_rules:
                if norm_header in aliases:
                    return key
            # 再包含匹配（如表头为"合同编号 "已去除空白，或"甲方单位"含"甲方"）
            for key, aliases in field_rules:
                for alias in aliases:
                    if alias and alias in norm_header:
                        return key
            return None

        # 自动定位表头行：扫描前 5 行，找到含"合同编号"特征的那一行
        header_row_idx = None
        max_scan = min(5, ws.max_row or 1)
        for r in range(1, max_scan + 1):
            row_vals = [(_norm(c.value)) for c in ws[r]]
            # 检测是否有合同编号特征列
            matched = False
            for v in row_vals:
                if v and ('合同编号' in v or '合同号' in v or v == '编号'):
                    matched = True
                    break
            if matched:
                header_row_idx = r
                break

        if header_row_idx is None:
            # 回退：默认第1行为表头
            header_row_idx = 1

        raw_headers = [cell.value for cell in ws[header_row_idx]]
        norm_headers = [_norm(h) for h in raw_headers]
        col_map = {}
        for idx, nh in enumerate(norm_headers):
            if not nh:
                continue
            key = _match_field(nh)
            if key and key not in col_map:
                col_map[key] = idx

        if 'contract_no' not in col_map:
            detected = [h for h in norm_headers if h]
            return jsonify({
                'code': 400,
                'message': f'缺少必要列：合同编号。检测到的表头(第{header_row_idx}行)：{detected}',
                'data': None
            })
        if 'acceptance_date' not in col_map:
            return jsonify({'code': 400, 'message': '缺少必要列：验收日期', 'data': None})
        if 'acceptance_amount' not in col_map:
            return jsonify({'code': 400, 'message': '缺少必要列：收入', 'data': None})

        # 查询数据库已存在的验收记录（合同编号+验收日期），用于重复检测
        try:
            db = get_db()
            cur = db.cursor()
            cur.execute(
                "SELECT c.contract_no, ca.acceptance_date, ca.note FROM contract_acceptances ca "
                "JOIN contracts c ON ca.contract_id = c.id WHERE c.contract_no IS NOT NULL"
            )
            db_existing = {_acceptance_key(r['contract_no'], r['acceptance_date'], r['note']) for r in cur.fetchall()}
        except Exception:
            db_existing = set()

        rows = []
        valid_count = 0
        # 文件内重复检测：记录本文件中已出现过的 (合同编号, 验收日期)
        file_seen = set()

        for row_idx in range(header_row_idx + 1, ws.max_row + 1):
            row_data = {}
            errors = []

            for key, idx in col_map.items():
                value = ws.cell(row=row_idx, column=idx + 1).value
                if key == 'acceptance_date' and value:
                    if isinstance(value, datetime):
                        value = value.strftime('%Y-%m-%d')
                    else:
                        value = str(value)[:10]
                row_data[key] = value

            contract_no = str(row_data.get('contract_no') or '').strip()
            if not contract_no:
                errors.append('合同编号不能为空')

            acc_date = row_data.get('acceptance_date')
            if not acc_date:
                errors.append('验收日期不能为空')

            acc_amt = row_data.get('acceptance_amount')
            if acc_amt is None or acc_amt == '':
                errors.append('收入不能为空')
            else:
                try:
                    if float(acc_amt) == 0:
                        errors.append('收入不能为0（正数验收，负数核减）')
                except Exception:
                    errors.append('收入格式错误')

            # 重复检测：合同编号+验收日期 在数据库或本文件中已存在
            dup_key = _acceptance_key(contract_no, acc_date, _import_note(row_data))
            if contract_no and acc_date:
                if dup_key in db_existing:
                    errors.append('系统中已存在该合同此验收单或无单号日期的验收记录（重复导入）')
                elif dup_key in file_seen:
                    errors.append('文件内重复：该合同此验收单或无单号日期已在本文件中出现')

            valid = len(errors) == 0
            if valid:
                valid_count += 1
                file_seen.add(dup_key)

            rows.append({
                'row_index': row_idx,
                'data': row_data,
                'valid': valid,
                'errors': errors
            })

        return jsonify({
            'code': 200,
            'message': '解析成功',
            'data': {
                'total': len(rows),
                'valid_count': valid_count,
                'invalid_count': len(rows) - valid_count,
                'rows': rows
            }
        })

    except Exception as e:
        return jsonify({'code': 500, 'message': f'解析失败：{str(e)}', 'data': None})

