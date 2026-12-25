import sqlite3
import unittest
from unittest.mock import patch

from flask import Flask, request
from routes import leads
from services.customer_match import candidates


class Cursor(sqlite3.Cursor):
    def execute(self, sql, args=()):
        return super().execute(sql.replace(' FOR UPDATE', ''), args)


class Connection(sqlite3.Connection):
    def cursor(self):
        return super().cursor(Cursor)


class CustomerMatchTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.db = sqlite3.connect(':memory:', factory=Connection)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE users(username, name, role, status);
            INSERT INTO users VALUES('a','Alice','销售','在职'),('b','Bob','销售','在职');
            CREATE TABLE user_roles(username,role);
            INSERT INTO user_roles VALUES('a','销售');
            CREATE TABLE customers(id INTEGER PRIMARY KEY,company,name,phone,owner_id,
                level,source,contact_name,industry,region,created_at,last_follow);
            INSERT INTO customers(id,company,name,phone,owner_id) VALUES(1,'甲（总部）','王','138-1234-1234','a');
            CREATE TABLE customer_owners(customer_id,username);
            CREATE TABLE scraped_leads(id,company,status,assigned_to,business_id,evaluated_at);
            INSERT INTO scraped_leads VALUES(1,'甲 (总部)','evaluated',NULL,NULL,NULL),
                (2,'乙','evaluated',NULL,NULL,NULL);
            CREATE TABLE business(id INTEGER PRIMARY KEY,title,cust_id,stakeholder,amount,stage,
                probability,predict_date,source,industry,region,owner_id,address,customer_relation,
                weekly_plan,next_week_plan,plan_week,note,status);
        """)
        for name, result in [('get_db', self.db), ('user_can', True), ('record_operation_log', None)]:
            mock = patch.object(leads, name, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)

    def call(self, body, batch=False):
        with self.app.test_request_context('/', json=body):
            request.current_user = {'role':'主任', 'username':'boss'}
            if batch:
                return leads.allocation_confirm.__wrapped__().get_json()
            return leads.assign_lead.__wrapped__(1).get_json()

    def test_scope(self):
        query = {'phone':'13812341234'}
        self.assertFalse(candidates(self.db.cursor(), query, 'b'))
        self.db.execute("INSERT INTO customer_owners VALUES(1,'b')")
        self.assertEqual(candidates(self.db.cursor(), query, 'b')[0]['id'], 1)

    def test_reuse(self):
        self.assertEqual(self.call({'assigned_to':'a'})['code'], 409)
        self.assertEqual(self.call({'assigned_to':'b','customer_id':1})['code'], 409)
        body = {'assigned_to':'a','customer_id':1}
        self.assertEqual(self.call(body)['code'], 200)
        self.assertEqual(self.call(body)['code'], 409)
        self.assertEqual(self.db.execute('SELECT count(*) FROM customers').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM business WHERE cust_id=1').fetchone()[0], 1)

    def test_batch(self):
        result = self.call({'allocations':[{'lead_id':i,'assigned_to':'a'} for i in (1,2)]}, True)
        self.assertEqual(result['data']['success_count'], 1, result)
        self.assertEqual(result['data']['failures'][0]['lead_id'], 1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM customers').fetchone()[0], 2)

    def test_explicit_new(self):
        result = self.call({'assigned_to':'a','confirm_new':True})
        self.assertEqual(result['data']['customer_id'], 2)
