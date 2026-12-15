from app.db import Product, Review, Session
from app.services import question_intent


def test_question_projection_preserves_totals_and_exact_intent_pagination(client):
    texts = ['Подойдёт ли для ежедневного использования?', 'Как применять товар?',
             'Есть ли гарантия?', 'Как применять средство?', 'Как применять продукт?']
    with Session() as db:
        db.add(Product(id='projection-product', name='Synthetic'))
        db.flush()
        for i, body in enumerate(texts):
            db.add(Review(id=f'projection-{i}', wb_review_id=f'projection-{i}',
                product_id='projection-product', marketplace='wb_question',
                wb_account_id='owner', rating=0, text=body,
                created_at=f'2026-12-01T10:00:0{i}+00:00',
                is_answered=i==0, status='published' if i==0 else 'draft_ready' if i==1 else 'unanswered'))
        db.add(Review(id='projection-other', wb_review_id='projection-other',
            product_id='projection-product', marketplace='wb_question',
            wb_account_id='unrelated', rating=0, text=texts[-1]))
        db.commit()
    kind = question_intent(texts[-1])
    ids = [f'projection-{i}' for i in reversed(range(len(texts))) if question_intent(texts[i])==kind]
    assert len(ids)>=2
    for offset in range(len(ids)+1):
        response = client.get('/questions/page', params={'kind':kind,'offset':offset,'limit':1})
        assert response.status_code==200
        data=response.json()
        assert data['total']==len(ids)
        assert [row['id'] for row in data['items']]==ids[offset:offset+1]
        assert data['has_more']==(offset+1<len(ids))
    stats=client.get('/questions/stats').json()
    assert stats['total']==5
    assert stats['answered']==1 and stats['unanswered']==4 and stats['drafts']==1
    assert stats['types'][kind]==len(ids)
