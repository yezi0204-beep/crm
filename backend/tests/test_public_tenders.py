import sqlite3
import unittest
from datetime import date
from unittest.mock import patch, MagicMock

from flask import Flask
from collectors import get_collector
from collectors import public_tenders as tenders
from routes import intelligence
import scheduler


URL = 'https://www.ccgp.gov.cn/cggg/test.htm'


class PublicTendersTest(unittest.TestCase):
    def test_stages_and_archive_filter(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        rows = [('林业局采购意向公开', '采购意向'), ('遥感需求征集公告', '需求征集'),
                ('农业部门预算公开', '预算公开'), ('遥感需求征集终止公告', '其他'),
                ('某单位预算公开招标公告', '其他')]
        db.execute('CREATE TABLE raw_intelligence(title)')
        db.executemany('INSERT INTO raw_intelligence VALUES (?)', [(t,) for t, _ in rows])
        for title, stage in rows:
            self.assertEqual(tenders.notice_stage(title), stage)
        for stage in tenders.EARLY:
            condition, args = tenders.stage_filter(stage)
            found = db.execute('SELECT title FROM raw_intelligence ri WHERE 1=1' + condition, args)
            self.assertEqual([r[0] for r in found], [t for t, label in rows if label == stage])

    @patch.dict('os.environ', CRM_TENDER_TAVILY_KEY='')
    @patch('routes.leads._search_web')
    @patch.object(tenders, 'read_page', return_value='')
    def test_early_search(self, page, search):
        search.return_value = [
            {'url': URL, 'title': '某局采购意向', 'snippet': '卫星影像服务'},
            {'url': 'https://www.moa.gov.cn/a.htm', 'title': '部门预算公开', 'snippet': '遥感项目'},
            {'url': URL + 'l', 'title': '遥感公开招标公告'},
            {'url': 'https://www.moa.gov.cn/b.htm', 'title': '部门预算公开', 'snippet': '办公家具'}]
        c = tenders.PublicTenders({'keywords': '遥感'})
        self.assertEqual([i.title for i in c.collect('预算公开')], ['部门预算公开'])
        self.assertIn('预算公开', search.call_args[0][0])
        self.assertEqual([i.title for i in c.collect('采购意向')], ['某局采购意向'])
        self.assertEqual(len(c.collect()), 3)

    def test_early_analysis(self):
        from ai_opportunity import _rule_based_analysis
        row = dict(title='部门预算公开', content='2026年1月2日 部门预算500万元，遥感服务')
        result = _rule_based_analysis(row, ['遥感'])
        self.assertEqual((result['deadline'], result['budget']), ('', ''))
        row['content'] += ' 项目预算：20万元 反馈截止时间：2026年2月3日'
        result = _rule_based_analysis(row, ['遥感'])
        self.assertEqual(result['deadline'], '2026-02-03')
        self.assertIn('20万元', result['budget'])

    def test_topics(self):
        self.assertIs(get_collector('public_tenders'), tenders.PublicTenders)
        for topic, word in zip(tenders.TOPICS, ['卫星影像', '某部信息化', '智能体', '训练模拟',
                                               'afsim', '数字孪生', '智慧林业', '农情监测']):
            self.assertTrue(tenders.matches(topic, word + '采购公告', URL))
        self.assertFalse(tenders.matches('军队信息化', '学校信息化建设招标公告', URL))
        self.assertFalse(tenders.matches('遥感', '遥感中标公告', URL))
        self.assertFalse(tenders.matches('遥感', '遥感项目终止公告', URL))

    def test_deadline(self):
        self.assertTrue(tenders.past_deadline('提交投标文件截止时间：2020年3月2日'))
        self.assertFalse(tenders.past_deadline('报名时间：2020年3月2日'))
        self.assertFalse(tenders.past_deadline('报价截止时间：' + date.today().isoformat()))
        self.assertFalse(tenders.past_deadline('报价截止时间：2020-02-01 报价截止时间：2099-03-02'))

    @patch.dict('os.environ', CRM_TENDER_TAVILY_KEY='')
    @patch('routes.leads._search_web', return_value=[])
    @patch.object(tenders, 'read_page')
    def test_merge(self, page, search):
        page.return_value = f"""
            <a href='{URL}'><em>遥感</em>服务招标公告</a>
            <a href="{URL}#a">遥感服务招标公告</a>
            <a href="https://www.ccgp.gov.cn.evil.org/x.html">遥感采购公告</a>
            <a href="https://www.ccgp.gov.cn/t20200101_11.htm">旧遥感采购公告</a>
        """
        collector = tenders.PublicTenders({'keywords': '遥感'})
        self.assertEqual([i.url for i in collector.collect()], [URL])
        page.side_effect = ValueError('访问受限')
        self.assertEqual(collector.collect(), [])
        self.assertIn('访问受限', collector.warnings[0])

    @patch.object(tenders, 'read_page')
    def test_detail_rejects_shell_and_expired(self, page):
        collector = tenders.PublicTenders({'keywords': '遥感'})
        item = tenders.CollectedItem(url=URL, title='遥感采购公告')
        page.return_value = '欢迎访问采购平台' * 20
        self.assertFalse(collector.fetch_detail(item).content)
        page.return_value = '遥感采购公告 投标截止时间：2020年3月2日'
        self.assertFalse(collector.fetch_detail(item).content)
        page.return_value = '遥感采购公告 正文' * 20
        self.assertIn('遥感', collector.fetch_detail(item).content)

    @patch.dict('os.environ', CRM_TENDER_TAVILY_KEY='test')
    @patch.object(tenders.requests, 'post')
    @patch.object(tenders, 'read_page', return_value='')
    def test_optional_index(self, page, post):
        tenders.indexed_notices.cache_clear()
        self.addCleanup(tenders.indexed_notices.cache_clear)
        post.return_value.json.return_value = {'results': [
            {'title': '智能体采购公告', 'url': URL},
            {'title': '智能体采购公告', 'url': 'https://other.example/x.html'}]}
        c = tenders.PublicTenders({'keywords': '智能体'})
        self.assertEqual([i.url for i in c.collect()], [URL])
        c.collect()
        post.assert_called_once()

    @patch.object(intelligence, 'record_operation_log')
    def test_manual_import(self, log):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE lead_sources(id INTEGER PRIMARY KEY, name, source_type, url,
              parser_type, enabled, keywords, last_scraped_at);
            CREATE TABLE raw_intelligence(id INTEGER PRIMARY KEY, source_id, url, url_hash UNIQUE,
              title, content, publish_date, content_hash, status, snippet, attachment_path, keywords_matched);
        """)
        app = Flask(__name__)
        data = dict(topic='遥感', title='遥感监测服务采购公告', url=URL, content='公开正文' * 20)
        intelligence.register_routes(app)
        client = app.test_client()
        with patch.object(intelligence, 'get_db', return_value=db), patch(
                'extensions.verify_token', return_value={'username': 'test'}), patch(
                'extensions.user_can', return_value=False) as can:
            path = '/api/intelligence/public-import'
            self.assertEqual(client.post(path, json=data).get_json()['code'], 403)
            can.return_value = True
            self.assertEqual(len(client.get('/api/intelligence/public-topics').get_json()['data']), 8)
            for _ in range(2):
                result = client.post(path, json=data).get_json()
                self.assertEqual(result['code'], 200)
            self.assertEqual(db.execute('SELECT count(*) FROM raw_intelligence').fetchone()[0], 1)
            log.assert_called_once()

    @patch('dual_engine.ensure_relevance_score_column')
    @patch.object(tenders.PublicTenders, 'collect', return_value=[])
    @patch.object(scheduler, '_open_db')
    def test_empty_subscription_records_attempt(self, db, collect, ensure):
        reader, writer = MagicMock(), MagicMock()
        db.side_effect = [reader, writer]
        reader.cursor.return_value.fetchall.return_value = [
            dict(id=7, name='订阅', parser_type='public_tenders', keywords='遥感')]
        self.assertEqual(scheduler.collect_due_intelligence(), 0)
        collect.assert_called_once()
        writer.cursor.return_value.execute.assert_called_with(
            'UPDATE lead_sources SET last_scraped_at=CURRENT_TIMESTAMP WHERE id=?', (7,))
