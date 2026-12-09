from sqlalchemy import select, func
from app.db import Session, Memory, Product, Review, VerifiedReplyText
from app.local_similarity import similarity, similar_pairs, rank_candidates
from app.verified_reply_library import create_template


def test_similarity_is_advisory_and_preserves_numbers_negations_scope():
    a={'id':'a','text':'При получении товара рекомендуем проверять комплектацию: в наборе должно быть 4 стика. Не обещайте компенсацию.','scope':'global','kind':'REVIEW_RULE'}
    b={'id':'b','text':'При получении товара рекомендуем проверять комплектацию: в наборе должно быть 2 стика. Обещайте компенсацию.','scope':'brand:B','kind':'REVIEW_RULE'}
    assert similarity(a['text'],b['text'])>85
    pair=similar_pairs([a,b])['pairs'][0]
    assert len(pair['warnings'])==3
    assert a['text'].endswith('Не обещайте компенсацию.')
    assert similarity('','')==0


def test_rank_only_reorders_existing_candidates_using_complete_source_message():
    with Session() as db:
        db.add(Product(id='p',name='Ароматизатор'))
        db.flush()
        target=Review(id='target',wb_review_id='target',product_id='p',rating=2,text='Не хватает стиков',
            sections={'supplement':'Упаковка вскрыта и заклеена скотчем.'})
        near=Review(id='near',wb_review_id='near',product_id='p',rating=2,text='Не хватает стиков',
            sections={'supplement':'Упаковка вскрыта и заклеена скотчем.'})
        other=Review(id='other',wb_review_id='other',product_id='p',rating=2,text='Не хватает стиков',
            sections={'supplement':'Запах не понравился.'})
        db.add_all([target,near,other]);db.flush()
        items=[{'source':'other','answer':'первый','verdict':{'passed':True}},
               {'source':'near','answer':'второй','verdict':{'passed':False}}]
        result=rank_candidates(db,target,items)
        assert [x['source'] for x in result]==['near','other']
        assert result[0] is items[1] and result[0]['verdict']['passed'] is False
        assert items[0]['source']=='other'


def test_reports_are_owner_only_and_read_only(client):
    with Session() as db:
        db.add_all([Memory(id='a',kind='REVIEW_RULE',scope='global',
            text='Перед отправкой ответа обязательно проверяйте артикул и характеристики товара.'),
            Memory(id='b',kind='REVIEW_RULE',scope='global',
            text='Перед отправкой ответа обязательно проверяйте артикул и все характеристики товара.')])
        create_template(db,'Здравствуйте! Спасибо за Ваш отзыв. Желаем Вам хорошего дня!', '', 'Положительный отзыв')
        create_template(db,'Здравствуйте! Спасибо за Ваш отзыв. Желаем Вам отличного дня!', '', 'Положительный отзыв')
        db.commit()
        before=list(db.scalars(select(VerifiedReplyText.id)))
    for kind in ('rules','templates'):
        response=client.get('/review-library/similarity?kind='+kind)
        assert response.status_code==200,response.text
        result=response.json()
        assert result['advisory_only'] is True and result['checked']==result['total']
        assert result['matches']>=1
    with Session() as db:
        assert list(db.scalars(select(VerifiedReplyText.id)))==before
        assert db.scalar(select(func.count()).select_from(Memory))==2
    client.cookies.clear()
    assert client.get('/review-library/similarity?kind=rules').status_code==401
