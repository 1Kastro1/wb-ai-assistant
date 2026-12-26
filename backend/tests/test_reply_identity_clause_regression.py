"""A completed greeting followed by a first-person subordinate clause is not a name."""
from types import SimpleNamespace
import unittest
from app.reply_identity import normalize_reply_opening, _FIRST_PERSON_CLAUSE_VERBS


class ReplyIdentityClauseTests(unittest.TestCase):
    def test_preserve_first_person_clause(self):
        review = SimpleNamespace(buyer_name='', buyer_name_hidden=False)
        for greeting in ('Здравствуйте!', 'Здравствуйте.', 'Добрый день!'):
            for verb in sorted(_FIRST_PERSON_CLAUSE_VERBS):
                verb = verb.capitalize()
                text = f'{greeting} {verb}, что восприятие аромата индивидуально.'
                self.assertEqual(normalize_reply_opening(text, review), text)

    def test_other_names_and_unfinished_salutation_are_removed(self):
        for text in ('Здравствуйте, Виктор! Спасибо.', 'Здравствуйте. Виктор, спасибо.', 'Здравствуйте! Вера, что аромат слабый?', 'Здравствуйте, Знаем! Спасибо.', 'Здравствуйте: Понимаем, что это не имя.',
                     'Здравствуйте! Понимаем, благодарим за отзыв.'):
            self.assertNotEqual(normalize_reply_opening(text, SimpleNamespace(buyer_name='')), text)

    def test_known_name_preserved_unless_hidden(self):
        text = 'Здравствуйте, Виктор! Спасибо.'
        self.assertEqual(normalize_reply_opening(text, SimpleNamespace(buyer_name='Виктор')), text)
        self.assertNotEqual(normalize_reply_opening(text, SimpleNamespace(buyer_name='Виктор', buyer_name_hidden=True)), text)
