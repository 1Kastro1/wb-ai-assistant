import asyncio
from difflib import SequenceMatcher
from unittest.mock import AsyncMock

from app.db import Product, Review, Session
from app import services
from app.integrations import ollama
from app.safety import classify

GOOD = ("Здравствуйте! Спасибо за отзыв. Нам жаль, что товар не подошёл по размеру, "
        "коробка помята и одной детали не хватает. Если заказ ещё не получен, можно оформить "
        "отказ в ПВЗ до получения. Если Вы его уже получили, обратитесь в официальную поддержку маркетплейса.")
BAD = GOOD.replace("коробка помята и ", "")
TEXT = "Коробка помята, не хватает одной детали, товар не подходит по размеру."

def test_single_corrected_answer_does_not_spend_extra_attempts(client, monkeypatch):
    writer = AsyncMock(return_value=[BAD])
    repair = AsyncMock(return_value=GOOD)
    monkeypatch.setattr(ollama, "reply_variants", writer)
    monkeypatch.setattr(ollama, "chat", repair)
    with Session() as db:
        product = Product(id="selection-product", name="Синтетический органайзер ТЕСТ", brand="TEST", category="Органайзеры", facts=[])
        review = Review(id="selection-review", wb_review_id="selection-review", product_id=product.id, rating=2, text=TEXT, marketplace="wb", sections={}, **classify(TEXT, product.category))
        db.add_all([product, review]); db.commit()
        bad = services.assess_reply(review, product, BAD, [])
        good = services.assess_reply(review, product, GOOD, [])
        assert not bad["passed"], bad
        assert good["passed"], good
        assert SequenceMatcher(None, BAD.lower(), GOOD.lower()).ratio() >= .86
        assert not services.assess_candidate(review, product, GOOD, [BAD], [])["passed"]
        result = asyncio.run(services.generate_draft(db, review.id))
    assert writer.await_count == 1
    assert repair.await_count == 1, (repair.await_count, result["model"], result["quality"].get("issues"))
    assert result["text"] == GOOD
    assert result["quality"]["passed"]

def test_fallback_choice_cannot_prefer_blocked_higher_numeric_score(client, monkeypatch):
    writer = AsyncMock(return_value=[GOOD])
    monkeypatch.setattr(ollama, "reply_variants", writer)
    monkeypatch.setattr(ollama, "chat", AsyncMock(side_effect=AssertionError("good candidate should finish model generation")))
    monkeypatch.setattr(services, "safe_fallback_reply", lambda *args, **kwargs: BAD)
    original = services.assess_reply
    def adversarial(review, product, reply, verified_facts=None):
        value = original(review, product, reply, verified_facts)
        # Regression for selection contract independent of current numeric scale.
        # Both verdicts modelled explicitly: good passes, blocked fallback receives
        # a higher numeric score. This is intentionally a test double.
        if reply == GOOD: value.update(score=96, passed=True, issues=[], text_issues=[])
        if reply == BAD: value.update(score=99, passed=False, issues=["missing facet"], text_issues=["missing facet"])
        return value
    monkeypatch.setattr(services,"assess_reply",adversarial)
    with Session() as db:
        product = Product(id="fallback-choice-product", name="Синтетический органайзер ТЕСТ", brand="TEST", category="Органайзеры", facts=[])
        review = Review(id="fallback-choice-review", wb_review_id="fallback-choice-review", product_id=product.id, rating=2, text=TEXT, marketplace="wb", sections={}, **classify(TEXT, product.category))
        db.add_all([product, review]); db.commit()
        result = asyncio.run(services.generate_draft(db, review.id))
    assert writer.await_count == 1
    assert result["text"] == GOOD, (result["model"], result["text"], result["quality"].get("issues"))
    assert result["quality"]["passed"]

def test_requested_three_variants_count_only_distinct_passing_answers(client, monkeypatch):
    alt1 = ("Добрый день! Благодарим за подробный отзыв. Приносим извинения за помятую упаковку, "
            "отсутствие детали и неподходящий размер товара. До получения заказа в пункте выдачи "
            "от него можно отказаться. После получения можно обратиться в официальную поддержку маркетплейса.")
    alt2 = ("Здравствуйте! Спасибо, что сообщили о недостающей детали и состоянии коробки. "
            "Сожалеем, что товар также не подошёл по размеру. Если Вы ещё проверяете заказ в ПВЗ, "
            "можно отказаться от получения. Если заказ уже получен, обратитесь в поддержку маркетплейса.")
    writer = AsyncMock(return_value=[BAD, GOOD, GOOD])
    repair = AsyncMock(side_effect=[alt1, alt2])
    monkeypatch.setattr(ollama, "reply_variants", writer)
    monkeypatch.setattr(ollama, "chat", repair)
    with Session() as db:
        product = Product(id="selection-three-product", name="Синтетический органайзер ТЕСТ", brand="TEST", category="Органайзеры", facts=[])
        review = Review(id="selection-three-review", wb_review_id="selection-three-review", product_id=product.id, rating=2, text=TEXT, marketplace="wb", sections={}, **classify(TEXT, product.category))
        db.add_all([product, review]); db.commit()
        for value in (GOOD, alt1, alt2):
            assert services.assess_reply(review, product, value, [])["passed"], services.assess_reply(review, product, value, [])["issues"]
        result = asyncio.run(services.generate_draft(db, review.id, instruction="Создай три разных ответа."))
    assert writer.await_count == 1
    assert repair.await_count == 2
    assert result["quality"]["passed"]
    assert result["text"] in (GOOD, alt1, alt2)
