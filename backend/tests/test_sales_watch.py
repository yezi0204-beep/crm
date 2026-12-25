import sqlite3
import unittest
from datetime import datetime
from unittest.mock import patch
from flask import Flask

from routes import dashboard
from services import sales_watch as watch


NOW = datetime(2026, 12, 22, 10)


def event(i, stage, body='', buyer='甲市林业局', name='遥感监测平台'):
    return dict(id=i, title=buyer + name + stage, buyer=buyer, body=body,
                url=f'https://www.ccgp.gov.cn/project/{i}.htm',
                publish_date=f'2026-12-{i:02d}', collected_at='', source='public_tenders')


class SalesWatchTests(unittest.TestCase):
    def test_project_history(self):
        rows = [event(1, '预算公开'), event(2, '采购意向', '预计采购时间：2027年1月'),
                event(3, '需求征集公告', '意见反馈截止日期：2026年12月18日'),
                event(4, '公开招标公告', '投标截止时间：2027-01-30'),
                event(5, '公开招标公告', buyer='乙市林业局'),
                event(6, '采购意向', name='森林资源建模系统')]
        result = watch.recommend(rows, ['甲市林业局'], NOW)
        self.assertEqual(len(result), 3)
        project = next(p for p in result if p['id'] == 4)
        self.assertFalse(project['expired'])
        self.assertEqual([e['stage'] for e in project['history']],
                         ['预算公开', '采购意向', '需求征集', '正式招标'])
        self.assertEqual(project['history'][1]['months'], 1)
        self.assertIn('重点客户', project['reasons'])

    def test_project_numbers(self):
        rows = [event(1, '预算公开'), event(2, '采购意向', '项目编号：ABC-123'),
                event(3, '需求征集', '项目编号：ABC-123', name='改名后的监测工程')]
        self.assertEqual(len(watch.recommend(rows, [], NOW)), 1)
        rows.append(event(4, '公开招标公告', '项目编号：ABC-456'))
        projects = watch.recommend(rows, [], NOW)
        self.assertEqual(sorted([[e['id'] for e in p['history']] for p in projects]),
                         [[1], [2, 3], [4]])

    def test_ranking_and_deadlines(self):
        rows = [event(1, '需求征集公告', '反馈截止时间：2026年12月22日 14:30'),
                event(2, '采购意向', '预计采购时间：2026年12月', buyer='其他单位'),
                event(3, '需求公示', '反馈截止时间：2026-12-22 09:00', buyer='另一个单位')]
        results = watch.recommend(rows, ['其他单位'], NOW)
        self.assertEqual(results[0]['id'], 1)
        self.assertEqual(results[0]['days'], 0)
        self.assertTrue(next(p for p in results if p['id'] == 3)['expired'])
        self.assertFalse(watch.timing('发布日期2026年12月21日', '需求征集', NOW))
        self.assertFalse(watch.timing('反馈截止时间：2026年2月30日', '需求征集', NOW))
        self.assertFalse(watch.timing('反馈截止时间：2026-12-23 反馈截止时间：2026-12-24', '需求征集', NOW))
        self.assertFalse(watch.recommend([event(1, '中标公告')], [], NOW))

    def test_api(self):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE users(username, role);
            CREATE TABLE user_roles(username, role);
            INSERT INTO users VALUES('me','项目经理'),('other','项目经理');
            INSERT INTO user_roles VALUES('me','销售');
            CREATE TABLE customers(id,company,name,owner_id);
            INSERT INTO customers VALUES(1,'甲市林业局','','me'),(2,'乙市林业局','','other'),
                                         (3,'丙市林业局','','other');
            CREATE TABLE customer_owners(customer_id, username);
            INSERT INTO customer_owners VALUES(2,'me');
            CREATE TABLE sales_watch(username, customer_id);
            INSERT INTO sales_watch VALUES('other',3);
            CREATE TABLE raw_intelligence(id,title,url,publish_date,collected_at,content,source_id,keywords_matched);
            CREATE TABLE lead_sources(id,parser_type,source_type);
            INSERT INTO lead_sources VALUES(1,'public_tenders','政府采购'),(2,NULL,'manual');
            CREATE TABLE intelligence_leads(raw_intelligence_id,buyer);
            INSERT INTO raw_intelligence VALUES
              (1,'乙市林业局遥感监测平台采购意向','https://www.ccgp.gov.cn/a.htm','',CURRENT_TIMESTAMP,'',1,''),
              (2,'内部采购意向','https://www.ccgp.gov.cn/b.htm','',CURRENT_TIMESTAMP,'',2,'人工导入');
        """)
        app = Flask(__name__)
        dashboard.register_routes(app)
        client = app.test_client()
        path = '/api/dashboard/sales-watch'
        with patch.object(dashboard, 'get_db', return_value=db), patch.object(
                dashboard, 'user_can', return_value=False), patch(
                'extensions.verify_token', return_value={'username':'me'}) as token:
            self.assertEqual(client.put(path, json={'ids':[2, 2]}).get_json()['code'], 200)
            self.assertEqual(client.put(path, json={'ids':[3]}).get_json()['code'], 400)
            data = client.get(path+'?username=other').get_json()['data']
            self.assertEqual(data['selected'], [2])
            self.assertEqual(len(data['customers']), 2)
            self.assertEqual(len(data['projects']), 1)
            self.assertIn('重点客户', data['projects'][0]['reasons'])
            self.assertEqual(watch.read_watch(db, 'other'), {3})
            db.execute('DELETE FROM customer_owners')
            self.assertFalse(client.get(path).get_json()['data']['selected'])
            token.return_value = {'username':'other'}
            self.assertEqual(client.get(path).get_json()['code'], 403)
