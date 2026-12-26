"""Synthetic cases for previously unrecognized short complaint wording."""
import unittest
from app.reply_policy import analyze_customer_message, missing_complaints
from app.safety import review_intent, safe_fallback_reply, classify, validate_reply
from types import SimpleNamespace


class ComplaintRegression(unittest.TestCase):
    def test_explicit_missing_cartridge_has_contextual_fallback(self):
        product = SimpleNamespace(name='TEST holder', category='Ароматизаторы', brand='TEST', facts=[])
        for text in ('Получил только корпус. Без картриджа.',
                     'Пришло только корпус без ароматического картриджа',
                     'Получила только корпус, без арома катриджа.'):
            with self.subTest(text=text):
                analysis = analyze_customer_message(text, 2)
                self.assertIn('MISSING_PARTS', analysis['complaints'])
                self.assertEqual(review_intent(text), 'MISSING_PARTS')
                review = SimpleNamespace(text=text, rating=2, marketplace='wb', sections={}, **classify(text, product.category))
                reply = validate_reply(safe_fallback_reply(review, product))
                self.assertIn('корпус без картриджа', reply)
                self.assertNotIn('должно быть', reply)
                self.assertEqual(missing_complaints(analysis, reply), [])

    def test_not_a_missing_component(self):
        for text in ('Получил корпус без повреждений.',
                     'Корпус без картриджа по описанию, всё хорошо.',
                     'Получил только корпус без картриджа, как заявлено.',
                     'Получил только корпус без картриджа, все отлично.',
                     'Получил только корпус без картриджа, как и заказал.',
                     'Получил только корпус, без картриджа как заявлено. Отлично!'):
            self.assertNotIn('MISSING_PARTS', analyze_customer_message(text, 5)['complaints'])
        self.assertIn('MISSING_PARTS', analyze_customer_message('Получил только корпус без картриджа. По описанию он должен быть.', 2)['complaints'])
        mixed = analyze_customer_message('Всё отлично, но картридж не положили.', 5)
        self.assertIn('MISSING_PARTS', mixed['complaints'])
        self.assertEqual(missing_complaints(mixed, 'Нам жаль, что Вы не обнаружили картридж.'), [])
        self.assertEqual(missing_complaints(mixed, 'Спасибо за высокую оценку!'), ['MISSING_PARTS'])

    def test_weak_scent_and_preference_are_distinct(self):
        for text in ('Запах слабый.', 'Аромат очень слабый.', 'Слабый аромат нравится, но через день уже нет запаха.'):
            self.assertIn('WEAK_SCENT', analyze_customer_message(text, 2)['complaints'])
            self.assertEqual(review_intent(text), 'WEAK_SCENT')
        for text in ('Запах не слабый.', 'Слабый аромат нравится.', 'Аромат слабый, мне нравится.', 'Запах слабый, но мне нравится.',
                     'Аромат слабый. Именно такой и хотел.'):
            self.assertNotIn('WEAK_SCENT', analyze_customer_message(text, 5)['complaints'])
            self.assertNotEqual(review_intent(text), 'WEAK_SCENT')

    def test_specific_acceptance_keeps_independent_complaints(self):
        for text in ('Получил только корпус без картриджа, как и заказал. Но упаковка повреждена.',
                     'Запах слабый, но мне нравится. Упаковка мятая.'):
            self.assertEqual(analyze_customer_message(text, 5)['complaints'], ['PACKAGING_ISSUE'])
        self.assertIn('WEAK_SCENT', analyze_customer_message('Аромат слабый. Именно такой и хотел. Но через день запах пропал.', 5)['complaints'])

    def test_direct_acknowledgement_of_ineffectiveness(self):
        analysis = analyze_customer_message('Не помогло.', 2)
        self.assertEqual(missing_complaints(analysis, 'Нам жаль, что средство не помогло.'), [])
        self.assertEqual(missing_complaints(analysis, 'Нам жаль, что покупка не понравилась.'), ['NO_RESULT'])
