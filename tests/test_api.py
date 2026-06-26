
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import app

class AegisApiUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = app.DB_PATH
        app.DB_PATH = Path(self.tmp.name) / 'test.db'
        app.init_db(seed=True)
        self.conn = app.db(app.DB_PATH)

    def tearDown(self):
        self.conn.close()
        app.DB_PATH = self.old
        self.tmp.cleanup()

    def test_seed_creates_requests_agents_and_audit(self):
        boot = app.bootstrap(self.conn)
        self.assertGreaterEqual(len(boot['requests']), 2)
        self.assertGreaterEqual(len(boot['agents']), 5)
        self.assertIn('model_governance', boot['settings'])
        self.assertGreaterEqual(boot['metrics']['trace']['traces'], 3)

    def test_create_request_and_approve_gate(self):
        req = app.create_request(self.conn, 'usr_jrivera', 'Launch a Dentsu ad campaign from this brief', 'ad_campaign')
        self.assertEqual(req['status'], 'plan_review')
        first_gated = next(s for s in req['steps'] if s['gate'] != 'none')
        updated = app.approve_step(self.conn, first_gated['id'], 'usr_jrivera')
        step = next(s for s in updated['steps'] if s['id'] == first_gated['id'])
        self.assertEqual(step['status'], 'done')
        self.assertTrue(updated['artifacts'])

    def test_override_keeps_step_at_validation_gate(self):
        req = app.get_request(self.conn, 'req_acme')
        step = next(s for s in req['steps'] if s['status'] == 'awaiting_user_validation')
        updated = app.approve_step(self.conn, step['id'], 'usr_jrivera', 'override', {'payload': {'payment_terms': 'Net-30'}})
        same = next(s for s in updated['steps'] if s['id'] == step['id'])
        self.assertEqual(same['status'], 'awaiting_user_validation')
        self.assertEqual(same['payload_json']['payment_terms'], 'Net-30')

    def test_audit_hash_chain(self):
        rows = self.conn.execute('SELECT * FROM audit_log ORDER BY seq').fetchall()
        self.assertGreater(len(rows), 1)
        for prev, cur in zip(rows, rows[1:]):
            self.assertEqual(cur['prev_hash'], prev['hash'])

if __name__ == '__main__':
    unittest.main()
