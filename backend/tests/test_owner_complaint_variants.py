import pytest
from app.complaint_templates import matches_complaint
from app.verified_reply_library import _validated_complaint, EDITS_KEY
from app.learned_reply_templates import edited_candidate
from app.db import Product, Review, Session, set_setting
from app.services import assess_reply


def test_stored_variants():
    for word in ('Не оригинал', 'Подделка', 'подделка!', 'Это подделка'):
        assert matches_complaint(word, 'Не оригинал; Подделка')
        assert matches_complaint(word, _validated_complaint('Не оригинал; Подделка', 'Сомнения в оригинальности'))
    for word in ('Не подделка', 'Это оригинал', 'Если подделка', 'Запах не слабый', 'Слабого запаха нет'):
        assert not matches_complaint(word, 'Не оригинал; Подделка\nНет запаха; Слабый запах')


@pytest.mark.parametrize('market', ['wb','ozon','yandex'])
def test_owner_complaints(client,market):
    items = {
        'weak':dict(complaint='Нет запаха; Слабый запах',category='Слабый аромат',
                    text='Здравствуйте! Меловые ароматизаторы отдают аромат постепенно. Чтобы запах ощущался лучше, закрепите ароматизатор на дефлекторе.'),
        'origin':dict(complaint='Не оригинал; Подделка',category='Сомнения в оригинальности',
                      text='Здравствуйте! Наша компания является официальным дистрибьютором Eikosha. Для проверки оригинальности сверьте маркировку.')}
    for i in items.values(): i.update(brand='EIKOSHA',manual=True,created_at=1)
    rules=['В конце каждого ответа на отзыв добавляй подпись «С уважением ГК Юником.»']
    p=Product(name='Меловой ароматизатор A-85',brand='EIKOSHA',category='Ароматизаторы')
    r=Review(marketplace=market,rating=1,risk='NORMAL',manual=False,safety_critical=False)
    facts=[dict(policy='eikosha_distributor',verification_status='VERIFIED',text='Мы являемся официальным дистрибьютором EIKOSHA.')]
    with Session() as db:
        set_setting(db,EDITS_KEY,items)
        db.flush()
        def candidate():
            return edited_candidate(db,r,p,rules,facts,lambda text:assess_reply(r,p,text,facts))
        for r.text in ('Нет запаха','Слабый запах','Не оригинал','Подделка'):
            reply=candidate()
            assert reply and 'Спасибо' in reply and 'жаль' in reply and 'ГК Юником' in reply
            assert assess_reply(r,p,reply,facts)['score']>=96
            assert ('совместимом держателе' in reply)==('запах' in r.text)
        facts.clear()
        assert not candidate()
        r.text='Нет запаха'
        p.name='Сменный стержень GIGA'
        assert not candidate()
        assert 'совместимом' not in items['weak']['text']
