import sqlite3
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from flask import Flask, request
from extensions import auto_complete_if_paid_off
from routes import contracts, business, system


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE contracts(id, contract_name, total_amt, paid_amt, status, is_framework,
                tax_amount, owner_id, expected_income_date, acceptance_date, b_id);
            INSERT INTO contracts VALUES(1,'demo',100,30,'执行中',0,0,'a','2020-01-01',NULL,1);
            CREATE TABLE contract_acceptances(contract_id, acceptance_amount, tax_amount);
            INSERT INTO contract_acceptances VALUES(1,30,0);
            CREATE TABLE users(username,name);
            CREATE TABLE customers(id,company,name);
            CREATE TABLE business(id,title,owner_id,status,reject_reason,created_at,source,
                probability,predict_date,plan_week,weekly_plan,next_week_plan,cust_id,amount);
            INSERT INTO business VALUES(1,'demo','a','active',NULL,'2020-01-01','智能线索-官网',
                60,NULL,'2020-W52','A','B',NULL,150);
            CREATE TABLE business_plan_history(business_id,plan_type,week_label,content,created_at);
            CREATE TABLE follow_logs(id INTEGER PRIMARY KEY,ref_type,ref_id,user_id,subject,content,next_plan,log_time);
        """)
        for mod in (business,system):
            for name,value in [('get_db',self.db),('user_can',False),('record_operation_log',None)]:
                mock = patch.object(mod,name,return_value=value)
                mock.start()
                self.addCleanup(mock.stop)

    def call(self, fn, *args, path='/', body=None):
        with self.app.test_request_context(path,json=body):
            request.current_user={'username':'a','role':'sales'}
            return fn.__wrapped__(*args).get_json()

    def test_partial_and_full(self):
        def status():
            auto_complete_if_paid_off(self.db.cursor(),1,strict=True)
            return self.db.execute('SELECT status FROM contracts').fetchone()[0]
        self.assertEqual(status(),'执行中')
        self.db.execute('UPDATE contracts SET paid_amt=100')
        self.assertEqual(status(),'执行中')
        self.db.execute('INSERT INTO contract_acceptances VALUES(1,70,0)')
        self.assertEqual(status(),'已完成')

    def test_same_day(self):
        def key(number):
            return contracts._acceptance_key(1,'2026-01-01',contracts._import_note({'document_no':number}))
        self.assertNotEqual(key('AB'),key('AC'))
        self.assertEqual(key('AB'),key('ab'))

    def test_new_year(self):
        self.assertEqual(business._next_plan_week(date(2026,12,31)), '2027-W01')
        self.assertEqual(business._next_plan_week(date(2026,12,26)), '2026-W52')

    def test_business(self):
        item = self.call(business.get_business)['data'][0]
        self.assertEqual(item['remaining_amount'],50)
        self.assertEqual(item['weekly_plan'],'B')
        review = (date.today()+timedelta(days=2)).isoformat()
        self.assertEqual(self.call(business.delete_business,1,body={'outcome':'paused','review_date':review,'reason':'test'})['code'],200)
        self.assertEqual(self.call(business.get_business,path='/?status=paused')['data'][0]['review_date'],review)
        self.assertFalse(self.call(business.get_business,path='/?status=deleted')['data'])

    def test_alerts(self):
        self.db.execute('UPDATE contracts SET paid_amt=10')
        self.db.execute("UPDATE business SET owner_id='other'")
        alerts = self.call(system.get_alerts)['data']['alerts']
        self.assertEqual(len(alerts),1)
        self.assertEqual(alerts[0]['amount'],20)
        self.assertEqual(self.call(system.handle_alert,body={'action':'认领','id':alerts[0]['id']})['code'],200)
        self.assertEqual(self.call(system.get_alerts)['data']['alerts'][0]['history'][0]['user_id'],'a')
        self.db.execute('UPDATE contracts SET paid_amt=30')
        self.assertFalse(self.call(system.get_alerts)['data']['alerts'])
