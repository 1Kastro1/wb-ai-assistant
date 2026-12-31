from datetime import datetime, timezone

import pytest

from app.db import Session, Product, Setting
from app.learned_reply_templates import edited_candidate
from app.owner_observed_cases import reply, issues
from app.services import review_verified_facts, assess_reply
from test_owner_observed_cases import CASES
from test_scoped_review_templates import URL, COMPLAINT_CATEGORY, review


@pytest.mark.parametrize("index,alias", [
    (0, "Резко пахнет как кислотой!"),
    (1, "Плохо очищает"),
    (2, "Удаляет только свежий жир"),
    (4, "Запах держится неделю, слишком дорого"),
])
def test_owner_text_full_route(client, index, alias):
    case, pid, title, complaint, _ = CASES[index]
    article = 'G-50' if index == 4 else 'SYNTH-123'
    brand = 'EIKOSHA' if index == 4 else 'TEST'
    source = 'https://www.airspencer.com/products/other/?id=1470' if index == 4 else 'https://example.test/test'
    # Fixture for the evidence path only. No production recipe.
    instruction = ('Боковые колпачки позволяют включать и выключать аромат (ON/OFF).' if index == 4
                   else 'Способ применения: Протрите поверхность влажной тканью.')
    with Session() as db:
        item=Product(id=pid,marketplace='wb',name=title,brand=brand,part_number=article,
            category='Ароматизаторы' if index==4 else 'Очистители универсальные',
            facts=[dict(text=instruction,kind='instruction',source=source,source_type='manufacturer',
                        manufacturer_article=article,verification_status='VERIFIED',product_id=pid,
                        verified_at=datetime.now(timezone.utc).isoformat())])
        db.add(item)
        db.add(Setting(key='official_domain:'+pid,value=source.split('/')[2]))
        db.commit()
        r=review(item,complaint)
        facts=review_verified_facts(db,r,item,[])
        answer=reply(r,item,facts)
        assert not issues(r,item,facts,answer)
        if index==4:assert 'колпачки' in answer
    payload=dict(text=answer,brand=brand,category=COMPLAINT_CATEGORY,complaint=complaint,
                 product_id=pid,product_marketplace='wb')
    result=client.post(URL,json=payload)
    assert result.status_code==201,result.text
    modified=client.post(URL,json={**payload,'text':answer+' Оставьте на 25 минут.'})
    assert modified.status_code==422
    with Session() as db:
        p=db.get(Product,pid)
        r=review(p,alias)
        facts=review_verified_facts(db,r,p,[])
        def assess(body):
            return assess_reply(r,p,body,verified_facts=facts)
        assert assess(answer)['passed'],assess(answer)['issues']
        assert edited_candidate(db,r,p,[],facts,assess)==answer
        other=Product(id='other',name=title,brand=brand,part_number='OTHER',marketplace='wb',
                      category=p.category,facts=[])
        assert not edited_candidate(db,review(other,alias),other,[],[],assess)
        r.text='Не могу сказать, что '+alias
        assert not edited_candidate(db,r,p,[],facts,assess)
        r.text=alias
        if index in (1,2,4):
            p.facts=[]
            assert not edited_candidate(db,r,p,[],[],assess)
