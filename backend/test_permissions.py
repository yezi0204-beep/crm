import sqlite3
import unittest
from unittest.mock import patch

from flask import Flask
import extensions


class PermissionTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE users(username, role, department);
            CREATE TABLE user_roles(username, role);
            CREATE TABLE role_permissions(role_code, permission_code);
            CREATE TABLE user_menu_grants(username, menu_key, data_scope);
            INSERT INTO users VALUES ('a','staff','dev'), ('b','admin',NULL);
            INSERT INTO user_roles VALUES ('a','sales');
            INSERT INTO role_permissions VALUES ('staff','read'), ('sales','write'),
                ('dept:dev','-write'), ('admin','system.admin');
            INSERT INTO user_menu_grants VALUES ('a','operation_logs','self');
        """)
        mock = patch.object(extensions, 'get_db', return_value=db)
        self.get_db = mock.start()
        self.addCleanup(mock.stop)

    def test_role_denial(self):
        self.assertEqual(extensions.get_role_permissions('a'), {'read'})

    def test_cache_per_user(self):
        with Flask(__name__).test_request_context():
            permissions = extensions.get_user_permissions
            self.assertEqual(permissions('b'), ['system.admin'])
            self.assertEqual(permissions('a'), ['read', 'system.logs'])
            self.get_db.reset_mock()
            self.assertEqual(permissions('b'), ['system.admin'])
            self.get_db.assert_not_called()
