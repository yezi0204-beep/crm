"""菜单目录授权：应用中心主任可为指定用户开放个别功能菜单。

授权结果落入 user_menu_grants，最终在 get_user_permissions 中折算为权限点，
因此前端菜单显隐、路由守卫与后端接口校验会同时生效。
"""
from flask import Blueprint, request, jsonify

from extensions import get_db, token_required, user_can, record_operation_log, get_role_permissions
from menu_catalog import MENU_CATALOG, MENU_PERM_MAP, MENU_LABEL_MAP

menu_grants_bp = Blueprint('menu_grants', __name__)


SCOPE_KEYS = {m['key'] for m in MENU_CATALOG if m.get('scope_options')}


def _is_app_center_director(username):
    """应用中心主任：角色为主任且部门为应用中心。"""
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT role, department FROM users WHERE username = ?", (username,))
    u = cursor.fetchone()
    if not u:
        return False
    return u['role'] == '主任' and (u['department'] or '').startswith('应用')


def _can_manage(username):
    return user_can(username, 'system.admin') or _is_app_center_director(username)


def _forbidden():
    return jsonify({'code': 403, 'message': '仅应用中心主任或系统管理员可操作', 'data': None})


@menu_grants_bp.route('/api/menu-grants/catalog', methods=['GET'])
@token_required
def get_catalog():
    username = request.current_user['username']
    if not _can_manage(username):
        return _forbidden()
    return jsonify({'code': 200, 'message': 'success', 'data': MENU_CATALOG})


@menu_grants_bp.route('/api/menu-grants/<target>', methods=['GET'])
@token_required
def get_grants(target):
    username = request.current_user['username']
    if not _can_manage(username):
        return _forbidden()

    db = get_db()
    cursor = db.cursor()
    cursor.execute(
        "SELECT menu_key, COALESCE(data_scope, 'self') AS scope, granted_by, created_at "
        "FROM user_menu_grants WHERE username = ? ORDER BY menu_key", (target,))
    rows = cursor.fetchall()
    granted = [r['menu_key'] for r in rows]
    scopes = {r['menu_key']: r['scope'] for r in rows if r['menu_key'] in SCOPE_KEYS}
    # 目标用户角色本身已覆盖的菜单（授权对这些菜单无实际增益）
    role_perms = get_role_permissions(target)
    role_menus = [
        m['key'] for m in MENU_CATALOG
        if any(p in role_perms for p in m['permissions'])
    ]
    return jsonify({
        'code': 200,
        'message': 'success',
        'data': {
            'username': target,
            'granted': granted,
            'scopes': scopes,
            'role_menus': role_menus,
            'granted_labels': [MENU_LABEL_MAP.get(k, k) for k in granted],
            'details': [{
                'menu_key': r['menu_key'],
                'label': MENU_LABEL_MAP.get(r['menu_key'], r['menu_key']),
                'scope': r['scope'],
                'granted_by': r['granted_by'],
                'created_at': str(r['created_at']) if r['created_at'] else '',
            } for r in rows],
        }
    })


@menu_grants_bp.route('/api/menu-grants/<target>', methods=['PUT'])
@token_required
def set_grants(target):
    username = request.current_user['username']
    if not _can_manage(username):
        return _forbidden()

    body = request.get_json(silent=True) or {}
    menus = body.get('menus') if isinstance(body, dict) else None
    if not isinstance(menus, list):
        return jsonify({'code': 400, 'message': 'menus 必须为数组', 'data': None})

    menus = sorted(set(map(str, menus)))
    invalid = [m for m in menus if m not in MENU_PERM_MAP]
    if invalid:
        return jsonify({'code': 400, 'message': f'无效的菜单：{", ".join(invalid)}', 'data': None})

    scopes = body.get('scopes', {})
    if not isinstance(scopes, dict):
        return jsonify({'code': 400, 'message': 'scopes 必须为对象', 'data': None})
    for key, scope in scopes.items():
        allowed = {o['value'] for o in next((m for m in MENU_CATALOG if m['key'] == key), {}).get('scope_options', [])}
        if not allowed and key in MENU_PERM_MAP and scope == "self":
            continue
        if key not in MENU_PERM_MAP or not isinstance(scope, str) or scope not in allowed:
            return jsonify({'code': 400, 'message': f'无效的数据范围：{key}={scope}', 'data': None})

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT username FROM users WHERE username = ?", (target,))
    if not cursor.fetchone():
        return jsonify({'code': 404, 'message': '用户不存在', 'data': None})

    # 越权保护：非系统管理员不得通过菜单授权获得系统管理权限
    if not user_can(username, 'system.admin'):
        for key in menus:
            if 'system.admin' in MENU_PERM_MAP.get(key, []):
                return jsonify({'code': 403, 'message': '无权授予系统管理类菜单', 'data': None})

    cursor.execute("DELETE FROM user_menu_grants WHERE username = ?", (target,))
    for key in menus:
        cursor.execute(
            "INSERT INTO user_menu_grants (username, menu_key, data_scope, granted_by) VALUES (?, ?, ?, ?)",
            (target, key, scopes.get(key, 'self'), username)
        )
    db.commit()

    labels = [MENU_LABEL_MAP.get(k, k) for k in menus]
    record_operation_log(
        username, '菜单授权', '系统',
        f'为用户 {target} 开放菜单：{"、".join(labels) if labels else "（全部撤销）"}'
    )
    return jsonify({
        'code': 200,
        'message': 'success',
        'data': {
            'username': target,
            'granted': menus,
            'scopes': {k: scopes.get(k, 'self') for k in menus if k in SCOPE_KEYS},
        }
    })


@menu_grants_bp.route('/api/menu-grants', methods=['GET'])
@token_required
def list_grants():
    username = request.current_user['username']
    if not _can_manage(username):
        return _forbidden()

    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        SELECT g.username, u.name, u.department, g.menu_key, COALESCE(g.data_scope,'self') AS scope,
               g.granted_by, g.created_at
        FROM user_menu_grants g
        LEFT JOIN users u ON u.username = g.username
        ORDER BY g.username, g.menu_key
    """)
    result = {}
    for r in cursor.fetchall():
        item = result.setdefault(r['username'], {
            'username': r['username'],
            'name': r['name'] or r['username'],
            'department': r['department'] or '',
            'menus': [],
        })
        item['menus'].append({
            'menu_key': r['menu_key'],
            'label': MENU_LABEL_MAP.get(r['menu_key'], r['menu_key']),
            'scope': r['scope'],
            'granted_by': r['granted_by'],
            'created_at': str(r['created_at']) if r['created_at'] else '',
        })
    return jsonify({'code': 200, 'message': 'success', 'data': list(result.values())})


def register_routes(app):
    app.register_blueprint(menu_grants_bp)
