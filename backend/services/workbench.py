"""按职责聚合首页事项。每项只有一个业务键，可同时出现在多个筛选中。"""
from extensions import user_can


def build_workbench(cur, username, alerts, hours):
    cur.execute("SELECT role, department FROM users WHERE username=?", (username,))
    user = cur.fetchone()
    cur.execute("SELECT role FROM user_roles WHERE username=?", (username,))
    roles = {r['role'] for r in cur.fetchall()} | {user['role']}
    cur.execute("SELECT id, owner_id FROM business WHERE project_manager=? AND status='active'", (username,))
    managed = {r['id'] for r in cur.fetchall()}
    can_manage = user_can(username, 'workhour.manage')
    can_all = user_can(username, 'data.view_all')
    duties = set()
    tasks = {}
    if '销售' in roles:
        duties.add('sales')
    if '项目经理' in roles or managed or user_can(username, 'workhour.approve'):
        duties.add('project')
    if '财务' in roles:
        duties.add('finance')
    if roles.intersection({'主任','院长'}) or can_all or can_manage:
        duties.add('management')

    def add(key, tags, title, detail, path, due='', query=None):
        duties.update(tags)
        if key in tasks:
            tags.update(tasks[key]['duties'])
        tasks[key] = dict(id=key, duties=sorted(tags), title=title, detail=detail,
                          path=path, query=query or {}, due=str(due or '')[:10])

    for alert in alerts:
        tags = set()
        kind = alert['type']
        if alert['mine']:
            tags.add('project' if kind == 'acceptance' else 'sales')
        if kind == 'business' and alert['business_id'] in managed:
            tags.add('project')
        if kind == 'payment' and '财务' in roles:
            tags.add('finance')
        if not alert['mine'] and can_all:
            tags.add('management')
        if tags:
            text = alert['detail']
            if alert.get('amount'):
                text += f" · {alert['amount']:,.2f} 元"
            add(alert['id'], tags, alert['title'], text, '/alerts', alert['due_date'],
                {'task': alert['id']})

    for row in hours:
        tags = set()
        if can_manage:
            tags.add('management')
        if not tags or (row['project_type'] == 'business' and row['project_id'] in managed):
            tags.add('project')
        add(f"hours:{row['id']}", tags, '工时待审',
            f"{row['project_name'] or '未命名项目'} · {row['user_name'] or row['user_id']} · {row['hours']} 小时",
            '/workhours', query={'tab':'approve', 'record':row['id']})

    # 成本审批仍遵循合同模块指定的在职主角色审批人。
    for role, state, tag, title in [('主任','pending_dept','management','部门成本审核'),
                                   ('财务','pending_finance','finance','成本终审')]:
        if user['role'] != role:
            continue
        dept = role == '主任'
        if dept and not user['department']:
            continue
        cur.execute("SELECT username FROM users WHERE role=? AND status='在职'"
                    + (" AND department=?" if dept else "") + " LIMIT 1",
                    [role, user['department']] if dept else [role])
        reviewer = cur.fetchone()
        if not reviewer or reviewer['username'] != username:
            continue
        sql = """SELECT c.id,c.contract_name,c.contract_no FROM contracts c
                 LEFT JOIN users u ON u.username=c.owner_id WHERE c.cost_status=?"""
        args = [state]
        if dept:
            sql += " AND u.department=?"
            args.append(user['department'])
        if not (can_all or user_can(username, 'contracts.view_all')):
            sql += " AND c.owner_id=?"
            args.append(username)
        cur.execute(sql, args)
        for row in cur.fetchall():
            add(f"cost:{row['id']}", {tag}, title, row['contract_name'] or row['contract_no'],
                '/project-cost', query={'contract':row['id']})

    return {'is_sales': '销售' in roles, 'duties': sorted(duties), 'tasks': list(tasks.values()), 'project_count':len(managed)}
