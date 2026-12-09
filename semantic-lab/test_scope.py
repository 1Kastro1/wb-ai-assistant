"""Model-free test of the experiment's filters."""
import unittest
from benchmark import dataset,eligible,metrics


class ScopeTests(unittest.TestCase):
    def test_synthetic_fixture_and_adversarial_rows(self):
        rows,queries=dataset()
        target=queries[0]
        self.assertIn('scent-none',{r['id'] for r in rows if eligible(target,r)})
        for row in rows:
            if row['id'].startswith('wrong-') or row['id'] in ('quarantine','unverified','protected','incomplete'):
                self.assertFalse(eligible(target,row),row['id'])
        for query in queries:
            if not query['expected']:
                self.assertFalse(any(eligible(query,row) for row in rows),query['id'])

    def test_no_false_approval_metric(self):
        self.assertEqual(metrics([{'expected':['x'],'ranked':['y','x']},{'expected':[],'ranked':[]}]),
                         {'positive_cases':1,'empty_cases':1,'top1_correct':0,'top3_correct':1,'empty_correct':1})


if __name__=='__main__':
    unittest.main()
