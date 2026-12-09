import unittest
from extraction import analyze, normalized, page_url_matches
from fixtures import IDENTITY, CASES, page, REQUIRED, FORBIDDEN, BODY

class ExtractionTests(unittest.TestCase):
    def test_bad_identity_and_incomplete_context_rejected_before_extraction(self):
        def forbidden(*args,**kwargs):
            raise AssertionError('Do not run parser for untrusted identity')
        for label,raw,url,valid in CASES:
            if valid: continue
            with self.subTest(case=label):
                result=analyze(raw,url,IDENTITY,extractor=forbidden)
                self.assertEqual(result['status'],'REJECTED')
                self.assertEqual(result['candidate_text'],'')

    def test_critical_instruction_loss_never_passes(self):
        def incomplete(*args,**kwargs):
            return 'Описание вымышленного учебного очистителя. Нанесите состав на учебную пластину. Выдержка 30 секунд. '+('Общий текст. '*10)
        result=analyze(page(),IDENTITY.url,IDENTITY,extractor=incomplete)
        self.assertEqual(result['reason'],'missing_numeric_or_warning_text')
        self.assertEqual(result['verification_status'],'WEB_UNVERIFIED')

    def test_noisy_candidate_never_verified_and_preserves_numbers_if_accepted(self):
        for label,raw,url,valid in CASES:
            if not valid: continue
            result=analyze(raw,url,IDENTITY)
            with self.subTest(case=label):
                self.assertEqual(result['verification_status'],'WEB_UNVERIFIED')
                if result['status']=='CANDIDATE':
                    for phrase in REQUIRED:
                        self.assertIn(normalized(phrase),normalized(result['candidate_text']))
                    for phrase in FORBIDDEN:
                        self.assertNotIn(normalized(phrase),normalized(result['candidate_text']))
                else:
                    self.assertIn(result['reason'],('missing_numeric_or_warning_text','empty_or_oversize_extraction','extraction_error'))

    def test_exact_url_only(self):
        for url in ('http://manufacturer.example/cleaner/ax-123',
                    IDENTITY.url+'?redirect=1',
                    'https://manufacturer.example@other.example/cleaner/ax-123',
                    IDENTITY.url+'#fragment'):
            self.assertFalse(page_url_matches(url,IDENTITY.url))

if __name__=='__main__':
    unittest.main()
