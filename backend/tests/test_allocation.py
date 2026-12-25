import json
import sqlite3
import unittest
from unittest.mock import patch

from flask import Flask, request
from routes import receivables
from services.allocation import prepare, attach_allocations


class TestCursor(sqlite3.Cursor):
    def execute(self, sql, args=()):
        return super().execute(sql.replace(' FOR UPDATE', ''), args)


class TestConnection(sqlite3.Connection):
    def cursor(self):
        return super().cursor(TestCursor)


class AllocationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:', factory=TestConnection)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE contracts(id,owner_id);
            INSERT INTO contracts VALUES(1,'a');
            CREATE TABLE receivable_snapshots(contract_id,quarter,snapshot_date);
            INSERT INTO receivable_snapshots VALUES(1,'2024Q1','2024-03-31'),(1,'2024Q2','2024-06-30');
            CREATE TABLE receivable_overrides(contract_id,quarter,payback_plan);
            CREATE TABLE payment_records(id, contract_id, payment_date, amount);
            INSERT INTO payment_records VALUES
                (1,1,'2024-03-31',300),(2,1,'2024-04-01',60.05),
                (3,1,'2024-04-02',50),(4,2,'2024-04-02',500),
                (5,1,NULL,100),(6,1,'2099-01-01',100);
        """)
        self.nodes = [{'node':'B','amt':60}, {'node':'A','amt':40.05,'due':'2024-05-01'}]
        self.plan = prepare(self.nodes, '2024-03-31')

    def load(self):
        item = {'contract_id':1, 'payback_plan':json.dumps(self.plan)}
        attach_allocations(self.db.cursor(), [item])
        return item['allocation']

    def test_split_and_surplus(self):
        result = self.load()
        self.assertEqual(result['applied'],100.05)
        self.assertEqual(result['surplus'],10)
        b,a = result['nodes']
        self.assertEqual([r['id'] for r in b['links']], [2,3])
        self.assertEqual(b['links'][0]['amount'],20)
        self.assertEqual(a['applied'],40.05)
        self.assertEqual(result, self.load())
        self.assertNotIn('applied',self.plan[0])

    def test_recalculate(self):
        self.db.execute('DELETE FROM payment_records WHERE id=3')
        self.assertEqual(self.load()['applied'],60.05)
        self.db.execute('UPDATE payment_records SET amount=10 WHERE id=2')
        self.assertEqual(self.load()['applied'],10)
        self.db.execute('UPDATE payment_records SET amount=-1 WHERE id=2')
        self.assertIn('error',self.load())

    def test_manual_and_invalid(self):
        for value in (0, -1, 'NaN', '0.001'):
            with self.assertRaises(ValueError):
                prepare([{'amt':value}], '2024-03-31')
        self.db.execute("INSERT INTO receivable_overrides VALUES(1,'2024Q1',?)",
                        (json.dumps([{'amt':50,'applied':10}]),))
        with self.assertRaises(ValueError):
            receivables._auto_plan(self.db.cursor(),1,'2024Q1',self.nodes,'2024-03-31')

    def test_inherited_anchor(self):
        self.db.execute("INSERT INTO receivable_overrides VALUES(1,'2024Q2',?)",(json.dumps(self.plan),))
        with self.assertRaises(ValueError):
            receivables._auto_plan(self.db.cursor(),1,'2024Q2',self.nodes,'2024-06-30')
        _, result = receivables._auto_plan(self.db.cursor(),1,'2024Q2',self.nodes,'2024-03-31')
        self.assertEqual(result,self.load())

    def test_preview_scope(self):
        app = Flask(__name__)
        with patch.object(receivables,'get_db',return_value=self.db), patch.object(receivables,'_is_receivables_admin',return_value=False):
            with app.test_request_context('/',json={'quarter':'2024Q1','payback_plan':self.nodes,'auto_after':'2024-03-31'}):
                for user, code in [('b',403),('a',200)]:
                    request.current_user = {'username':user}
                    result = receivables.allocation_preview.__wrapped__(1).get_json()
                    self.assertEqual(result['code'],code)

    def test_import_preserves_allocation(self):
        app = Flask(__name__)
        self.db.execute("INSERT INTO receivable_overrides VALUES(1,'2024Q1',?)",(json.dumps(self.plan),))
        self.db.commit()
        body = {'quarter':'2024Q1','rows':[{'contract_id':1,'fields':{'payback_plan':self.nodes}}]}
        with patch.object(receivables,'get_db',return_value=self.db), patch.object(receivables,'_require_import_perm',return_value=None):
            with app.test_request_context('/',json=body):
                request.current_user = {'username':'a'}
                result = receivables.import_apply.__wrapped__().get_json()
                self.assertEqual(result['code'],409)
                self.assertEqual(json.loads(self.db.execute('SELECT payback_plan FROM receivable_overrides').fetchone()[0]),self.plan)

    def test_changed_payment_requires_new_preview(self):
        app = Flask(__name__)
        body = {'quarter':'2024Q1','auto_after':'2024-03-31','payback_plan':self.nodes,'preview':self.load()}
        self.db.execute('DELETE FROM payment_records WHERE id=2')
        with patch.object(receivables,'get_db',return_value=self.db), patch.object(receivables,'_is_receivables_admin',return_value=True):
            with app.test_request_context('/',json=body):
                request.current_user = {'username':'a'}
                result = receivables.save_override.__wrapped__(1).get_json()
                self.assertEqual(result['code'],409)
