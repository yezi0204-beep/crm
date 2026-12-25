"""销售预警只返回公开公告的项目摘要，不暴露原始情报正文。"""
from datetime import datetime, timedelta
import re
from collections import defaultdict

from collectors.public_tenders import EARLY, notice_stage, official_url, TOPICS, matches
from utils.cleaner import is_result_announcement


def customers(db, username, all_customers):
    sql = "SELECT c.id, c.company, c.name FROM customers c"
    args = []
    if not all_customers:
        sql += """ WHERE c.owner_id=? OR EXISTS
                  (SELECT 1 FROM customer_owners co WHERE co.customer_id=c.id AND co.username=?)"""
        args = [username, username]
    return {r['id']: (r['company'] or r['name'] or '').strip()
            for r in db.execute(sql + ' ORDER BY c.company,c.name', args).fetchall()}


def read_watch(db, username):
    try:
        rows = db.execute('SELECT customer_id FROM sales_watch WHERE username=?', (username,)).fetchall()
    except Exception as exc:
        if exc.args and exc.args[0] == 1146:
            return set()
        raise
    return {r['customer_id'] for r in rows}


def save_watch(db, username, ids):
    # 与偏好设置一致，仅首次保存时建表，生产环境也可提前执行迁移。
    from pathlib import Path
    try:
        db.execute('SELECT customer_id FROM sales_watch LIMIT 0')
    except Exception as exc:
        if not exc.args or exc.args[0] != 1146:
            raise
        ddl = Path(__file__).resolve().parents[1] / 'migrations' / 'sales_watch.sql'
        db.execute(ddl.read_text(encoding='utf8'))
    try:
        db.execute('DELETE FROM sales_watch WHERE username=?', (username,))
        for cid in sorted(ids):
            db.execute('INSERT INTO sales_watch (username,customer_id) VALUES (?,?)', (username, cid))
        db.commit()
    except Exception:
        db.rollback()
        raise


def stage_of(title):
    if is_result_announcement(title) or re.search('中标|成交|取消|暂停|终止|废标|流标|中止|结果公示', title):
        return ''
    stage = notice_stage(title)
    if stage in EARLY:
        return stage
    return '正式招标' if re.search('招标公告|采购公告|磋商公告|询价公告|谈判公告|竞价公告', title) else ''


def extract(pattern, text):
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ''


def project_key(title, buyer, body, rid):
    numbers = set(re.findall(r'(?:项目编号|采购编号)\s*[：:]\s*([A-Za-z0-9][A-Za-z0-9_./-]{3,})', body))
    number = next(iter(numbers), '').upper().rstrip('.')
    names = set(re.findall(r'项目名称\s*[：:]\s*([^\n；;，,。]{4,80})', body))
    if len(names) > 1 or len(numbers) > 1 or not buyer:
        return ('single', rid), ''
    name = next(iter(names), title)
    if buyer and name.startswith(buyer):
        name = name[len(buyer):]
    name = re.sub(r'(?:政府采购意向|采购意向|采购需求|需求征集|需求调查|需求公示|预算公开|公开招标|招标公告|采购公告|市场调研|竞争性磋商公告|询价公告|竞争性谈判公告|项目预算公示|部门预算|单位预算|征求意见公告).*$', '', name)
    name = re.sub(r'[\s：:《》【】（）()_-]', '', name)
    if buyer and len(name) >= 5 and name not in ('信息化建设项目', '信息化采购项目'):
        return ('name', buyer, name), number
    return ('single', rid), number


def timing(body, stage, now):
    if stage in ('需求征集', '正式招标'):
        prefix = (r'(?:反馈|提交意见|征集|征求意见|意见提交|回复|递交材料)' if stage == '需求征集'
                  else r'(?:投标|报价|响应文件提交|提交投标文件)')
        hits = set(re.findall(prefix + r'\s*截止(?:时间|日期)?[：:\s为至]*'
                              r'(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})日?'
                              r'(?:[ \t]*(\d{1,2})[:：时](\d{1,2}))?', body))
        if len(hits) == 1:
            y, m, d, h, minute = hits.pop()
            try:
                deadline = datetime(int(y), int(m), int(d), int(h or 23), int(minute or 59))
            except ValueError:
                return {}
            days = (deadline.date() - now.date()).days
            return dict(deadline=deadline.strftime('%Y-%m-%d %H:%M' if h else '%Y-%m-%d'),
                        days=days, expired=deadline < now if h else days < 0)
    if stage in ('预算公开', '采购意向'):
        months = set(re.findall(r'(?:预计采购|预计招标|计划采购|拟采购|采购预计)(?:时间|月份|日期)?'
                                r'[：:\s为在]*(20\d\d)[年./-](\d{1,2})(?!\d)', body))
        if len(months) == 1:
            year, month = map(int, months.pop())
            if 1 <= month <= 12:
                return dict(expected=f'{year:04d}-{month:02d}',
                            months=(year - now.year) * 12 + month - now.month)
    return {}


def recommend(rows, watched, now):
    groups = defaultdict(list)
    numbered = defaultdict(set)
    candidates = []
    for row in rows:
        title = row['title'] or ''
        url = official_url(row['url'] or '')
        stage = stage_of(title)
        if not url or not stage:
            continue
        body = row['body'] or ''
        buyer = (row['buyer'] or '').strip()
        if buyer in ('', '未知', '未披露', '无', '未公开'):
            buyer = extract(r'(?:采购单位|采购人|预算单位)\s*[：:]\s*([^\n；;，,。\s]{3,60})', body)
        customer = next((name for name in watched if name == buyer or
                         (not buyer and len(name) >= 4 and name in title)), '')
        buyer = buyer or customer
        topic = next((t for t in TOPICS if matches(t, title, url, body)), '')
        key, number = project_key(title, buyer, body, row['id'])
        if number:
            numbered[key].add(number)
        event = dict(id=row['id'], title=title, url=url, stage=stage, buyer=buyer,
                     date=str(row['publish_date'] or row['collected_at'])[:10],
                     customer=customer, topic=topic, **timing(body, stage, now))
        candidates.append((key, number, event))

    # 无编号的早期公告只能并入唯一可确定的项目，避免串联同名项目。
    for key, number, event in candidates:
        if not number and len(numbered[key]) == 1:
            number = next(iter(numbered[key]))
        if number:
            key = ('number', event['buyer'], number)
            event['number'] = number
        elif len(numbered[key]) > 1:
            key = ('single', event['id'])
        groups[key].append(event)

    result = []
    for events in groups.values():
        events.sort(key=lambda e: (e['date'], e['id']))
        current = dict(events[-1])
        current['expired'] = bool(current.get('expired'))
        if current['stage'] in ('采购意向', '预算公开') and 'expected' not in current:
            previous = next((e for e in reversed(events) if 'expected' in e), None)
            if previous:
                current.update(expected=previous['expected'], months=previous['months'])
        reasons = []
        score = 0
        if any(e['customer'] for e in events):
            score += 50
            reasons.append('重点客户')
        days = current.get('days')
        if days is not None and 0 <= days <= 7 and not current['expired']:
            score += 100 - days * 5
            reasons.append('即将截止')
        if current.get('months') in (0, 1):
            score += 35
            reasons.append('本月采购' if not current['months'] else '下月采购')
        if current['stage'] == '需求征集':
            score += 15
        if current['topic']:
            reasons.append(current['topic'])
        result.append(dict(current, reasons=reasons or ['公开专题'], score=score, history=events))
    return sorted(result, key=lambda e: (e['score'], e['date'], e['id']), reverse=True)


def load_projects(db, watched):
    now = datetime.now()
    placeholders = ','.join('?' for _ in TOPICS)
    rows = db.execute(f"""
        SELECT r.id,r.title,r.url,r.publish_date,r.collected_at,substr(r.content,1,12000) AS body,
               l.buyer
        FROM raw_intelligence r JOIN lead_sources s ON s.id=r.source_id
        LEFT JOIN intelligence_leads l ON l.raw_intelligence_id=r.id
        WHERE (s.parser_type='public_tenders' OR (s.source_type='manual' AND r.keywords_matched IN ({placeholders})))
          AND r.collected_at >= ?
        ORDER BY r.collected_at DESC,r.id DESC LIMIT 1000
    """, (*TOPICS, (now - timedelta(days=365)).strftime('%Y-%m-%d'),)).fetchall()
    return recommend(rows, watched, now)
