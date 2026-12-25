import sqlite3
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from flask import Flask, request
from routes import dashboard, system, workhours
from services import workbench


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE users(username, role, name, department, status);
            INSERT INTO users VALUES('me','销售','本人','市场','在职'),('other','销售','同事','市场','在职');
            CREATE TABLE user_roles(username, role);
            INSERT INTO user_roles VALUES('me','项目经理');
            CREATE TABLE business(id,title,owner_id,project_manager,status,predict_date,
                                  reject_reason,created_at,source,probability);
            INSERT INTO business VALUES(1,'兼岗','me','me','active','2020-01',NULL,NULL,'',50),
                (2,'仅管项目','other','me','active','2020-02',NULL,NULL,'',40),
                (3,'他人','other','other','active','2020-03',NULL,NULL,'',50);
            CREATE TABLE contracts(id,owner_id,contract_name,contract_no,cost_status,
                expected_income_date,acceptance_date,total_amt,paid_amt,status);
            CREATE TABLE rd_projects(id,owner_id,name);
            CREATE TABLE follow_logs(ref_id,ref_type,content);
            CREATE TABLE work_hours(id, business_id, project_type, project_id, user_id, work_date,
                                    hours, overtime_hours, description, status, submit_time);
            INSERT INTO work_hours VALUES
                (4,2,'business',2,'other','2026-01-01',4,0,'','pending',1),
                (5,3,'business',3,'other','2026-01-02',3,0,'','pending',2);
        """)
        self.app = Flask(__name__)
        self.permissions = {'workhour.approve'}
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (dashboard, workhours, system):
            stack.enter_context(patch.object(module, 'get_db', return_value=self.db))
        for module in (workbench, workhours, system):
            stack.enter_context(patch.object(module, 'user_can',
                                             side_effect=lambda user, code: code in self.permissions))

    def load(self):
        with self.app.test_request_context('/?username=other'):
            request.current_user = {'username':'me'}
            return dashboard.workbench.__wrapped__().get_json()['data']

    def test_dual_role_dedup_and_scope(self):
        data = self.load()
        self.assertEqual(data['duties'], ['project','sales'])
        self.assertEqual(data['project_count'], 2)
        self.assertEqual(len(data['tasks']), 2)
        first, second = data['tasks']
        self.assertEqual(first['duties'], ['project','sales'])
        self.assertEqual(first['detail'], '兼岗')
        self.assertEqual(second['id'], 'hours:4')
        self.assertEqual(second['query'], {'tab':'approve','record':4})

    def test_assignment_does_not_grant_approval(self):
        self.permissions.clear()
        self.db.execute('DELETE FROM user_roles')
        data = self.load()
        self.assertIn('project', data['duties'])
        self.assertEqual(len(data['tasks']), 1)
        self.assertEqual(data['tasks'][0]['path'], '/alerts')

    def test_secondary_sales_without_projects(self):
        self.db.execute("UPDATE users SET role='项目经理' WHERE username='me'")
        self.db.execute("UPDATE user_roles SET role='销售'")
        self.db.execute("UPDATE business SET project_manager='other'")
        data = self.load()
        self.assertEqual(data['duties'], ['project','sales'])
        self.assertEqual(data['project_count'], 0)
        self.assertEqual(data['tasks'][0]['duties'], ['sales'])

    def test_department_review(self):
        self.db.execute("UPDATE users SET role='主任' WHERE username='me'")
        self.permissions.add('data.view_all')
        self.db.execute("INSERT INTO contracts(id,owner_id,contract_name,cost_status) VALUES(8,'other','合同','pending_dept')")
        data = self.load()
        review = next(t for t in data['tasks'] if t['id']=='cost:8')
        self.assertEqual(review['duties'], ['management'])
        self.assertEqual(review['query'], {'contract':8})
