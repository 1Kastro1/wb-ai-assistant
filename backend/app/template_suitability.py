"""Compatibility checks for stock replies, including historical approvals."""
import re

from .review_context import buyer_message


POSITIVE_ONLY = re.compile(
    r'за (?:вашу )?высокую оценку|за положительн\w* отзыв|пользуйтесь с удовольствием'
    r'|желаем (?:вам )?(?:приятн\w* (?:использован\w*|впечатлен\w*)|удачных покупок)'
    r'|пусть [^.!?\n]{1,60}(?:радует|будет вам полезн)'
    r'|(?:рады|приятно)[^.!?\n]{0,30}(?:довольн\w* (?:покупкой|товаром)|'
    r'(?:покупка|товар|аромат|запах)[^.!?\n]{0,20}(?:понравил\w*|оставил\w* хорошее впечатление)'
    r'|вам понравил\w*|вам все понравил\w*|результат порадовал)',
    re.I,
)
ADDRESSES_PROBLEM = re.compile(r'\b(?:жаль|сожале\w*|извин\w*|сочувству\w*|приносим извинения)\b', re.I)
POSITIVE_CATEGORIES = {'Оценка без текста', 'Положительный отзыв', 'Первые впечатления'}
POSITIVE_MISMATCH = 'Положительный шаблон не подходит к низкой оценке, жалобе или вопросу.'


def positive_only(answer):
    return bool(POSITIVE_ONLY.search(answer) and not ADDRESSES_PROBLEM.search(answer))


def allows_positive_reply(review, analysis=None):
    if review.rating < 4:
        return False
    if analysis is None:
        from .reply_policy import analyze_customer_message
        analysis = analyze_customer_message(buyer_message(review), review.rating)
    return (analysis['sentiment'] == 'positive' and not analysis['complaints']
            and not analysis['is_question'] and not analysis['buyer_asks_about_money'])


def matches_review_tone(review, answer, analysis=None):
    return not positive_only(answer) or allows_positive_reply(review, analysis)
