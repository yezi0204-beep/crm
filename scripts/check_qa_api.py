import os
import sys
from pathlib import Path

username = os.environ['CRM_TEST_USERNAME']
password = os.environ['CRM_TEST_PASSWORD']
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from app import app

with app.test_client() as client:
    login_response = client.post('/api/auth/login', json={'username': username, 'password': password})
    token = login_response.get_json()['data']['token']

    auth_header = 'Bearer ' + token
    qa_response = client.post(
        '/api/qa',
        json={'question': '我负责的客户有多少个？', 'stream': False},
        headers={'Authorization': auth_header}
    )

    data = qa_response.get_json()
    print('Code:', data['code'])
    print('Message:', data['message'])
    print('Answer:', data['data']['answer'][:200], '...')
