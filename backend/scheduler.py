import threading
import time
import logging
from datetime import datetime, timedelta
from extensions import DB_PATH

logger = logging.getLogger(__name__)

_last_receivable_snapshot_date = None
scheduler_thread = None
scheduler_running = False
_last_cleanup = None  # 上次执行过期线索清理时间
_last_report_date = None  # 上次生成AI日报的日期
_last_analysis_date = None  # 上次执行客户/竞争对手分析的日期
_last_agent_analysis_date = None  # 上次执行 7-Agent LLM 商机分析的日期
_last_auto_convert_date = None  # 上次执行高分商机自动入库的日期


def _open_db():
    from db import open_db
    return open_db()


def collect_due_intelligence():
    """Phase2: 采集到期的原始情报（插件化采集器 → raw_intelligence）。

    三步短事务模式：
    1. 短连接读取到期源（parser_type 不为空的源才参与采集）
    2. 逐个网络采集（不持 DB 锁）：collect() + fetch_detail()
    3. 逐个短事务写入 raw_intelligence（URL Hash 去重，毫秒级锁）

    返回本次新增情报总数。
    """
    import hashlib
    from utils.cleaner import clean_title, is_junk_content

    # ---- 第1步：短连接读取到期源 ----
    now = datetime.now()
    due_sources = []
    conn = _open_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM lead_sources WHERE enabled=1 AND parser_type IS NOT NULL AND parser_type != ''")
        sources = [dict(r) for r in cursor.fetchall()]
        for source in sources:
            due = True
            if source.get('last_scraped_at'):
                try:
                    last = datetime.fromisoformat(str(source['last_scraped_at']))
                    interval = timedelta(hours=int(source.get('interval_hours', 24) or 24))
                    due = (now - last) >= interval
                except Exception:
                    due = True
            if due:
                due_sources.append(source)
    except Exception as e:
        logger.error(f"读取情报源失败: {e}")
        return 0
    finally:
        conn.close()

    if not due_sources:
        return 0

    # ---- 第2步：逐个网络采集（不持任何 DB 锁）----
    collected_items = []  # [(source_id, item), ...]
    attempted_topics = set()
    for source in due_sources:
        try:
            from collectors import get_collector
            import json as _json

            parser_type = source.get('parser_type', 'ccgp_gov')
            collector_cls = get_collector(parser_type)
            if not collector_cls:
                logger.warning(f"情报源「{source.get('name')}」采集器不存在: {parser_type}")
                continue

            config = {}
            if source.get('config'):
                try:
                    config = _json.loads(source['config'])
                except (ValueError, TypeError):
                    pass

            source_dict = {
                'id': source['id'], 'name': source['name'],
                'url': source.get('url') or '', 'keywords': source.get('keywords') or '',
                'category': source.get('category') or '',
            }
            collector = collector_cls(source_dict, config)
            if parser_type == 'public_tenders':
                # 即便网站限流或没有命中，也按订阅间隔重试。
                attempted_topics.add(source['id'])
            items = collector.collect()

            # 抓取详情页（限前 max_detail 个，避免耗时过长）
            max_detail = config.get('max_detail', 10)
            for i, item in enumerate(items):
                if i < max_detail and item.url:
                    item = collector.fetch_detail(item)
                collected_items.append((source['id'], item))

            logger.info(f"情报源「{source.get('name')}」采集 {len(items)} 条")
        except Exception as e:
            logger.error(f"情报源「{source.get('name')}」采集失败: {e}")

    if not collected_items and not attempted_topics:
        return 0

    # ---- 第3步：逐个短事务写入（毫秒级锁）----
    total_new = 0
    filtered_count = 0
    wconn = _open_db()
    try:
        wcur = wconn.cursor()

        # 确保表有 relevance_score 列（幂等）
        from dual_engine import ensure_relevance_score_column
        ensure_relevance_score_column(wconn)

        # 结果类公告判定函数（中标/成交/废标/合同等已定标信息不入库）
        try:
            from utils.cleaner import is_result_announcement
        except Exception:
            is_result_announcement = lambda _title: False

        # 双引擎评估函数
        from dual_engine import hybrid_evaluate

        for source_id, item in collected_items:
            try:
                title = clean_title(item.title) if item.title else ''

                # 结果类公告（中标/成交/废标/合同等已定标信息）不入库
                if is_result_announcement(title):
                    filtered_count += 1
                    continue

                # 双引擎初筛：关键词硬过滤（排除词丢弃）+ 语义轻量评分
                # skip_semantic=True：采集阶段只用关键词引擎（毫秒级），避免每条数据都调 LLM 拖慢采集
                # 语义评分留给每日 7-Agent 分析时做（run_agent_analysis_today）
                eval_result = hybrid_evaluate(
                    title, item.content, item.snippet, db=wconn, skip_semantic=True
                )
                if not eval_result['should_collect']:
                    filtered_count += 1
                    continue

                if is_junk_content(item.content, title):
                    continue

                # URL 去重：同一公告（URL 相同）不再重复入库
                # 统一使用 md5(url)，与人工导入等其它入口保持一致，避免每隔一轮采集就重复插入
                if item.url:
                    url_hash = hashlib.md5(item.url.encode()).hexdigest()
                elif item.content:
                    url_hash = hashlib.md5(item.content.encode()).hexdigest()
                else:
                    url_hash = None
                if url_hash:
                    existing = wcur.execute(
                        "SELECT id FROM raw_intelligence WHERE url_hash=?", (url_hash,)
                    ).fetchone()
                    if existing:
                        continue

                content_hash = hashlib.md5((item.content or '').encode()).hexdigest()[:16] if item.content else None
                att_path = ','.join(item.attachment_urls) if hasattr(item, 'attachment_urls') and item.attachment_urls else ''
                keywords_matched = ','.join(eval_result['matched']) if eval_result['matched'] else ''
                relevance_score = eval_result['score']

                wcur.execute("""
                    INSERT INTO raw_intelligence (source_id, url, url_hash, title, content,
                                                  publish_date, content_hash, status, snippet, attachment_path,
                                                  keywords_matched, relevance_score, collected_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """, (source_id, item.url, url_hash, title, item.content or '',
                      item.publish_date or '', content_hash,
                      getattr(item, 'snippet', '') or '', att_path, keywords_matched, relevance_score))
                total_new += 1
            except Exception as e:
                logger.error(f"情报入库失败: {e}")

        # 更新源的最后采集时间
        source_ids = attempted_topics | {sid for sid, _ in collected_items}
        for sid in source_ids:
            wcur.execute("UPDATE lead_sources SET last_scraped_at=CURRENT_TIMESTAMP WHERE id=?", (sid,))

        wconn.commit()
        if total_new > 0 or filtered_count > 0:
            logger.info(f"情报采集完成：新增 {total_new} 条原始情报，双引擎初筛过滤 {filtered_count} 条")
    except Exception as e:
        wconn.rollback()
        logger.error(f"情报批量入库失败: {e}")
    finally:
        wconn.close()

    return total_new


def run_agent_analysis_today(limit=50):
    """每日自动 7-Agent LLM 商机分析：对 pending 状态的原始情报做语义理解+业务匹配评分+商机分类。

    流水线环节：本地LLM语义理解 → 业务匹配评分 → 商机分类
    每条情报需要 7 次 LLM 调用（agent1~agent7），每日限 limit 条（默认 50）。

    Returns:
        dict: {analyzed, success, failed, skipped}
    """
    try:
        from ai_agents import batch_analyze_with_agents
        result = batch_analyze_with_agents(source_id=None, limit=limit)
        logger.info(
            f"每日7-Agent分析完成：分析{result.get('analyzed', 0)}条 "
            f"成功{result.get('success', 0)} 失败{result.get('failed', 0)} "
            f"跳过{result.get('skipped', 0)}"
        )
        return result
    except Exception as e:
        logger.error(f"每日7-Agent分析任务错误: {e}")
        return {'analyzed': 0, 'success': 0, 'failed': 0, 'skipped': 0, 'error': str(e)}


def auto_convert_high_score_leads(min_score=80, max_count=20):
    """自动将高分 AI 商机转入 CRM 线索库（scraped_leads）。

    流水线环节：CRM自动入库（intelligence_leads → scraped_leads）
    筛选条件：
    - score >= min_score（默认 80，即 A 级及以上，7-Agent 语义评分）
    - is_relevant = 1（与业务相关）
    - status NOT IN ('converted', 'rejected', 'merged')（未转入/未作废）
    - relevance_score >= 40（双引擎综合分数达标，防止 7-Agent 误判）
    转入后状态变为 'converted'，等待销售人员认领分配（leads.py 的 /leads/<id>/assign）。

    Returns:
        dict: {total, converted, skipped, failed}
    """
    from routes.intelligence import _convert_lead_core

    conn = _open_db()
    total = converted = skipped = failed = 0
    try:
        cur = conn.cursor()
        # JOIN raw_intelligence 拿双引擎 relevance_score，双引擎分数过低的不入库
        rows = cur.execute(
            """SELECT il.*, COALESCE(ri.relevance_score, 0) as relevance_score
               FROM intelligence_leads il
               LEFT JOIN raw_intelligence ri ON il.raw_intelligence_id = ri.id
               WHERE il.score >= ? AND il.is_relevant = 1
                 AND il.status NOT IN ('converted', 'rejected', 'merged')
                 AND COALESCE(ri.relevance_score, 0) >= 40
               ORDER BY il.score DESC, ri.relevance_score DESC, il.id ASC LIMIT ?""",
            (min_score, max_count)
        ).fetchall()
        total = len(rows)

        for row in rows:
            try:
                lid = row['id']
                # 复用 intelligence.py 的核心入库逻辑（含去重、生命周期日志）
                new_id, msg, dup = _convert_lead_core(
                    lid, conn, lead_row=dict(row), operator='system'
                )
                if new_id is None:
                    failed += 1
                else:
                    converted += 1
                    logger.info(
                        f"自动入库 intelligence_lead#{lid} → scraped_lead#{new_id} "
                        f"({row['title'][:30] if row['title'] else ''} "
                        f"7Agent分{row['score']} 双引擎分{row['relevance_score']})"
                    )
            except Exception as e:
                failed += 1
                logger.error(f"自动入库失败 lid={row['id']}: {e}")
    except Exception as e:
        logger.error(f"自动入库任务错误: {e}")
    finally:
        conn.close()

    logger.info(
        f"高分商机自动入库完成：候选{total}条 转入{converted} 失败{failed}"
    )
    return {'total': total, 'converted': converted, 'skipped': skipped, 'failed': failed}


def run_scheduler():
    global scheduler_running, _last_cleanup, _last_report_date, _last_analysis_date
    global _last_agent_analysis_date, _last_auto_convert_date, _last_receivable_snapshot_date
    logger.info("定时任务调度器已启动")

    # 调度循环：每 1 小时检查一次情报采集；客户清理每 24 小时一次
    check_interval = 3600
    while scheduler_running:
        try:
            now = datetime.now()

            # 1. 原始情报采集（唯一采集链路：插件化采集器 → 关键词过滤 → raw_intelligence，
            #    再由 AI商机识别分析后转入线索队列；不再直接抓取写入 scraped_leads）
            try:
                collected = collect_due_intelligence()
            except Exception as e:
                logger.error(f"情报采集任务错误: {e}")
                collected = 0

            # 2. 过期线索清理（每天一次：>30天的未分配线索 + 已过截止日期的军采线索）
            # 注：公海池客户"超过100天自动删除"功能已取消，不再自动清理客户数据
            if _last_cleanup is None or (now - _last_cleanup) >= timedelta(hours=24):
                logger.info(f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] 检查是否需要执行每日清理任务...")
                try:
                    from routes.leads import _cleanup_expired_leads
                    lead_conn = _open_db()
                    lead_cursor = lead_conn.cursor()
                    lead_deleted = _cleanup_expired_leads(lead_cursor, days=30)
                    lead_conn.commit()
                    lead_conn.close()
                    if lead_deleted > 0:
                        logger.info(f"已清理 {lead_deleted} 条过期线索（>30天或已过截止日期）")
                except Exception as e:
                    logger.error(f"过期线索清理失败: {e}")
                _last_cleanup = now

            # 2.5 AI日报生成（每天 18:00-19:00 自动生成一次）
            try:
                today_str = now.strftime('%Y-%m-%d')
                if now.hour >= 18 and _last_report_date != today_str:
                    from ai_daily_report import generate_daily_report
                    report = generate_daily_report(today_str)
                    if report:
                        logger.info(f"AI日报已生成: {today_str}")
                        _last_report_date = today_str
            except Exception as e:
                logger.error(f"AI日报生成失败: {e}")

            # 2.6 客户画像+竞争对手+销售提醒（每天 19:00-20:00 自动执行一次）
            try:
                today_str = now.strftime('%Y-%m-%d')
                if now.hour >= 19 and _last_analysis_date != today_str:
                    from ai_analysis import run_full_analysis
                    result = run_full_analysis()
                    logger.info(f"分析完成: 客户{result['customer_profiles']} 竞争对手{result['competitor_profiles']} 提醒{result['sales_alerts']}")
                    _last_analysis_date = today_str
            except Exception as e:
                logger.error(f"客户/竞争对手分析失败: {e}")

            # 2.7 每日 7-Agent LLM 商机分析（每天 20:00-21:00 自动执行一次）
            #    流水线：本地LLM语义理解 → 业务匹配评分 → 商机分类
            #    对 pending 状态的原始情报做 7-Agent 协同分析，写入 intelligence_leads
            try:
                today_str = now.strftime('%Y-%m-%d')
                if now.hour >= 20 and _last_agent_analysis_date != today_str:
                    logger.info(f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] 启动每日7-Agent商机分析任务...")
                    run_agent_analysis_today(limit=50)
                    _last_agent_analysis_date = today_str
            except Exception as e:
                logger.error(f"每日7-Agent分析任务失败: {e}")

            # 2.8 高分商机自动入库（每天 21:00-23:00 自动执行一次）
            #    流水线：CRM自动入库（intelligence_leads → scraped_leads）
            #    score>=80 且 is_relevant=1 的商机自动转入CRM线索库，等待销售认领分配
            try:
                today_str = now.strftime('%Y-%m-%d')
                if now.hour >= 21 and _last_auto_convert_date != today_str:
                    logger.info(f"[{now.strftime('%Y-%m-%d %H:%M:%S')}] 启动高分商机自动入库任务...")
                    auto_convert_high_score_leads(min_score=60, max_count=20)
                    _last_auto_convert_date = today_str
            except Exception as e:
                logger.error(f"高分商机自动入库任务失败: {e}")

            # 2.9 两金明细表季度快照（每季度最后一天 3/31、6/30、9/30、12/31 自动生成一次）
            try:
                today_str = now.strftime('%Y-%m-%d')
                if (now.month, now.day) in ((3, 31), (6, 30), (9, 30), (12, 31)) \
                        and _last_receivable_snapshot_date != today_str:
                    from routes.receivables import snapshot_quarter
                    n = snapshot_quarter(today_str)
                    logger.info(f"两金明细表季度快照已生成: {today_str} 共 {n} 条")
                    _last_receivable_snapshot_date = today_str
            except Exception as e:
                logger.error(f"两金明细表季度快照任务失败: {e}")

        except Exception as e:
            logger.error(f"定时任务执行错误: {e}")

        time.sleep(check_interval)


def start_scheduler():
    global scheduler_thread, scheduler_running
    if not scheduler_running:
        scheduler_running = True
        scheduler_thread = threading.Thread(target=run_scheduler, daemon=True)
        scheduler_thread.start()
        logger.info("定时任务调度器已启动")


def stop_scheduler():
    global scheduler_running
    scheduler_running = False
    logger.info("定时任务调度器已停止")


def run_cleanup_now():
    """手动触发清理任务。

    公海池客户"超过100天自动删除"功能已取消，不再清理客户数据。
    保留函数签名以兼容 app.py 的 /api/system/cleanup 接口调用，但实际不执行任何删除操作。
    """
    logger.info("手动清理请求已忽略：公海池客户自动删除功能已停用")
    return 0
