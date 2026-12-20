"""可单独授权访问的功能菜单目录。

用途：应用中心主任可为指定用户开放个别菜单（目录）的访问权限，
授权通过为用户名追加对应权限点实现，无需改动其角色。
"""

MENU_CATALOG = [
    {
        'key': 'visits',
        'label': '拜访排班',
        'path': '/visits',
        'permissions': ['visit.view'],
        # 数据范围：self=仅本人（默认），all=可查看所有人数据
        'scope_options': [
            {'value': 'self', 'label': '仅本人数据'},
            {'value': 'all', 'label': '所有人数据', 'permissions': ['visit.view_all']},
        ],
    },
    {
        'key': 'rd_projects',
        'label': '自研项目',
        'path': '/rd-projects',
        'permissions': ['rd.view'],
    },
    {
        'key': 'cockpit',
        'label': '董事长驾驶舱',
        'path': '/cockpit',
        'permissions': ['cockpit.view'],
    },
    {
        'key': 'intel_hub',
        'label': 'AI情报中心（含招标研判、业绩匹配）',
        'path': '/intelligence',
        'permissions': ['intel.view', 'intel.leads'],
    },
    {
        'key': 'customer_profiles',
        'label': '客户画像',
        'path': '/customer-profiles',
        'permissions': ['intel.profile'],
    },
    {
        'key': 'competitor',
        'label': '竞争对手分析',
        'path': '/competitor-analysis',
        'permissions': ['intel.competitor'],
    },
    {
        'key': 'daily_report',
        'label': 'AI 日报',
        'path': '/daily-report',
        'permissions': ['intel.report'],
    },
    {
        'key': 'business_tags',
        'label': '业务标签 / 能力库',
        'path': '/business-tags',
        'permissions': ['intel.keywords'],
    },
    {
        'key': 'project_cost',
        'label': '项目成本核算',
        'path': '/project-cost',
        'permissions': ['cost.view', 'cost.actual.manage', 'workhour.view'],
    },
    {
        'key': 'work_cost',
        'label': '工时分摊',
        'path': '/work-cost',
        'permissions': ['workhour.view', 'workhour.manage'],
    },
    {
        'key': 'data_sources',
        'label': '数据源管理',
        'path': '/data-sources',
        'permissions': ['data.view_all'],
    },
    {
        'key': 'operation_logs',
        'label': '操作日志',
        'path': '/operation-logs',
        'permissions': ['system.logs'],
    },
]

MENU_PERM_MAP = {m['key']: m['permissions'] for m in MENU_CATALOG}
MENU_LABEL_MAP = {m['key']: m['label'] for m in MENU_CATALOG}
# (菜单, 数据范围) -> 追加权限点
SCOPE_PERM_MAP = {
    (m['key'], opt['value']): opt['permissions']
    for m in MENU_CATALOG
    for opt in m.get('scope_options', [])
    if opt.get('permissions')
}
