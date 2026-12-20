from flask import request, jsonify, Response
from datetime import datetime, timedelta
import json
import re

from extensions import (
    get_db, token_required, admin_required,
    record_operation_log, update_customer_last_follow, user_can,
)

from . import misc_bp


@misc_bp.route('/api/business_stage_logs', methods=['GET'])
@token_required
def get_stage_logs():
    business_id = request.args.get('business_id')

    db = get_db()
    cursor = db.cursor()

    if business_id:
        cursor.execute("SELECT * FROM business_stage_logs WHERE business_id = ? ORDER BY changed_at DESC", (business_id,))
    else:
        cursor.execute("SELECT * FROM business_stage_logs ORDER BY changed_at DESC")

    rows = cursor.fetchall()
    logs = []
    for row in rows:
        logs.append(dict(row))

    return jsonify({'code': 200, 'message': 'success', 'data': logs})


@misc_bp.route('/api/follow_logs', methods=['GET'])
@token_required
def get_follow_logs():
    ref_type = request.args.get('ref_type')
    ref_id = request.args.get('ref_id')
    keyword = request.args.get('keyword')

    db = get_db()
    cursor = db.cursor()

    conditions = []
    params = []

    if ref_type:
        conditions.append("fl.ref_type = ?")
        params.append(ref_type)

    if ref_id:
        conditions.append("fl.ref_id = ?")
        params.append(ref_id)

    if keyword:
        conditions.append("(fl.content LIKE ? OR fl.subject LIKE ? OR fl.participants LIKE ? OR u.name LIKE ?)")
        keyword_pattern = f'%{keyword}%'
        params.extend([keyword_pattern, keyword_pattern, keyword_pattern, keyword_pattern])

    where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""

    query = f"""
        SELECT fl.*, u.name as user_name
        FROM follow_logs fl
        LEFT JOIN users u ON fl.user_id = u.username
        {where_clause}
        ORDER BY fl.created_at DESC
    """

    cursor.execute(query, params)

    rows = cursor.fetchall()
    logs = []
    for row in rows:
        logs.append(dict(row))

    return jsonify({'code': 200, 'message': 'success', 'data': logs})


@misc_bp.route('/api/follow_logs', methods=['POST'])
@token_required
def create_follow_log():
    payload = request.current_user
    data = request.get_json(silent=True) or {}
    username = payload['username']

    db = get_db()
    cursor = db.cursor()

    try:
        cursor.execute("""
            INSERT INTO follow_logs
            (ref_type, ref_id, user_id, content, log_time, subject, participants, location, next_plan)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data.get('ref_type'), data.get('ref_id'), username,
            data.get('content'), data.get('log_time'), data.get('subject'),
            data.get('participants'), data.get('location'), data.get('next_plan')
        ))
        db.commit()

        ref_type = data.get('ref_type')
        ref_id = data.get('ref_id')
        if ref_type == 'customer' and ref_id:
            update_customer_last_follow(ref_id)

        return jsonify({'code': 200, 'message': '跟进记录添加成功', 'data': {'id': cursor.lastrowid}})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@misc_bp.route('/api/follow_logs/<int:log_id>', methods=['DELETE'])
@token_required
def delete_follow_log(log_id):
    payload = request.current_user
    role = payload.get('role', '')
    username = payload.get('username', '')

    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT user_id FROM follow_logs WHERE id = ?", (log_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({'code': 404, 'message': '跟进记录不存在', 'data': None})

    if not user_can(username, 'data.view_all') and row['user_id'] != username:
        return jsonify({'code': 403, 'message': '权限不足，只能删除自己的跟进记录', 'data': None})

    try:
        cursor.execute("DELETE FROM follow_logs WHERE id = ?", (log_id,))
        db.commit()

        return jsonify({'code': 200, 'message': '跟进记录删除成功', 'data': None})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': str(e), 'data': None})


@misc_bp.route('/api/pool', methods=['GET'])
@token_required
def get_pool():
    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT c.*, u.name as previous_owner_name
        FROM customers c
        LEFT JOIN users u ON c.previous_owner = u.username
        WHERE c.owner_id IS NULL OR c.owner_id = ''
        ORDER BY c.created_at DESC
    """)
    rows = cursor.fetchall()
    pool_data = []
    today = datetime.now().date()
    for row in rows:
        item = dict(row)
        item['quality_score'] = 65 + (item.get('id', 0) % 35)

        last_follow = item.get('last_follow')
        if last_follow:
            try:
                follow_date = datetime.strptime(str(last_follow), '%Y-%m-%d').date()
                days_unfollowed = (today - follow_date).days
            except:
                days_unfollowed = 0
        else:
            created_at = item.get('created_at')
            if created_at:
                try:
                    create_date = datetime.strptime(str(created_at), '%Y-%m-%d').date()
                    days_unfollowed = (today - create_date).days
                except:
                    days_unfollowed = 0
            else:
                days_unfollowed = 0
        item['days_unfollowed'] = days_unfollowed

        pool_data.append(item)

    return jsonify({'code': 200, 'message': 'success', 'data': pool_data})


@misc_bp.route('/api/pool/claim', methods=['POST'])
@token_required
def claim_pool():
    payload = request.current_user
    data = request.get_json()
    customer_ids = data.get('customer_ids', [])

    if not customer_ids:
        return jsonify({'code': 400, 'message': '请选择要认领的客户', 'data': None})

    db = get_db()
    cursor = db.cursor()

    username = payload.get('username', '')

    try:
        placeholders = ','.join('?' * len(customer_ids))
        cursor.execute(f"""
            UPDATE customers
            SET owner_id = ?, last_follow = ?
            WHERE id IN ({placeholders}) AND (owner_id IS NULL OR owner_id = '')
        """, (username, datetime.now().strftime('%Y-%m-%d'), *customer_ids))

        db.commit()
        record_operation_log(username, '认领', '公海池', f'认领客户，数量:{cursor.rowcount}，ID:{customer_ids}')
        return jsonify({'code': 200, 'message': f'成功认领 {cursor.rowcount} 条线索', 'data': {'claimed_count': cursor.rowcount}})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': f'认领失败: {str(e)}', 'data': None})


@misc_bp.route('/api/pool/release', methods=['POST'])
@token_required
def release_pool():
    payload = request.current_user
    if not user_can(payload['username'], 'data.view_all'):
        return jsonify({'code': 403, 'message': '无权操作', 'data': None})

    data = request.get_json()
    customer_ids = data.get('customer_ids', [])

    if not customer_ids:
        return jsonify({'code': 400, 'message': '请选择要释放的客户', 'data': None})

    db = get_db()
    cursor = db.cursor()

    try:
        placeholders = ','.join('?' * len(customer_ids))
        cursor.execute(f"""
            UPDATE customers
            SET previous_owner = owner_id, owner_id = '', last_follow = NULL
            WHERE id IN ({placeholders}) AND owner_id IS NOT NULL AND owner_id != ''
        """, (*customer_ids,))
        released_count = cursor.rowcount
        cursor.execute(f"DELETE FROM customer_owners WHERE customer_id IN ({placeholders})",
                       (*customer_ids,))

        db.commit()
        record_operation_log(payload['username'], '释放', '公海池', f'释放客户到公海池，数量:{released_count}，ID:{customer_ids}')
        return jsonify({'code': 200, 'message': f'成功释放 {released_count} 条客户到公海池', 'data': {'released_count': released_count}})
    except Exception as e:
        db.rollback()
        return jsonify({'code': 500, 'message': f'释放失败: {str(e)}', 'data': None})


@misc_bp.route('/api/workhours', methods=['GET'])
@token_required
def get_workhours():
    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT wh.*, b.title as project_name, u.name as user_name
        FROM work_hours wh
        LEFT JOIN business b ON wh.business_id = b.id
        LEFT JOIN users u ON wh.user_id = u.username
        ORDER BY wh.work_date DESC
    """)
    rows = cursor.fetchall()
    workhours = []
    for row in rows:
        item = dict(row)
        item['date'] = item.pop('work_date')
        item['task_name'] = item.get('description', '')[:20]
        workhours.append(item)

    return jsonify({'code': 200, 'message': 'success', 'data': workhours})


@misc_bp.route('/api/projects', methods=['GET'])
@token_required
def get_projects():
    """项目分配页项目列表（全量活跃商机）。

    项目成员分配权限由 workhours.py 的 _can_manage_assignment 控制
    （workhour.manage 或项目负责人/项目经理），页面需展示全部项目供分配。
    """
    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT b.id, b.title as project_name, c.name as customer_name,
               b.created_at as start_date, b.predict_date as end_date,
               b.stage, b.status, b.project_manager as manager,
               b.owner_id, u.name as owner_name,
               b.amount, b.probability, b.cust_id, b.note
        FROM business b
        LEFT JOIN customers c ON b.cust_id = c.id
        LEFT JOIN users u ON b.owner_id = u.username
        WHERE b.status = 'active'
        ORDER BY b.created_at DESC
    """)
    rows = cursor.fetchall()
    projects = []
    for row in rows:
        item = dict(row)
        stage_progress = {
            '需求确认': 20, '方案报价': 40, '商务谈判': 60,
            '合同签署': 80, '项目启动': 90, '实施中': 95, '已完成': 100
        }
        item['progress'] = stage_progress.get(item.get('stage'), 30)
        status_map = {'active': '进行中'}
        item['status'] = status_map.get(item.get('status'), item.get('status', '进行中'))

        cursor.execute("""
            SELECT u.name FROM project_assignments pa
            LEFT JOIN users u ON pa.user_id = u.username
            WHERE pa.project_type = 'business' AND pa.project_id = ?
        """, (item['id'],))
        members = cursor.fetchall()
        item['team_members'] = [m[0] for m in members]
        if not item['team_members'] and item['manager']:
            item['team_members'] = [item['manager']]

        projects.append(item)

    return jsonify({'code': 200, 'message': 'success', 'data': projects})


@misc_bp.route('/api/search', methods=['GET'])
@token_required
def search():
    payload = request.current_user
    username = payload['username']
    role = payload['role']
    keyword = request.args.get('keyword', '')

    db = get_db()
    cursor = db.cursor()
    kw = f'%{keyword}%'

    if user_can(username, 'data.view_all'):
        cursor.execute("SELECT id, name, company, phone, level, source FROM customers WHERE name LIKE ? OR company LIKE ?", (kw, kw))
    else:
        cursor.execute("SELECT id, name, company, phone, level, source FROM customers WHERE (owner_id = ?) AND (name LIKE ? OR company LIKE ?)", (username, kw, kw))
    customers = [dict(row) for row in cursor.fetchall()]

    if user_can(username, 'data.view_all'):
        cursor.execute("SELECT id, title, amount, stage, probability, owner_id FROM business WHERE title LIKE ? OR stage LIKE ?", (kw, kw))
    else:
        cursor.execute("SELECT id, title, amount, stage, probability, owner_id FROM business WHERE owner_id = ? AND (title LIKE ? OR stage LIKE ?)", (username, kw, kw))
    business = [dict(row) for row in cursor.fetchall()]

    if user_can(username, 'data.view_all'):
        cursor.execute("SELECT id, contract_name, contract_no, total_amt, sign_date FROM contracts WHERE contract_name LIKE ? OR contract_no LIKE ?", (kw, kw))
    else:
        cursor.execute("SELECT id, contract_name, contract_no, total_amt, sign_date FROM contracts WHERE owner_id = ? AND (contract_name LIKE ? OR contract_no LIKE ?)", (username, kw, kw))
    contracts = [dict(row) for row in cursor.fetchall()]

    if user_can(username, 'data.view_all'):
        cursor.execute("""
            SELECT fl.id, fl.ref_type, fl.ref_id, fl.content, fl.subject, fl.created_at, u.name as user_name
            FROM follow_logs fl
            LEFT JOIN users u ON fl.user_id = u.username
            WHERE fl.content LIKE ? OR fl.subject LIKE ? OR fl.participants LIKE ?
        """, (kw, kw, kw))
    else:
        cursor.execute("""
            SELECT fl.id, fl.ref_type, fl.ref_id, fl.content, fl.subject, fl.created_at, u.name as user_name
            FROM follow_logs fl
            LEFT JOIN users u ON fl.user_id = u.username
            WHERE fl.user_id = ? AND (fl.content LIKE ? OR fl.subject LIKE ? OR fl.participants LIKE ?)
        """, (username, kw, kw, kw))
    follow_logs = [dict(row) for row in cursor.fetchall()]

    return jsonify({'code': 200, 'message': 'success', 'data': {
        'customers': customers,
        'business': business,
        'contracts': contracts,
        'follow_logs': follow_logs
    }})


@misc_bp.route('/api/qa', methods=['POST'])
@token_required
def qa():
    payload = request.current_user
    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    stream = bool(data.get('stream', False))
    history = data.get('history') or []
    username = payload.get('username', '')

    if stream:
        # 流式：独立连接，避免请求上下文在生成器执行前释放
        def generate():
            from extensions import open_db
            conn = open_db()
            cursor = conn.cursor()
            try:
                for event in process_question_llm_stream(question, cursor, username, history):
                    yield event
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        return Response(generate(), content_type='text/event-stream')

    db = get_db()
    cursor = db.cursor()
    # 非流式：消费流式事件，拼接正文（忽略进度/思考过程事件）
    parts = []
    for event in process_question_llm_stream(question, cursor, username, history):
        if not event.startswith('data:'):
            continue
        body = event[5:].strip()
        if body == '[DONE]':
            continue
        try:
            obj = json.loads(body)
        except Exception:
            continue
        if obj.get('type') in ('status', 'reasoning'):
            continue
        if obj.get('answer'):
            parts.append(obj['answer'])

    answer = ''.join(parts) if parts else process_question_rule(question, cursor, payload)
    return jsonify({'code': 200, 'message': 'success', 'data': {'answer': answer}})


# ==================== 通用工作总结 / 分析（开放问题兜底） ====================

_SUMMARY_WORDS = ('总结', '汇总', '分析', '汇报', '概况', '复盘', '业绩', '盘点', '梳理', '对比')


def _is_summary_question(q):
    """判断是否为总结/分析/复盘类开放问题。"""
    if any(w in q for w in _SUMMARY_WORDS):
        return True
    return '工作' in q and any(w in q for w in ('怎么样', '如何', '情况', '干了', '做了', '成果', '进展'))


def _period_end_of_month(d):
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


def _parse_period(q):
    """解析问题中的时间范围，返回 (开始日, 结束日, 中文标签)。默认今年。"""
    today = datetime.now()
    m_year = re.search(r'(20\d{2})\s*年', q)
    if '今年' in q or '本年' in q:
        year = today.year
    elif '去年' in q:
        year = today.year - 1
    elif '前年' in q:
        year = today.year - 2
    elif m_year:
        year = int(m_year.group(1))
    else:
        year = today.year

    m_near = re.search(r'(?:近|最近)\s*(\d+)\s*个?月', q)
    if m_near:
        n = max(1, min(int(m_near.group(1)), 24))
        start_d = today - timedelta(days=30 * n)
        return start_d.strftime('%Y-%m-%d'), today.strftime('%Y-%m-%d'), f'近{n}个月'

    if '本月' in q or '这个月' in q:
        start_d = today.replace(day=1)
        return start_d.strftime('%Y-%m-%d'), _period_end_of_month(today).strftime('%Y-%m-%d'), f'{year}年{today.month}月'

    if '本季度' in q or '这个季度' in q:
        qn = (today.month - 1) // 3 + 1
        sm = 3 * (qn - 1) + 1
        start_d = datetime(year, sm, 1)
        end_d = _period_end_of_month(datetime(year, sm + 2, 1))
        return start_d.strftime('%Y-%m-%d'), end_d.strftime('%Y-%m-%d'), f'{year}年第{qn}季度'

    return f'{year}-01-01', f'{year}-12-31', f'{year}年'


def _resolve_scope(q, cursor, username, can_view_all):
    """解析问题中的统计对象：部门 / 个人；无法识别时按权限取全院或本人。

    返回 (范围标签, 成员用户名列表或None表示不限, 成员姓名串)
    """
    # 无全院数据权限时，只能统计本人，避免越权查看他人/部门数据
    if not can_view_all:
        cursor.execute("SELECT username, name FROM users WHERE username = ?", (username,))
        r = cursor.fetchone()
        name = (r['name'] if r else None) or username
        return f'{name}（本人）', [username], name

    cursor.execute("SELECT DISTINCT department FROM users WHERE department IS NOT NULL AND department <> ''")
    depts = [r['department'] for r in cursor.fetchall()]
    account = re.search(r'@([\w.\-]+)', q, flags=re.ASCII)
    if account:
        cursor.execute("SELECT username, name FROM users WHERE username = ?", (account.group(1),))
        user = cursor.fetchone()
        if not user:
            return '未找到指定账号，请核对 @用户名。', [], ''
        return user['name'] or user['username'], [user['username']], user['name'] or ''
    dept = next((d for d in depts if d in q), None)
    if not dept:
        for d in depts:
            short = d[:-2] if d.endswith('中心') else d
            if short and len(short) >= 2 and short in q:
                dept = d
                break
    if dept:
        cursor.execute("SELECT username, name FROM users WHERE department = ?", (dept,))
        rows = cursor.fetchall()
        return f'部门「{dept}」', [r['username'] for r in rows], '、'.join(r['name'] or r['username'] for r in rows)

    cursor.execute("SELECT username, name FROM users WHERE name IS NOT NULL AND name <> ''")
    matches = [r for r in cursor.fetchall() if r['name'] in q]
    if len(matches) == 1:
        r = matches[0]
        return r['name'], [r['username']], r['name']
    if matches:
        return '匹配到多名员工，请使用 @用户名。', [], ''
    return '全院', None, ''


def _wan(v):
    return f'{float(v or 0) / 10000:,.2f}万元'


def build_summary_context(question, cursor, username, can_view_all=None):
    """为总结/分析类问题汇总 CRM 数据；非该类问题返回 None。"""
    if not _is_summary_question(question):
        return None
    if can_view_all is None:
        try:
            can_view_all = user_can(username, 'data.view_all')
        except Exception:
            can_view_all = False

    start, end, period_label = _parse_period(question)
    scope_label, members, member_names = _resolve_scope(question, cursor, username, can_view_all)

    if members == []:
        return scope_label

    def owner_and(col):
        if not members:
            return '', []
        ph = ','.join(['?'] * len(members))
        return f' AND {col} IN ({ph})', list(members)

    def run(sql, params):
        cursor.execute(sql, params)
        return cursor.fetchone() or {}

    c_owner, c_members = owner_and('c.owner_id')
    b_owner, b_members = owner_and('b.owner_id')
    v_owner, v_members = owner_and('v.visitor_id')
    w_owner, w_members = owner_and('w.user_id')
    cu_owner, cu_members = owner_and('cu.owner_id')

    # 合同：本年新签 / 本年验收 / 本年回款
    sign = run(
        "SELECT COUNT(*) cnt, COALESCE(SUM(c.total_amt),0) amt FROM contracts c "
        "WHERE c.status != '已终止' AND LEFT(c.sign_date,10) BETWEEN ? AND ?" + c_owner,
        [start, end] + c_members
    )
    acc = run(
        "SELECT COUNT(*) n, COALESCE(SUM(ca.acceptance_amount),0) amt "
        "FROM contract_acceptances ca JOIN contracts c ON ca.contract_id = c.id "
        "WHERE c.status != '已终止' AND ca.acceptance_date BETWEEN ? AND ?" + c_owner,
        [start, end] + c_members
    )
    pay = run(
        "SELECT COUNT(*) n, COALESCE(SUM(pr.amount),0) amt "
        "FROM payment_records pr JOIN contracts c ON pr.contract_id = c.id "
        "WHERE c.status != '已终止' AND pr.payment_date BETWEEN ? AND ?" + c_owner,
        [start, end] + c_members
    )
    # 存量：执行中合同的待验收 / 待回款
    stock = run(
        "SELECT COUNT(*) cnt, COALESCE(SUM(c.total_amt),0) amt, "
        "COALESCE(SUM(GREATEST(c.total_amt - COALESCE(a.acc,0) - COALESCE(c.tax_amount,0), 0)),0) pending_acc, "
        "COALESCE(SUM(GREATEST(COALESCE(a.acc,0) + COALESCE(c.tax_amount,0) - COALESCE(c.paid_amt,0), 0)),0) pending_pay "
        "FROM contracts c "
        "LEFT JOIN (SELECT contract_id, SUM(acceptance_amount) acc FROM contract_acceptances GROUP BY contract_id) a "
        "ON a.contract_id = c.id "
        "WHERE c.status = '执行中'" + c_owner,
        c_members
    )
    cursor.execute(
        "SELECT c.contract_name, c.party_a, c.total_amt, c.status, LEFT(c.sign_date,10) d, u.name owner "
        "FROM contracts c LEFT JOIN users u ON c.owner_id = u.username "
        "WHERE c.status != '已终止' AND LEFT(c.sign_date,10) BETWEEN ? AND ?" + c_owner +
        " ORDER BY c.total_amt DESC LIMIT 8",
        [start, end] + c_members
    )
    top_contracts = cursor.fetchall()

    # 商机
    biz = run(
        "SELECT COUNT(*) cnt, COALESCE(SUM(b.amount),0) amt FROM business b "
        "WHERE b.created_at BETWEEN ? AND ? AND b.status <> 'void'" + b_owner,
        [start, end] + b_members
    )
    cursor.execute(
        "SELECT b.stage, COUNT(*) n, COALESCE(SUM(b.amount),0) amt FROM business b "
        "WHERE b.created_at BETWEEN ? AND ? AND b.status <> 'void'" + b_owner +
        " GROUP BY b.stage ORDER BY amt DESC LIMIT 6",
        [start, end] + b_members
    )
    biz_stages = cursor.fetchall()
    active_biz = run(
        "SELECT COUNT(*) cnt, COALESCE(SUM(b.amount),0) amt FROM business b "
        "WHERE b.status = 'active'" + b_owner,
        b_members
    )

    # 客户 / 拜访 / 工时
    cust = run(
        "SELECT COUNT(*) cnt FROM customers cu WHERE cu.created_at BETWEEN ? AND ?" + cu_owner,
        [start, end] + cu_members
    )
    visit = run(
        "SELECT COUNT(*) cnt, COALESCE(SUM(CASE WHEN v.status = 'completed' THEN 1 ELSE 0 END),0) done "
        "FROM visits v WHERE COALESCE(v.actual_date, v.plan_date) BETWEEN ? AND ?" + v_owner,
        [start, end] + v_members
    )
    work = run(
        "SELECT COALESCE(SUM(w.hours),0) h, COUNT(DISTINCT w.user_id) people FROM work_hours w "
        "WHERE w.status = 'approved' AND w.work_date BETWEEN ? AND ?" + w_owner,
        [start, end] + w_members
    )

    lines = [
        f'【统计对象】{scope_label}' + (f'（成员：{member_names}）' if member_names else ''),
        f'【统计期间】{period_label}（{start} ~ {end}）',
        '',
        '【合同】',
        f'- 本期新签合同 {int(sign.get("cnt") or 0)} 份，合同额 {_wan(sign.get("amt"))}',
        f'- 本期验收 {int(acc.get("n") or 0)} 笔，验收额 {_wan(acc.get("amt"))}',
        f'- 本期回款 {int(pay.get("n") or 0)} 笔，回款额 {_wan(pay.get("amt"))}',
        f'- 当前执行中合同 {int(stock.get("cnt") or 0)} 份，合同额 {_wan(stock.get("amt"))}，'
        f'待验收余额 {_wan(stock.get("pending_acc"))}，待回款余额 {_wan(stock.get("pending_pay"))}',
    ]
    if top_contracts:
        lines.append('- 本期金额最大的合同：')
        for i, r in enumerate(top_contracts, 1):
            lines.append(
                f'  {i}. {r["contract_name"] or "-"}｜甲方 {r["party_a"] or "-"}｜{_wan(r["total_amt"])}｜'
                f'{r["status"] or "-"}｜{r["d"] or "-"}｜负责人 {r["owner"] or "-"}'
            )
    lines += [
        '',
        '【商机】',
        f'- 本期新增商机 {int(biz.get("cnt") or 0)} 个，合计 {_wan(biz.get("amt"))}',
        f'- 当前跟进中商机 {int(active_biz.get("cnt") or 0)} 个，合计 {_wan(active_biz.get("amt"))}',
    ]
    if biz_stages:
        lines.append('- 本期新增商机的阶段分布：' + '；'.join(
            f'{r["stage"] or "未设置"} {int(r["n"])} 个/{_wan(r["amt"])}' for r in biz_stages))
    lines += [
        '',
        '【客户与过程】',
        f'- 本期新增客户 {int(cust.get("cnt") or 0)} 家',
        f'- 本期拜访 {int(visit.get("cnt") or 0)} 次（已完成 {int(visit.get("done") or 0)} 次）',
        f'- 本期已审批工时 {float(work.get("h") or 0):,.1f} 小时，涉及 {int(work.get("people") or 0)} 人',
    ]
    return '\n'.join(lines)


# ==================== 实时天气（Open-Meteo 免费接口） ====================

_WMO_TEXT = {
    0: '晴', 1: '大部晴朗', 2: '多云', 3: '阴', 45: '雾', 48: '雾凇',
    51: '小毛毛雨', 53: '毛毛雨', 55: '强毛毛雨', 56: '冻毛毛雨', 57: '强冻毛毛雨',
    61: '小雨', 63: '中雨', 65: '大雨', 66: '冻雨', 67: '强冻雨',
    71: '小雪', 73: '中雪', 75: '大雪', 77: '雪粒',
    80: '小阵雨', 81: '阵雨', 82: '强阵雨', 85: '小阵雪', 86: '强阵雪',
    95: '雷阵雨', 96: '雷阵雨伴小冰雹', 99: '雷阵雨伴大冰雹',
}


def _detect_weather_question(q):
    """识别天气类问题，返回 {city, day}；非天气问题返回 None。"""
    if not any(w in q for w in ('天气', '气温', '温度', '下雨', '降雨', '下雪', '降雪', '冷不冷', '热不热')):
        return None
    m = re.search(r'([\u4e00-\u9fa5]{2,8}?)(?:市|区|县)?(?:今天|明天|后天|今日|明日|现在|当前|的)?(?:天气|气温|温度)', q)
    city = ''
    if m:
        city = m.group(1)
        for w in ('今天', '明天', '后天', '今日', '明日', '现在', '当前', '最近', '请问', '帮我查', '查一下', '看看', '一下'):
            city = city.replace(w, '')
    day = '今天'
    if '后天' in q:
        day = '后天'
    elif '明天' in q or '明日' in q:
        day = '明天'
    return {'city': city.strip() or None, 'day': day}


def _fetch_weather(city, day):
    """调用 Open-Meteo 获取指定城市天气，返回 Markdown 文本；失败返回 None。"""
    try:
        import requests as rq
        city = city or '合肥'
        g = rq.get('https://geocoding-api.open-meteo.com/v1/search',
                   params={'name': city, 'count': 1, 'language': 'zh', 'format': 'json'}, timeout=6).json()
        results = g.get('results') or []
        if not results:
            return None
        loc = results[0]
        f = rq.get('https://api.open-meteo.com/v1/forecast', params={
            'latitude': loc['latitude'], 'longitude': loc['longitude'],
            'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m',
            'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max',
            'timezone': 'Asia/Shanghai', 'forecast_days': 3,
        }, timeout=8).json()
        idx = {'今天': 0, '明天': 1, '后天': 2}[day]
        cur = f.get('current') or {}
        daily = f.get('daily') or {}
        code = (daily.get('weather_code') or [None] * 3)[idx]
        tmax = (daily.get('temperature_2m_max') or [None] * 3)[idx]
        tmin = (daily.get('temperature_2m_min') or [None] * 3)[idx]
        rain = (daily.get('precipitation_probability_max') or [None] * 3)[idx]
        date_str = (daily.get('time') or [''] * 3)[idx]
        place = loc.get('name') or city
        admin = loc.get('admin1') or ''
        if admin and admin != place:
            place = admin if place in admin else f'{admin}{place}'
        lines = [
            f'**{place} · {day}天气**（{date_str}）',
            '',
            f'- 天气：{_WMO_TEXT.get(code, "未知")}',
        ]
        if idx == 0 and cur.get('temperature_2m') is not None:
            lines.append(f'- 当前气温：{cur["temperature_2m"]}°C（体感 {cur.get("apparent_temperature")}°C）')
            lines.append(f'- 相对湿度：{cur.get("relative_humidity_2m")}%，风速：{cur.get("wind_speed_10m")} km/h')
        lines += [
            f'- 气温：{tmin} ~ {tmax}°C',
            f'- 降水概率：{rain}%',
            '',
            '数据来源：Open-Meteo 实时气象数据',
        ]
        return '\n'.join(lines)
    except Exception as e:
        print(f'[Weather] 获取失败: {e}')
        return None


def _relay_llm_stream(lines, state):
    """把 LLM 流式响应转成前端 SSE 事件，state['received'] 标记是否产出正文。"""
    for line in lines:
        if not line:
            continue
        line = line.decode('utf-8')
        if not line.startswith('data:'):
            continue
        try:
            data = json.loads(line[5:])
            if 'choices' in data and data['choices']:
                delta = data['choices'][0].get('delta', {})
                reasoning = delta.get('reasoning_content') or delta.get('reasoning')
                if reasoning:
                    yield f"data: {json.dumps({'answer': reasoning, 'type': 'reasoning'}, ensure_ascii=False)}\n\n"
                content = delta.get('content', '')
                if content:
                    state['received'] = True
                    yield f"data: {json.dumps({'answer': content}, ensure_ascii=False)}\n\n"
        except Exception:
            pass


def process_question_llm_stream(question, cursor, username, history=None, can_view_all=None):
    """流式问答生成器：先查数据，再生成回答，全程有进度反馈。

    作为 generator，每条 yield 直接是一条 SSE 事件字符串。
    进度消息带 type: status/reasoning，实际回答内容不带 type。
    history：多轮对话上下文（[{role, content}]），用于承接追问。
    """
    from qa_engine import _extract_query_function_rule, generate_answer_stream, generate_answer, generate_general_answer

    # 1. 快速函数选择（规则匹配，毫秒级）
    func_name = _extract_query_function_rule(question)

    if not func_name or func_name == 'none':
        # 1.1 实时天气：调用 Open-Meteo，直接返回真实数据
        weather = _detect_weather_question(question)
        if weather:
            yield f"data: {json.dumps({'answer': '正在查询实时天气...', 'type': 'status'}, ensure_ascii=False)}\n\n"
            weather_text = _fetch_weather(weather['city'], weather['day'])
            if weather_text:
                yield f"data: {json.dumps({'answer': weather_text}, ensure_ascii=False)}\n\n"
                yield "data: [DONE]\n\n"
                return

        # 规则匹配没命中，尝试 LLM 选择（可能较慢）
        yield f"data: {json.dumps({'answer': '正在分析问题意图...', 'type': 'status'}, ensure_ascii=False)}\n\n"
        from qa_engine import extract_query_function
        func_name = extract_query_function(question, history)
        if not func_name or func_name == 'none':
            # 2.1 总结/分析类问题：汇总真实业务数据后交给 LLM 生成
            summary_ctx = build_summary_context(question, cursor, username, can_view_all)
            if summary_ctx and summary_ctx.startswith(('匹配到多名员工', '未找到指定账号')):
                yield f"data: {json.dumps({'answer': summary_ctx}, ensure_ascii=False)}\n\n"
                yield "data: [DONE]\n\n"
                return
            if summary_ctx:
                yield f"data: {json.dumps({'answer': '正在汇总相关业务数据...', 'type': 'status'}, ensure_ascii=False)}\n\n"
                from qa_engine import generate_summary_stream, generate_summary
                lines = generate_summary_stream(question, summary_ctx, username, history)
                state = {'received': False}
                if lines:
                    for ev in _relay_llm_stream(lines, state):
                        yield ev
                if state['received']:
                    yield "data: [DONE]\n\n"
                    return
                answer = generate_summary(question, summary_ctx, username, history)
                if answer:
                    yield f"data: {json.dumps({'answer': answer}, ensure_ascii=False)}\n\n"
                else:
                    fallback = f'已为您汇总数据：\n\n{summary_ctx}'
                    yield f"data: {json.dumps({'answer': fallback}, ensure_ascii=False)}\n\n"
                yield "data: [DONE]\n\n"
                return

            # 纯闲聊/通用问题：用通用助手提示词作答（可回答常识、写作等，实时信息不编造）
            answer = generate_general_answer(question, username, history)
            if answer:
                yield f"data: {json.dumps({'answer': answer}, ensure_ascii=False)}\n\n"
            else:
                yield f"data: {json.dumps({'answer': get_default_answer(question)}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
            return

    # 2. 查询数据
    func_map = {
        'get_contracts_near_expiry': lambda: get_contracts_near_expiry_raw(cursor),
        'get_top_pending_customer': lambda: get_top_pending_customer_raw(cursor),
        'get_top_pending_contract': lambda: get_top_pending_contract_raw(cursor),
        'get_business_to_follow': lambda: get_business_to_follow_raw(cursor),
        'get_my_customer_count': lambda: get_my_customer_count_raw(cursor, username),
        'get_top_contract_by_amount': lambda: get_top_contract_by_amount_raw(cursor),
        'get_business_count': lambda: get_business_count_raw(cursor),
        'get_total_payments': lambda: get_total_payments_raw(cursor),
        'get_total_pending': lambda: get_total_pending_raw(cursor),
        'get_weekly_plan': lambda: get_weekly_plan_raw(cursor, username),
        'get_next_week_plan': lambda: get_next_week_plan_raw(cursor, username),
        'get_pending_workhours': lambda: get_pending_workhours_raw(cursor, username),
        'get_month_payments': lambda: get_month_payments_raw(cursor),
    }

    if func_name not in func_map:
        answer = get_default_answer(question)
        yield f"data: {json.dumps({'answer': answer}, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
        return

    yield f"data: {json.dumps({'answer': '正在查询 CRM 数据...', 'type': 'status'}, ensure_ascii=False)}\n\n"
    data_context = func_map[func_name]()

    # 3. 尝试 LLM 流式生成回答
    yield f"data: {json.dumps({'answer': '已获取数据，正在组织答案...', 'type': 'status'}, ensure_ascii=False)}\n\n"
    lines = generate_answer_stream(question, data_context, username, history)

    if lines:
        received_content = False
        for line in lines:
            if line:
                line = line.decode('utf-8')
                if line.startswith('data:'):
                    try:
                        data = json.loads(line[5:])
                        if 'choices' in data and data['choices']:
                            delta = data['choices'][0].get('delta', {})
                            reasoning = delta.get('reasoning_content') or delta.get('reasoning')
                            if reasoning:
                                # 思考过程单元（前端折叠展示，仿 DeepSeek 深度思考）
                                yield f"data: {json.dumps({'answer': reasoning, 'type': 'reasoning'}, ensure_ascii=False)}\n\n"
                            content = delta.get('content', '')
                            if content:
                                received_content = True
                                yield f"data: {json.dumps({'answer': content}, ensure_ascii=False)}\n\n"
                    except Exception:
                        pass
        if received_content:
            yield "data: [DONE]\n\n"
            return

    # LLM 流式生成失败，尝试非流式
    answer = generate_answer(question, data_context, username, history)
    if answer:
        yield f"data: {json.dumps({'answer': answer}, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
        return

    # LLM 完全失败，直接展示数据
    if data_context and not data_context.startswith('暂无'):
        fallback_answer = f'查询到以下数据：\n\n{data_context}'
        yield f"data: {json.dumps({'answer': fallback_answer}, ensure_ascii=False)}\n\n"
    else:
        yield f"data: {json.dumps({'answer': '抱歉，未能查询到相关数据。'}, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"


def _answer_with_data_context(question, data_context, stream=False):
    """当 LLM 生成失败时，直接用查询到的数据生成简单回答。"""
    if not data_context or data_context.strip() in ['', '暂无数据。', '暂无即将到期的合同。', '暂无待回款的客户。', '暂无待回款的合同。']:
        answer = '抱歉，未能查询到相关数据。您可以尝试换一种提问方式。'
    else:
        answer = f"根据查询结果：\n\n{data_context}"
    
    if stream:
        def generate():
            yield f"data: {json.dumps({'answer': answer})}\n\n"
            yield "data: [DONE]\n\n"
        return Response(generate(), content_type='text/event-stream')
    return answer


def process_question_rule(question, cursor, payload):
    question = question.lower().strip()
    username = payload.get('username', '')

    if '合同' in question and ('到期' in question or '即将到期' in question):
        return get_contracts_near_expiry(cursor)

    if '回款' in question and ('最高' in question or '最多' in question or '金额' in question):
        if '客户' in question:
            return get_top_pending_customer(cursor)
        return get_top_pending_contract(cursor)

    if '商机' in question and ('跟进' in question or '需要' in question):
        return get_business_to_follow(cursor)

    if '客户' in question and ('多少' in question or '数量' in question):
        return get_my_customer_count(cursor, username)

    if '合同' in question and ('总额' in question or '最高' in question):
        return get_top_contract_by_amount(cursor)

    if '商机' in question and ('多少' in question or '数量' in question):
        return get_business_count(cursor)

    if '回款' in question and ('总额' in question or '合计' in question):
        return get_total_payments(cursor)

    if '待回款' in question and ('总额' in question or '合计' in question):
        return get_total_pending(cursor)

    if '本周' in question and ('工作' in question or '计划' in question):
        return get_weekly_plan(cursor, username)

    if '下周' in question and ('工作' in question or '计划' in question):
        return get_next_week_plan(cursor, username)

    if '工时' in question and any(k in question for k in ['待审', '待审批', '审批', '积压']):
        return get_pending_workhours(cursor, username)

    if '回款' in question and any(k in question for k in ['本月', '这个月', '当月']):
        return get_month_payments(cursor)

    return get_default_answer(question)


def get_contracts_near_expiry(cursor):
    cursor.execute("""
        SELECT contract_name, expected_income_date, total_amt, (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) as pending_amt
        FROM contracts
        WHERE status='执行中' AND expected_income_date IS NOT NULL AND expected_income_date != ''
        ORDER BY expected_income_date ASC LIMIT 5
    """)
    rows = cursor.fetchall()

    if not rows:
        return '暂无即将到期的合同。'

    result = '<strong>即将到期的合同：</strong><br><br>'
    for row in rows:
        result += f"• <strong>{row['contract_name']}</strong><br>"
        result += f"  预计回款日期：{row['expected_income_date']}<br>"
        result += f"  合同总额：{row['total_amt']:.2f}元，待回款：{row['pending_amt']:.2f}元<br><br>"

    return result


def get_top_pending_customer(cursor):
    cursor.execute("""
        SELECT c.company, SUM(COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=ct.id), 0) + COALESCE(ct.tax_amount, 0) - COALESCE(ct.paid_amt, 0)) as total_pending
        FROM contracts ct
        JOIN customers c ON ct.party_a = c.company
        WHERE ct.status='执行中' AND (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=ct.id), 0) + COALESCE(ct.tax_amount, 0) - COALESCE(ct.paid_amt, 0)) > 0
        GROUP BY c.company
        ORDER BY total_pending DESC LIMIT 5
    """)
    rows = cursor.fetchall()

    if not rows:
        return '暂无待回款的客户。'

    result = '<strong>待回款金额最高的客户：</strong><br><br>'
    for i, row in enumerate(rows, 1):
        result += f"{i}. <strong>{row['company']}</strong>：待回款 {row['total_pending']:.2f} 元<br>"

    return result


def get_top_pending_contract(cursor):
    cursor.execute("""
        SELECT contract_name, party_a, (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) as pending_amt, total_amt
        FROM contracts
        WHERE status='执行中' AND (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) > 0
        ORDER BY pending_amt DESC LIMIT 5
    """)
    rows = cursor.fetchall()

    if not rows:
        return '暂无待回款的合同。'

    result = '<strong>待回款金额最高的合同：</strong><br><br>'
    for i, row in enumerate(rows, 1):
        result += f"{i}. <strong>{row['contract_name']}</strong><br>"
        result += f"  甲方：{row['party_a']}<br>"
        result += f"  待回款：{row['pending_amt']:.2f} 元（总额：{row['total_amt']:.2f} 元）<br><br>"

    return result


def get_business_to_follow(cursor):
    cursor.execute("""
        SELECT b.title, c.company, b.stage, b.next_week_plan, b.owner_id, u.name as owner_name
        FROM business b
        LEFT JOIN customers c ON b.cust_id = c.id
        LEFT JOIN users u ON b.owner_id = u.username
        WHERE b.status='active' AND (b.next_week_plan IS NOT NULL AND b.next_week_plan != '')
        ORDER BY b.id DESC LIMIT 5
    """)
    rows = cursor.fetchall()

    if not rows:
        return '暂无需要跟进的商机。'

    result = '<strong>需要跟进的商机：</strong><br><br>'
    for row in rows:
        result += f"• <strong>{row['title']}</strong><br>"
        result += f"  客户：{row['company'] or '未知'}<br>"
        result += f"  阶段：{row['stage']}<br>"
        result += f"  负责人：{row['owner_name'] or row['owner_id']}<br>"
        result += f"  下周计划：{row['next_week_plan']}<br><br>"

    return result


def get_my_customer_count(cursor, username):
    cursor.execute("""
        SELECT COUNT(*) as cnt FROM customers WHERE owner_id = ?
    """, (username,))
    row = cursor.fetchone()

    return f"您负责的客户数量为：<strong>{row['cnt']}</strong> 个。"


def get_top_contract_by_amount(cursor):
    cursor.execute("""
        SELECT contract_name, party_a, total_amt, sign_date
        FROM contracts
        ORDER BY total_amt DESC LIMIT 1
    """)
    row = cursor.fetchone()

    if not row:
        return '暂无合同数据。'

    return f"合同总额最高的项目是：<strong>{row['contract_name']}</strong><br>" \
           f"甲方：{row['party_a']}<br>" \
           f"合同金额：<strong>{row['total_amt']:.2f} 元</strong><br>" \
           f"签约日期：{row['sign_date']}"


def get_business_count(cursor):
    cursor.execute("SELECT COUNT(*) as cnt FROM business WHERE status='active'")
    active = cursor.fetchone()['cnt']

    cursor.execute("SELECT COUNT(*) as cnt FROM business WHERE status='void'")
    void = cursor.fetchone()['cnt']

    return f"当前商机总数：<strong>{active + void}</strong> 个，其中正常状态 <strong>{active}</strong> 个，已作废 <strong>{void}</strong> 个。"


def get_total_payments(cursor):
    cursor.execute("SELECT SUM(amount) as total FROM payment_records")
    total = cursor.fetchone()['total'] or 0

    return f"累计回款总额：<strong>{total:.2f} 元</strong>。"


def get_total_pending(cursor):
    cursor.execute("SELECT SUM(COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) as total FROM contracts WHERE status='执行中'")
    total = cursor.fetchone()['total'] or 0

    return f"所有执行中合同的待回款总额：<strong>{total:.2f} 元</strong>。"


def get_weekly_plan(cursor, username):
    cursor.execute("""
        SELECT b.title, b.weekly_plan
        FROM business b
        WHERE b.owner_id = ? AND b.status='active' AND b.weekly_plan IS NOT NULL AND b.weekly_plan != ''
    """, (username,))
    rows = cursor.fetchall()

    if not rows:
        return '您负责的商机暂无本周工作安排。'

    result = '<strong>您的本周工作安排：</strong><br><br>'
    for row in rows:
        result += f"• <strong>{row['title']}</strong><br>"
        result += f"  {row['weekly_plan']}<br><br>"

    return result


def get_next_week_plan(cursor, username):
    cursor.execute("""
        SELECT b.title, b.next_week_plan
        FROM business b
        WHERE b.owner_id = ? AND b.status='active' AND b.next_week_plan IS NOT NULL AND b.next_week_plan != ''
    """, (username,))
    rows = cursor.fetchall()

    if not rows:
        return '您负责的商机暂无下周工作计划。'

    result = '<strong>您的下周工作计划：</strong><br><br>'
    for row in rows:
        result += f"• <strong>{row['title']}</strong><br>"
        result += f"  {row['next_week_plan']}<br><br>"

    return result


def _user_can_on_cursor(cursor, username, permission_code):
    """在给定 cursor 上判断用户权限（不依赖 Flask g，可用于 SSE stream 独立连接）。"""
    cursor.execute("SELECT role FROM user_roles WHERE username = ?", (username,))
    roles = {r['role'] for r in cursor.fetchall()}
    cursor.execute("SELECT role, department FROM users WHERE username = ?", (username,))
    u = cursor.fetchone()
    if u:
        if u['role']:
            roles.add(u['role'])
        if u['department']:
            roles.add(f"dept:{u['department']}")
    perms = set()
    for role in roles:
        cursor.execute("SELECT permission_code FROM role_permissions WHERE role_code = ?", (role,))
        for r in cursor.fetchall():
            code = r['permission_code']
            if isinstance(code, str) and code.startswith('-'):
                perms.discard(code[1:])
            else:
                perms.add(code)
    return permission_code in perms


def get_pending_workhours(cursor, username):
    is_manager = _user_can_on_cursor(cursor, username, 'workhour.manage')
    base_sql = """
        SELECT wh.id, COALESCE(b.title, c.contract_name) AS project_name,
               uu.name AS user_name, wh.work_date, wh.hours
        FROM work_hours wh
        LEFT JOIN business b ON wh.project_type='business' AND wh.project_id = b.id
        LEFT JOIN contracts c ON wh.project_type='contract' AND wh.project_id = c.id
        LEFT JOIN users uu ON wh.user_id = uu.username
        WHERE wh.status = 'pending'
    """
    if is_manager:
        cursor.execute(base_sql + " ORDER BY wh.submit_time ASC LIMIT 20")
    else:
        cursor.execute(base_sql + """
            AND ((wh.project_type='business' AND (b.project_manager=? OR b.owner_id=?))
                 OR (wh.project_type='contract' AND c.owner_id=?))
            ORDER BY wh.submit_time ASC LIMIT 20
        """, (username, username, username))
    rows = [dict(r) for r in cursor.fetchall()]
    if not rows:
        return '当前没有待您审批的工时记录。'
    total_hours = round(sum(float(r.get('hours') or 0) for r in rows), 2)
    result = f'<strong>待审批工时：{len(rows)} 条（合计 {total_hours} 小时）</strong><br><br>'
    for r in rows:
        result += f"• <strong>{r.get('project_name') or '未关联项目'}</strong> | {r.get('user_name') or r.get('user_id')} | {r.get('work_date') or ''} | {r.get('hours') or 0} 小时<br>"
    return result


def get_month_payments(cursor):
    cursor.execute("""
        SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS cnt
        FROM payment_records
        WHERE DATE_FORMAT(payment_date, '%Y-%m') = DATE_FORMAT(CURDATE(), '%Y-%m')
    """)
    row = cursor.fetchone()
    cursor.execute("""
        SELECT pr.amount, pr.payment_date, ct.contract_name
        FROM payment_records pr
        LEFT JOIN contracts ct ON pr.contract_id = ct.id
        WHERE DATE_FORMAT(pr.payment_date, '%Y-%m') = DATE_FORMAT(CURDATE(), '%Y-%m')
        ORDER BY pr.payment_date DESC LIMIT 10
    """)
    items = cursor.fetchall()
    total = row['total'] or 0
    count = row['cnt']
    if not items:
        return '本月暂无回款记录。'
    result = f'<strong>本月回款：共 {count} 笔，合计 {total:,.2f} 元</strong><br><br>'
    for it in items:
        result += f"• {it.get('contract_name') or '未关联合同'} | {it.get('payment_date') or ''} | {it.get('amount') or 0:,.2f} 元<br>"
    return result


def get_contracts_near_expiry_raw(cursor):
    cursor.execute("""
        SELECT contract_name, expected_income_date, total_amt, (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) as pending_amt
        FROM contracts
        WHERE status='执行中' AND expected_income_date IS NOT NULL AND expected_income_date != ''
        ORDER BY expected_income_date ASC LIMIT 5
    """)
    rows = cursor.fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def get_top_pending_customer_raw(cursor):
    cursor.execute("""
        SELECT c.company, SUM(COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=ct.id), 0) + COALESCE(ct.tax_amount, 0) - COALESCE(ct.paid_amt, 0)) as total_pending
        FROM contracts ct
        JOIN customers c ON ct.party_a = c.company
        WHERE ct.status='执行中' AND (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=ct.id), 0) + COALESCE(ct.tax_amount, 0) - COALESCE(ct.paid_amt, 0)) > 0
        GROUP BY c.company
        ORDER BY total_pending DESC LIMIT 5
    """)
    rows = cursor.fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def get_top_pending_contract_raw(cursor):
    cursor.execute("""
        SELECT contract_name, party_a, (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) as pending_amt, total_amt
        FROM contracts
        WHERE status='执行中' AND (COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) > 0
        ORDER BY pending_amt DESC LIMIT 5
    """)
    rows = cursor.fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def get_business_to_follow_raw(cursor):
    cursor.execute("""
        SELECT b.title, c.company, b.stage, b.next_week_plan, b.owner_id, u.name as owner_name
        FROM business b
        LEFT JOIN customers c ON b.cust_id = c.id
        LEFT JOIN users u ON b.owner_id = u.username
        WHERE b.status='active' AND (b.next_week_plan IS NOT NULL AND b.next_week_plan != '')
        ORDER BY b.id DESC LIMIT 5
    """)
    rows = cursor.fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def get_my_customer_count_raw(cursor, username):
    cursor.execute("SELECT COUNT(*) as cnt FROM customers WHERE owner_id = ?", (username,))
    row = cursor.fetchone()
    return json.dumps({'count': row['cnt']}, ensure_ascii=False)


def get_top_contract_by_amount_raw(cursor):
    cursor.execute("""
        SELECT contract_name, party_a, total_amt, sign_date
        FROM contracts
        ORDER BY total_amt DESC LIMIT 1
    """)
    row = cursor.fetchone()
    if row:
        return json.dumps(dict(row), ensure_ascii=False)
    return json.dumps({}, ensure_ascii=False)


def get_business_count_raw(cursor):
    cursor.execute("SELECT COUNT(*) as cnt FROM business WHERE status='active'")
    active = cursor.fetchone()['cnt']
    cursor.execute("SELECT COUNT(*) as cnt FROM business WHERE status='void'")
    void = cursor.fetchone()['cnt']
    return json.dumps({'active': active, 'void': void, 'total': active + void}, ensure_ascii=False)


def get_total_payments_raw(cursor):
    cursor.execute("SELECT SUM(amount) as total FROM payment_records")
    total = cursor.fetchone()['total'] or 0
    return json.dumps({'total': total}, ensure_ascii=False)


def get_total_pending_raw(cursor):
    cursor.execute("SELECT SUM(COALESCE((SELECT SUM(acceptance_amount) FROM contract_acceptances WHERE contract_id=contracts.id), 0) + COALESCE(tax_amount, 0) - COALESCE(paid_amt, 0)) as total FROM contracts WHERE status='执行中'")
    total = cursor.fetchone()['total'] or 0
    return json.dumps({'total': total}, ensure_ascii=False)


def get_weekly_plan_raw(cursor, username):
    cursor.execute("""
        SELECT b.title, b.weekly_plan
        FROM business b
        WHERE b.owner_id = ? AND b.status='active' AND b.weekly_plan IS NOT NULL AND b.weekly_plan != ''
    """, (username,))
    rows = cursor.fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def get_next_week_plan_raw(cursor, username):
    cursor.execute("""
        SELECT b.title, b.next_week_plan
        FROM business b
        WHERE b.owner_id = ? AND b.status='active' AND b.next_week_plan IS NOT NULL AND b.next_week_plan != ''
    """, (username,))
    rows = cursor.fetchall()
    return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def get_pending_workhours_raw(cursor, username):
    """待审批工时概览（数据级隔离：管理员看全部，项目经理看自己负责的）。"""
    is_manager = _user_can_on_cursor(cursor, username, 'workhour.manage')
    base_sql = """
        SELECT wh.id, COALESCE(b.title, c.contract_name) AS project_name,
               uu.name AS user_name, wh.work_date, wh.hours
        FROM work_hours wh
        LEFT JOIN business b ON wh.project_type='business' AND wh.project_id = b.id
        LEFT JOIN contracts c ON wh.project_type='contract' AND wh.project_id = c.id
        LEFT JOIN users uu ON wh.user_id = uu.username
        WHERE wh.status = 'pending'
    """
    if is_manager:
        cursor.execute(base_sql + " ORDER BY wh.submit_time ASC LIMIT 20")
    else:
        cursor.execute(base_sql + """
            AND ((wh.project_type='business' AND (b.project_manager=? OR b.owner_id=?))
                 OR (wh.project_type='contract' AND c.owner_id=?))
            ORDER BY wh.submit_time ASC LIMIT 20
        """, (username, username, username))
    rows = [dict(r) for r in cursor.fetchall()]
    total_hours = round(sum(float(r.get('hours') or 0) for r in rows), 2)
    return json.dumps({'count': len(rows), 'total_hours': total_hours,
                       'items': rows}, ensure_ascii=False, default=str)


def get_month_payments_raw(cursor):
    """本月回款概览。"""
    cursor.execute("""
        SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS cnt
        FROM payment_records
        WHERE DATE_FORMAT(payment_date, '%Y-%m') = DATE_FORMAT(CURDATE(), '%Y-%m')
    """)
    row = cursor.fetchone()
    cursor.execute("""
        SELECT pr.amount, pr.payment_date, ct.contract_name
        FROM payment_records pr
        LEFT JOIN contracts ct ON pr.contract_id = ct.id
        WHERE DATE_FORMAT(pr.payment_date, '%Y-%m') = DATE_FORMAT(CURDATE(), '%Y-%m')
        ORDER BY pr.payment_date DESC LIMIT 10
    """)
    rows = [dict(r) for r in cursor.fetchall()]
    return json.dumps({'total': row['total'] or 0, 'count': row['cnt'],
                       'items': rows}, ensure_ascii=False, default=str)


def get_default_answer(question):
    help_text = """
我可以帮您查询以下信息：

<strong>合同相关：</strong>
• 本月有哪些合同即将到期？
• 合同总额最高的项目是哪个？

<strong>客户相关：</strong>
• 我负责的客户有多少个？
• 待回款金额最高的客户是谁？

<strong>商机相关：</strong>
• 最近一周有哪些商机需要跟进？
• 当前有多少个商机？

<strong>回款相关：</strong>
• 待回款金额最高的合同是哪个？
• 累计回款总额是多少？

<strong>工作计划：</strong>
• 我的本周工作安排
• 我的下周工作计划

请用自然语言提问，例如："待回款金额最高的客户是谁？"
"""
    return help_text


def register_routes(app):
    app.register_blueprint(misc_bp)
