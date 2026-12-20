"""投标业绩智能匹配：根据招标项目需求，从合同库中检索并排序相关历史业绩。

支持两种入口：
  1. 直接输入需求文本；
  2. 上传招标文件 → 自动抽取业绩要求 → 检索近 N 年业绩。

流程：关键词初筛（避免全量送模型）→ LLM 相关度评分与理由 → 合并排序。
LLM 不可用时自动降级为纯关键词匹配，接口不失败。
"""
import json
import os
import re
import tempfile
from datetime import date

from flask import request, jsonify

from extensions import get_db, token_required, record_operation_log
from qa_engine import call_llm
from utils.attachment_parser import parse_attachment

from . import performance_bp

MAX_CANDIDATES = 40      # 送入 LLM 的最大候选数
MIN_LLM_SCORE = 30       # LLM 结果保留阈值（强制逐条打分后，低分为参考性候选）
ALLOWED_EXTENSIONS = {'pdf', 'docx', 'doc', 'xls', 'xlsx', 'txt'}
MAX_UPLOAD_SIZE = 20 * 1024 * 1024


def register_routes(app):
    app.register_blueprint(performance_bp)


def _load_candidates(db, cutoff):
    condition = " WHERE c.status IN ('执行中', '已完成') AND COALESCE(c.is_legacy, 0) = 0"
    total = None
    if cutoff:
        total = db.execute("SELECT COUNT(*) AS n FROM contracts c" + condition).fetchone()['n']
        condition += " AND c.sign_date >= ?"
    rows = db.execute("""
        SELECT c.id, c.contract_no, c.contract_name, c.party_a, c.total_amt,
               c.sign_date, c.status, c.business_type, c.business_direction,
               c.classification, c.note, COALESCE(cu.company, '') AS customer,
               u.name AS owner_name
        FROM contracts c
        LEFT JOIN customers cu ON c.cust_id = cu.id
        LEFT JOIN users u ON c.owner_id = u.username
    """ + condition, (cutoff,) if cutoff else ()).fetchall()
    return [dict(r) for r in rows], len(rows) if total is None else total


_STOPWORDS = {
    '项目', '服务', '系统', '内容', '主要', '单位', '公司', '有限', '进行', '提供',
    '相关', '要求', '以及', '技术', '工程', '建设', '管理', '工作', '方面', '其中',
    '业绩', '合同', '类似', '同类', '案例', '证明', '采购人', '投标人',
}
_STOP_CHARS = set('的和与及是含了在对等或为以所其这那并有就都而把要需将')


def _extract_keywords(text):
    """从需求描述中抽取匹配用关键词：中文 2~4 元组 + 英文/数字词块（过滤泛词）。"""
    tokens = set()
    for seg in re.split(r'[^\u4e00-\u9fa5A-Za-z0-9]+', text or ''):
        seg = seg.strip()
        if len(seg) < 2:
            continue
        if re.fullmatch(r'[\u4e00-\u9fa5]+', seg):
            for n in (2, 3, 4):
                for i in range(len(seg) - n + 1):
                    tokens.add(seg[i:i + n])
        else:
            tokens.add(seg[:12])
    out = [t for t in tokens
           if t not in _STOPWORDS and not (set(t) & _STOP_CHARS)]
    # 长词更具区分度，优先保留；上限控制检索开销
    out.sort(key=lambda x: (-len(x), x))
    return out[:80]


def _keyword_score(contract, keywords):
    name = (contract.get('contract_name') or '').lower()
    other = ' '.join(str(contract.get(k) or '') for k in (
        'business_type', 'business_direction', 'classification', 'note',
        'party_a', 'customer', 'contract_no')).lower()
    score = 0
    hits = []
    for kw in keywords:
        k = kw.lower()
        c_name = name.count(k)
        c_other = other.count(k)
        if c_name or c_other:
            weight = len(k) - 1  # 长词权重更高（2 字=1，3 字=2，4 字=3）
            score += (min(c_name, 3) * 3 + min(c_other, 3)) * weight
            hits.append(kw)
    return score, hits


def _parse_llm_json(content):
    if not content:
        return None
    text = content.strip()
    text = re.sub(r'^```(?:json)?|```$', '', text, flags=re.MULTILINE).strip()
    start, end = text.find('['), text.rfind(']')
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return None
    return data if isinstance(data, list) else None


def _parse_top_n(value, default=10):
    try:
        return max(1, min(int(value or default), 30))
    except (TypeError, ValueError):
        return default


def _parse_years(value, default=3):
    """业绩年限窗口：0 表示不限，默认近 3 年。"""
    try:
        return max(0, min(int(value if value is not None else default), 20))
    except (TypeError, ValueError):
        return default


def _cutoff_date(years):
    if not years:
        return ''
    today = date.today()
    try:
        cutoff = today.replace(year=today.year - years)
    except ValueError:  # 2 月 29 日
        cutoff = today.replace(year=today.year - years, day=28)
    return cutoff.isoformat()


def _run_match(db, requirement, top_n, use_llm, years=0, extra_keywords=None):
    """执行「候选加载 → 关键词初筛 → LLM 评分 → 兜底」流程。"""
    cutoff_str = _cutoff_date(years)
    candidates, total = _load_candidates(db, cutoff_str)
    result = {
        'requirement': requirement,
        'llm_used': False,
        'total_all': total,
        'total_candidates': len(candidates),
        'shortlist_count': 0,
        'years': years,
        'cutoff_date': cutoff_str,
        'keywords': [],
        'items': [],
    }
    if not candidates:
        return result

    keywords = []
    for kw in (extra_keywords or []):  # 招标文件抽取的关键词优先
        kw = str(kw or '').strip()
        if kw and kw not in keywords:
            keywords.append(kw)
    for kw in _extract_keywords(requirement):
        if kw not in keywords:
            keywords.append(kw)
    result['keywords'] = keywords[:20]

    scored = []
    for c in candidates:
        s, hits = _keyword_score(c, keywords)
        c['keyword_score'] = s
        c['keyword_hits'] = hits
        scored.append(c)
    scored.sort(key=lambda x: (-x['keyword_score'], -(float(x['total_amt'] or 0))))
    shortlist = [c for c in scored if c['keyword_score'] > 0][:MAX_CANDIDATES]
    # 关键词召回不足时补充大额业绩，交由 LLM 语义判断，避免漏掉设备采购类业绩
    if len(shortlist) < 15:
        picked = {c['id'] for c in shortlist}
        for c in scored:
            if len(shortlist) >= 15:
                break
            if c['id'] not in picked:
                shortlist.append(c)
                picked.add(c['id'])
    if not shortlist:  # 需求与所有业绩无字面重合时，退化为按金额取候选，交 LLM 判断
        shortlist = scored[:MAX_CANDIDATES]
    result['shortlist_count'] = len(shortlist)

    llm_used = False
    items = []
    if use_llm:
        compact = [{
            'id': c['id'], 'name': c['contract_name'], 'customer': c['party_a'] or c['customer'],
            'amount': float(c['total_amt'] or 0), 'sign_date': c['sign_date'],
            'status': c['status'], 'type': c['business_type'],
            'direction': c['business_direction'], 'classification': c['classification'],
            'note': (c['note'] or '')[:120], 'matched_keywords': c['keyword_hits'][:6],
        } for c in shortlist]
        messages = [
            {'role': 'system', 'content': (
                '你是业绩检索排序器。任务：把候选历史业绩按与招标需求的「相似程度」从高到低排序，'
                '逐条给出 0-100 的相似度分数。这是检索排序任务，不是资格审查。'
                '评分参考：交付内容/设备品类一致性（0-50分）——业绩包含招标需求中的设备或产品'
                '（如服务器、电脑、终端、网络设备等采购供货）应显著加分；行业与客户类型相近（0-20分）；'
                '规模是否可支撑（0-15分）；时间新旧与状态（0-15分）。'
                '候选业绩未达到招标门槛（金额/数量/年限）时，只需在 reason 中说明差距并给出较低分数，'
                '不得因此返回空数组。'
                '只输出 JSON 数组，不要任何解释文字。元素格式：'
                '{"id": 合同id整数, "score": 0-100整数, "reason": "60字以内的匹配理由", '
                '"highlights": ["可直接引用的业绩要点，最多3条"]}。'
                '必须为给出的每一条候选业绩都输出评分对象，不得省略或跳过；'
                f'最终按 score 降序排列，最多保留 {top_n} 条。'
            )},
            {'role': 'user', 'content': (
                f'招标项目需求：{requirement}\n\n候选历史业绩：\n'
                + json.dumps(compact, ensure_ascii=False)
            )},
        ]
        parsed = None
        for attempt in range(3):  # 模型偶发返回空数组：加强指令重试
            msgs = messages
            if attempt:
                msgs = [dict(m) for m in messages]
                msgs[0]['content'] += (
                    '即使候选业绩全部不满足招标要求的金额、数量或年限，也必须按接近程度给出分数并说明差距，'
                    '最少返回 5 条最接近的业绩，严禁输出空数组。'
                )
            raw = call_llm(msgs, max_tokens=4000, timeout=120, enable_thinking=False)
            parsed = _parse_llm_json(raw) if raw else None
            if parsed:
                break
        if parsed is not None:
            llm_used = True
            by_id = {c['id']: c for c in shortlist}
            for it in parsed:
                try:
                    cid = int(it.get('id'))
                    score = int(round(float(it.get('score') or 0)))
                except (TypeError, ValueError):
                    continue
                c = by_id.get(cid)
                if not c:
                    continue
                items.append({**c, 'score': max(0, min(score, 100)),
                              'reason': str(it.get('reason') or '')[:200],
                              'highlights': [str(h)[:80] for h in (it.get('highlights') or [])][:3]})
            items.sort(key=lambda x: -x['score'])
            relevant = [x for x in items if x['score'] >= MIN_LLM_SCORE]
            if relevant:
                items = relevant[:top_n]
            elif items:
                # 无达标项：保留模型评分最高的 3 条，分数照实展示，避免关键词兜底虚高
                items = items[:3]
                for x in items:
                    x['reason'] = '（低相关参考）' + x['reason']
            else:
                items = []

    if not llm_used:
        max_kw = max([c['keyword_score'] for c in shortlist] + [1])
        for c in shortlist[:top_n]:
            c = dict(c)
            c['score'] = int(round(c['keyword_score'] / max_kw * 100))
            c['reason'] = (f"关键词命中：{'、'.join(c['keyword_hits'][:5])}"
                           if c['keyword_hits'] else '无关键词命中，仅按金额排序，建议人工确认')
            c['highlights'] = []
            items.append(c)
    elif not items:
        # LLM 未给出达标结果时，用关键词初筛结果兜底，避免空结果
        max_kw = max([c['keyword_score'] for c in shortlist] + [1])
        for c in shortlist[:min(3, top_n)]:
            if c['keyword_score'] <= 0:
                break
            c = dict(c)
            c['score'] = int(round(c['keyword_score'] / max_kw * 100))
            c['reason'] = f"关键词命中：{'、'.join(c['keyword_hits'][:5])}（LLM 未给出达标评分，仅供参考）"
            c['highlights'] = []
            items.append(c)

    for c in items:
        c['total_amt'] = float(c['total_amt'] or 0)
        c.pop('note', None)

    result['llm_used'] = llm_used
    result['items'] = items
    return result


@performance_bp.route('/api/performance/match', methods=['POST'])
@token_required
def match_performance():
    payload = request.get_json(silent=True) or {}
    requirement = (payload.get('requirement') or '').strip()
    if len(requirement) < 4:
        return jsonify({'code': 400, 'message': '请填写招标项目需求（至少 4 个字）', 'data': None})

    top_n = _parse_top_n(payload.get('top_n'))
    years = _parse_years(payload.get('years'))
    use_llm = payload.get('use_llm', True) is not False

    data = _run_match(get_db(), requirement, top_n, use_llm, years)
    record_operation_log(
        request.current_user['username'], '分析', '业绩匹配',
        f"业绩智能匹配：{requirement[:60]}，候选 {data['shortlist_count']} 条，"
        f"返回 {len(data['items'])} 条（{'LLM' if data['llm_used'] else '关键词'}）"
    )
    return jsonify({'code': 200, 'message': 'success', 'data': data})


# ==================== 招标文件业绩匹配 ====================

_PERF_HINT_KWS = ('业绩', '类似项目', '同类项目', '同类业绩', '类似业绩', '供货业绩', '案例')


def _pick_performance_excerpt(text, limit=8000):
    """截取招标文件中与「业绩」相关的片段，避免全文送模型。"""
    text = text or ''
    if len(text) <= limit:
        return text
    spans = []
    for kw in _PERF_HINT_KWS:
        start = 0
        while len(spans) < 40:
            idx = text.find(kw, start)
            if idx < 0:
                break
            spans.append((max(0, idx - 600), min(len(text), idx + 900)))
            start = idx + len(kw)
    if not spans:
        return text[:limit]
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    chunks, used = [], 0
    for s, e in merged:
        chunk = text[s:e]
        if used + len(chunk) > limit:
            chunk = chunk[:limit - used]
        if chunk:
            chunks.append(chunk)
            used += len(chunk)
        if used >= limit:
            break
    return '\n...\n'.join(chunks)


def _parse_llm_obj(content):
    """从 LLM 输出中提取 JSON 对象。"""
    if not content:
        return None
    text = re.sub(r'^```(?:json)?|```$', '', content.strip(), flags=re.MULTILINE).strip()
    start, end = text.find('{'), text.rfind('}')
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _extract_performance_requirements(excerpt):
    """用 LLM 从招标文件节选中抽取业绩要求；失败返回 None。"""
    prompt = (
        '以下是招标文件节选。请提取其中关于「类似项目业绩」的资格条件与评分要求。\n\n'
        f'{excerpt}\n\n'
        '只输出如下 JSON，不要输出其他内容：\n'
        '{"performance_requirements": ["逐条列出业绩要求（数量/金额/时间/行业/内容），'
        '若文件未明确写业绩要求，则依据采购内容推断应提供哪类业绩"],\n'
        ' "similar_scope": "招标方认可的类似业绩具体指什么品类、行业、用途",\n'
        ' "min_count": 0,\n'
        ' "min_amount": 0,\n'
        ' "keywords": ["用于在合同库检索的关键词，最多8个，如服务器、计算机、数据中心、系统集成"],\n'
        ' "summary": "一句话说明本次应提供哪类业绩"}'
    )
    messages = [
        {'role': 'system', 'content': '你是投标文件解析专家，只输出 JSON，不要任何解释文字。'},
        {'role': 'user', 'content': prompt},
    ]
    for _ in range(2):
        raw = call_llm(messages, max_tokens=1200, timeout=120, enable_thinking=False)
        data = _parse_llm_obj(raw)
        if data:
            reqs = data.get('performance_requirements')
            data['performance_requirements'] = [str(r)[:200] for r in reqs][:10] if isinstance(reqs, list) else []
            kws = data.get('keywords')
            data['keywords'] = [str(k).strip() for k in kws][:8] if isinstance(kws, list) else []
            return data
    return None


def _build_requirement_text(extracted, excerpt):
    """把抽取结果拼成用于匹配的需求描述（剔除证明材料类要求，避免污染关键词）。"""
    if not extracted:
        return (excerpt or '')[:600]
    parts = []
    if extracted.get('summary'):
        parts.append(str(extracted['summary'])[:300])
    if extracted.get('similar_scope'):
        parts.append('类似业绩范围：' + str(extracted['similar_scope'])[:150])
    reqs = [str(r) for r in (extracted.get('performance_requirements') or [])
            if not any(x in str(r) for x in ('证明', '复印件', '盖章', '装订', '密封'))][:4]
    if reqs:
        parts.append('业绩要求：' + '；'.join(reqs))
    if not parts:
        return (excerpt or '')[:600]
    return '\n'.join(parts)[:500]


@performance_bp.route('/api/performance/match-file', methods=['POST'])
@token_required
def match_performance_file():
    """上传招标文件 → 抽取业绩要求 → 匹配近 N 年业绩。"""
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'code': 400, 'message': '请选择招标文件', 'data': None})

    filename = file.filename
    ext = os.path.splitext(filename)[1].lower().lstrip('.')
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({'code': 400, 'message': '仅支持 PDF / Word / Excel / TXT 格式', 'data': None})

    top_n = _parse_top_n(request.form.get('top_n'))
    years = _parse_years(request.form.get('years'))
    username = request.current_user['username']

    fd, tmp_path = tempfile.mkstemp(suffix='.' + ext)
    os.close(fd)
    try:
        file.save(tmp_path)
        if os.path.getsize(tmp_path) > MAX_UPLOAD_SIZE:
            return jsonify({'code': 400, 'message': '文件超过 20MB，请压缩后再上传', 'data': None})
        text = parse_attachment(tmp_path)
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    if not text or len(text) < 100:
        return jsonify({'code': 400, 'message': '未能提取到文本（可能是扫描件 PDF），请提供文字版文件', 'data': None})

    excerpt = _pick_performance_excerpt(text)
    extracted = _extract_performance_requirements(excerpt)
    requirement = _build_requirement_text(extracted, excerpt)

    data = _run_match(get_db(), requirement, top_n, extracted is not None, years,
                      (extracted or {}).get('keywords'))
    data['mode'] = 'file'
    data['filename'] = filename
    data['text_len'] = len(text)
    data['extract'] = extracted or {}

    record_operation_log(
        username, '分析', '业绩匹配',
        f"招标文件业绩匹配：{filename}，候选 {data['shortlist_count']} 条，"
        f"返回 {len(data['items'])} 条（近 {years or '不限'} 年）"
    )
    return jsonify({'code': 200, 'message': 'success', 'data': data})
