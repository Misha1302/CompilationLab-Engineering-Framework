import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from route import route


class UXMethodology(unittest.TestCase):
    def test_existing_user_facing_routes_expose_m07(self):
        for profile in ('prototype', 'standard-product', 'high-security'):
            for book in ('new-product', 'feature', 'bug', 'spec-change', 'audit', 'ux-audit'):
                with self.subTest(profile=profile, book=book):
                    result = route(ROOT, book, [profile], [])
                    self.assertIn('M07', result['task_methods'])
                    self.assertIn('M07', result['prerequisite_order'])
        audit = route(ROOT, 'ux-audit', ['standard-product'], [])
        self.assertEqual(audit['first_read'], 'methodologies/M07.md')
        self.assertEqual(audit['skill'], 'interface-review')

    def test_feature_preserves_primary_route(self):
        result = route(ROOT, 'feature', ['prototype'], [])
        self.assertEqual(result['skill'], 'engineering-orchestrator')
        self.assertEqual(result['first_read'], 'methodologies/M03.md')
        self.assertNotIn('M07', result['project_required'])

    def test_owner_requirement_trace(self):
        records = json.loads((ROOT / 'registry/requirements.json').read_text())
        record = next(r for r in records if r['id'] == 'OWN-012-UX-LIFECYCLE')
        self.assertEqual(record['origin'], 'OWNER_REQUIREMENT')
        for path in record['targets']:
            self.assertTrue((ROOT / path).is_file(), path)


if __name__ == '__main__':
    unittest.main()
