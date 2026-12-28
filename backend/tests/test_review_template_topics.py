from app.db import Product, Review, Session, VerifiedReplyContext, VerifiedReplyText, Setting
from app.verified_reply_library import remember, create_template
from sqlalchemy import select

URL='/review-library/templates'


def _seed(db, identifier, message, *, category='', title='Товар', market='wb', rating=3, answer=None, sections=None, source_market=None, product_market=None, brand='TEST'):
    p=Product(id='p'+identifier,name=title,category=category,marketplace=product_market or market,brand=brand)
    r=Review(id=identifier,wb_review_id=identifier,product_id=p.id,text=message,sections=sections or {},rating=rating,marketplace=market)
    db.add(p);db.flush();db.add(r);db.flush()
    return remember(db,'k'+identifier,'exact',answer or 'Здравствуйте! Спасибо за обратную связь. '+identifier,{},source=r.id,marketplace=source_market or market)


def _snapshot(db):
    return ([tuple((r.id,r.text)) for r in db.scalars(select(VerifiedReplyText).order_by(VerifiedReplyText.id))],
            [(r.id,r.template_id,r.context_key,r.verdict,r.source_review_id) for r in db.scalars(select(VerifiedReplyContext).order_by(VerifiedReplyContext.id))],
            [(r.key,r.value) for r in db.scalars(select(Setting).order_by(Setting.key))])


def test_library_topics_are_from_actual_review_not_response_and_never_mutate(client):
    with Session() as db:
        ids={
            'cloth':_seed(db,'cloth','',sections={'comment':'Качество минус'},answer='Здравствуйте! Сверьте комплектность и маркировку.'),
            'cleaner':_seed(db,'cleaner','',title='Очиститель Profoam 3000',sections={'disadvantages':'Очистка плохая'}),
            'part':_seed(db,'part','Не подошёл',category='Автозапчасти',title='Ремень ГРМ'),
            'scent':_seed(db,'scent','Слабый аромат'),
            'blank':_seed(db,'blank','',rating=1),
            'praise':_seed(db,'praise','Всё отлично!',rating=5),
            'mixed':_seed(db,'mixed','Всё отлично, но банка протекла',rating=5),
            'neutral':_seed(db,'neutral','Ещё не пробовал',rating=5),
            'ambig':_seed(db,'ambig','Думал, что не подойдёт, но подошло',rating=5),
            'negated':_seed(db,'negated','Не слабый аромат',rating=5),
            'resolved':_seed(db,'resolved','Проблему решили',rating=3),
            'missing':remember(db,'n','exact','Здравствуйте! Нам жаль, что деталь не подошла.',{},source='missing',marketplace='wb'),
            'resolved_other':_seed(db,'resolvedother','Не подошёл, но проблему решили; упаковка порвана'),
            'resolved_recur':_seed(db,'resolvedrecur','Проблема решена, но товар снова сломался'),
            'previous':_seed(db,'previous','Слабый аромат у прошлого товара, этот отличный',rating=5),
            'toy':_seed(db,'toy','Комплектация полная, товар не подошёл',title='Ремень ГРМ для игрушки',category='Игрушки'),
            'wrong_product_market':_seed(db,'crossproduct','Не подошёл',category='Автозапчасти',market='wb',product_market='ozon'),
            'mismatch':_seed(db,'mismatch','Слабый аромат',source_market='ozon'),
        }
        db.commit();before=_snapshot(db)
    results=client.get(URL,params={'limit':50}).json()
    by_id={x['id']:x for x in results['items']}
    for key,label in [('cloth','Не устроило качество'),('cleaner','Нет результата очистки'),('part','Не подошла запчасть'),('scent','Слабый аромат'),('blank','Причина не определена'),('praise','Положительный отзыв — без жалобы'),('mixed','Смешанный отзыв'),('neutral','Первые впечатления — товар ещё не проверен'),('missing','Причина не определена'),('mismatch','Причина не определена')]:
        assert label in by_id[ids[key]]['topics'], (key,by_id[ids[key]])
    assert by_id[ids['cloth']]['topics']==['Не устроило качество']
    assert 'Протечка' in by_id[ids['mixed']]['topics']
    assert 'Слабый аромат' not in by_id[ids['negated']]['topics']
    assert 'Не подошла запчасть' not in by_id[ids['ambig']]['topics']
    assert 'Покупатель сообщил о решении проблемы' in by_id[ids['resolved']]['topics']
    assert 'Состояние упаковки' in by_id[ids['resolved_other']]['topics']
    assert 'Повреждение товара' in by_id[ids['resolved_recur']]['topics']
    assert 'Слабый аромат' not in by_id[ids['previous']]['topics']
    assert 'Не подошла запчасть' not in by_id[ids['toy']]['topics']
    assert 'Не подошла запчасть' not in by_id[ids['wrong_product_market']]['topics']
    with Session() as db: assert _snapshot(db)==before


def test_topic_search_selection_market_and_sort_before_pagination(client):
    with Session() as db:
        x=_seed(db,'one','Слабый аромат',market='wb')
        y=_seed(db,'two','Слабый аромат',market='ozon')
        z=_seed(db,'zy','Качество минус',market='wb')
        shared='Здравствуйте! Благодарим за подробный отзыв.'
        cross=_seed(db,'crosswb','Качество минус',market='wb',answer=shared)
        assert _seed(db,'crossoz','Слабый аромат',market='ozon',answer=shared)==cross
        manual=create_template(db,'Здравствуйте! Спасибо за сообщение.', '', 'Негативный отзыв')['id']
        db.commit()
    def get(**params):return client.get(URL,params=params).json()
    assert {v['id'] for v in get(q='СЛАБЫЙ АРОМАТ',limit=50)['items']}=={x,y,cross}
    assert [v['id'] for v in get(q='слабый аромат',marketplace='wb')['items']]==[x]
    wb=get(marketplace='wb',limit=50)
    assert next(v for v in wb['items'] if v['id']==cross)['topics']==['Не устроило качество']
    oz=get(marketplace='ozon',limit=50)
    assert next(v for v in oz['items'] if v['id']==cross)['topics']==['Слабый аромат']
    first=get(sort='topic',limit=1); second=get(sort='topic',limit=1,offset=1)
    full=get(sort='topic',limit=50)
    assert first['total']==second['total']==full['total']
    assert first['items']+second['items']==full['items'][:2]
    assert [i['topics'][0].casefold() for i in full['items']]==sorted(i['topics'][0].casefold() for i in full['items'])
    assert manual in {v['id'] for v in get(q='Причина не определена')['items']}
    assert z in {v['id'] for v in get(q='Не устроило качество')['items']}
    assert client.get(URL,params={'sort':'unsupported'}).status_code==422


def test_exact_topic_filter_never_borrows_other_source_market_brand_or_category(client):
    with Session() as db:
        body='Здравствуйте! Благодарим за подробный отзыв. Нет результата.'
        same=_seed(db,'wbpack','Упаковка повреждена',market='wb',brand='WBBrand',answer=body)
        assert _seed(db,'ozresult','Очистка плохая',market='ozon',brand='OzonBrand',answer=body)==same
        assert _seed(db,'wbresult','Очистка плохая',market='wb',brand='OtherBrand',answer=body)==same
        db.commit()
    def get(**params):return client.get(URL,params=params).json()
    assert get(topic='Нет результата очистки',marketplace='wb',brand='WBBrand')['total']==0
    assert get(topic='Нет результата очистки',marketplace='wb',category='Состояние упаковки')['total']==0
    assert get(topic='Нет результата очистки',marketplace='ozon',brand='OzonBrand')['total']==1
    assert get(topic='Нет результата очистки',marketplace='wb',brand='OtherBrand')['total']==1
    assert get(topic='Состояние упаковки',marketplace='wb',brand='WBBrand')['items'][0]['topics']==['Состояние упаковки']
    assert 'Нет результата очистки' not in get(marketplace='wb',brand='WBBrand')['filters']['topics']
    # Existing text search remains distinct; exact topic does not match body.
    assert get(q='Нет результата',marketplace='wb',brand='WBBrand')['total']==1
    assert get(topic='Нет результата',marketplace='wb',brand='WBBrand')['total']==0


def test_ambiguous_prior_items_partial_or_reported_resolution_never_get_false_topic():
    from app.review_template_topics import source_topics, RESOLVED
    cases=['Проблему решили?', 'Проблема решена не была', 'Проблему решили не до конца',
           'Проблема решена лишь частично','Проблему решили на другом товаре',
           'В отзыве написали, что проблему решили', 'Проблема решена, лишь частично',
           'Запах слабый только у другой партии, у этой отличный',
           'Слабый аромат был в старом заказе, здесь хороший']
    for i,message in enumerate(cases):
        review=Review(id=str(i),wb_review_id=str(i),product_id='p',text=message,sections={},rating=3,marketplace='wb')
        topics=source_topics(review)
        assert RESOLVED not in topics and 'Слабый аромат' not in topics, (message,topics)


def test_brand_scope_does_not_use_wrong_market_product_identity(client):
    with Session() as db:
        mismatch=_seed(db,'mismatchbrand','Слабый аромат',market='wb',product_market='ozon',brand='WrongBrand')
        db.commit()
    params={'marketplace':'wb','brand':'WrongBrand'}
    assert client.get(URL,params={**params,'topic':'Слабый аромат'}).json()['total']==0
    assert client.get(URL,params={**params,'topic':'Причина не определена'}).json()['items'][0]['id']==mismatch
