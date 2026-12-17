import os
import re
import json
import unittest
import test_support
from werkzeug.test import Client
from werkzeug.wrappers import Response
import app

class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.client = Client(app.application, Response)

    def test_login_required_for_views_and_apis(self):
        self.assertEqual(self.client.get('/list/').status_code, 302)
        self.assertEqual(self.client.get('/state/').status_code, 302)
        self.assertEqual(self.client.get('/list/api/states').status_code, 401)

    def test_login_and_csrf_protection(self):
        page = self.client.get('/login').get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        response = self.client.post('/login', data={
            'csrf_token': token,
            'username': os.environ['RATESANGAM_ADMIN_USERNAME'],
            'password': os.environ['RATESANGAM_ADMIN_PASSWORD']
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get('/list/').status_code, 200)
        blocked = self.client.post('/state/api/jobs', json={})
        self.assertIn('Security token', blocked.get_json()['error'])
        page = self.client.get('/list/').get_data(as_text=True)
        csrf = json.loads(re.search(r'window.CSRF_TOKEN=([^;]+);', page).group(1))
        response = self.client.post('/state/api/jobs', json={}, headers={'X-CSRF-Token': csrf})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['error'], 'State is required')

if __name__ == '__main__':
    unittest.main()
