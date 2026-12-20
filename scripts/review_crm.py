"""Read-only source review with isolated SQLite fixtures. Run from repository root."""
import ast
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch
from datetime import date
from flask import Flask, request

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'backend'))
files = [p for p in (root/'backend').rglob('*.py') if 'vendor' not in p.parts]
routes = 0
for path in files:
    tree = ast.parse(path.read_text('utf-8-sig'))
    routes += sum(isinstance(n, ast.Call) and getattr(n.func, 'attr', '') == 'route' for n in ast.walk(tree))
print('Python, route calls, Vue, JS:', len(files), routes,
      *[len(list((root/'frontend/src').rglob(ext))) for ext in ('*.vue','*.js')])
from routes import project_external as p, menu_grants as m, receivables as r, finance as f
class TestCursor(sqlite3.Cursor):
    # SQLite has no row-lock syntax. Concurrency requires MySQL integration tests.
    def execute(self, sql, args=()):
        return super().execute(sql.replace(" FOR UPDATE", ""), args)


class TestDB(sqlite3.Connection):
    def cursor(self):
        return super().cursor(TestCursor)


db = sqlite3.connect(':memory:', factory=TestDB)
db.row_factory = sqlite3.Row
db.executescript("""
create table contracts(id,actual_cost_procurement,actual_cost_outsource,cust_id,contract_name,contract_no,party_a,total_amt,owner_id,status,paid_amt);
insert into contracts values(1,8000,0,1,'demo','1','A',1000,'b','active',300);
create table project_external_costs(contract_id,cost_type,amount,paid_amount);
insert into project_external_costs values(1,'outsource',500,0);
create table users(username,role,department,name);
insert into users values('b','staff','','B');
create table user_menu_grants(username,menu_key,data_scope,granted_by,created_at);
create table contract_acceptances(contract_id,acceptance_amount,tax_amount,acceptance_date);
insert into contract_acceptances values(1,1000,0,'2026-03-10');
create table payment_records(contract_id,payment_date,amount,note,id integer primary key);
insert into payment_records values(1,'2026-04-01',300,'',1);
""")
p._sync_totals(db.cursor(),1,'outsource')
assert db.execute('select actual_cost_procurement from contracts').fetchone()[0] == 8000
print('procurement expected 8000, actual',db.execute('select actual_cost_procurement from contracts').fetchone()[0])
app = Flask(__name__)
with patch.object(m,'get_db',return_value=db),patch.object(m,'user_can',return_value=True),patch.object(m,'record_operation_log'),patch.object(m,'get_role_permissions',return_value=set()):
    body={'menus':['rd_projects'],'scopes':{}}
    for fn in (m.set_grants,m.get_grants,m.set_grants):
        with app.test_request_context('/',json=body):
            request.current_user={'username':'a'}
            result=fn.__wrapped__('b').get_json()
            assert result['code'] == 200, result
            print(fn.__name__,result['code'],result['message'])
            if fn==m.get_grants:
                body['scopes']=result['data']['scopes']
row=r._fetch_contract_rows(db.cursor(),date(2026,3,31))[0]
assert r._row_to_snapshot(row,date(2026,3,31))['receivable'] == 1000
print('March AR expected 1000, actual',r._row_to_snapshot(row,date(2026,3,31))['receivable'])
db.executescript("""create trigger fail_update before update on contracts begin select raise(abort,'mock failure'); end;""")
with patch.object(f,'get_db',return_value=db),patch.object(f,'record_operation_log'),app.test_request_context('/',json={'contract_id':1,'payment_date':'2026-04-02','amount':100}):
    request.current_user={'username':'a'}
    result = f.create_payment_record.__wrapped__().get_json()
    assert result['code'] == 500 and result['message'] == 'mock failure', result
    print('payment rollback OK')
    print('detail sum and cached total',tuple(db.execute('select (select sum(amount) from payment_records),paid_amt from contracts').fetchone()))
    assert tuple(db.execute('select (select sum(amount) from payment_records),paid_amt from contracts').fetchone()) == (300,300)
assert str(p._clean_amount('1.005')) == '1.01'
for bad in ('-0.001', 'NaN', 'Infinity', 'invalid', '1e30'):
    try:
        p._clean_amount(bad)
    except ValueError:
        continue
    raise AssertionError(bad)
row = r._fetch_contract_rows(db.cursor(), date(2026,4,1))[0]
assert r._row_to_snapshot(row,date(2026,4,1))['receivable'] == 700
with patch.object(f,'get_db',return_value=db), app.test_request_context('/',json={'payment_date':'2026-04-01','amount':450}):
    request.current_user={'username':'a'}
    assert f.update_payment_record.__wrapped__(1).get_json()['message'] == 'mock failure'
    assert db.execute('select amount from payment_records where id=1').fetchone()[0] == 300
batch = [{'data': {'contract_id':1,'payment_date':'2026-04-02','amount':450,'duplicate_id':1}, 'duplicate_action':'replace'}]
with patch.object(f,'get_db',return_value=db), app.test_request_context('/',json=batch):
    result = f.import_execute_payments.__wrapped__().get_json()
    assert result['data']['results'][0]['message'] == 'mock failure', result
    assert db.execute('select amount from payment_records where id=1').fetchone()[0] == 300
print('update and import rollback OK')
db.execute('DROP TRIGGER fail_update')
with patch.object(f,'get_db',return_value=db), patch.object(f,'record_operation_log'), patch('services.settlement.auto_complete_if_paid_off'), app.test_request_context('/',json={'contract_id':1,'payment_date':'2026-04-02','amount':100}):
    request.current_user={'username':'a'}
    assert f.create_payment_record.__wrapped__().get_json()['code'] == 200
    assert tuple(db.execute('select (select sum(amount) from payment_records),paid_amt from contracts').fetchone()) == (400,400)
print('amount validation, cutoff day and payment success OK')
db.close()
