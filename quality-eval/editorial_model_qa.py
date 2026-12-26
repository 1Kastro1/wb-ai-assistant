"""Actual Qwen free-form editorial proposal; dedicated loopback only, no saves/sends."""
import argparse,asyncio,json,os,sys,tempfile,time
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parents[1]
RULES=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
       'На продуктовую жалобу отвечай по конкретному товару, используй подтверждённую инструкцию при наличии. Не придумывай причину или обещание.',
       'Если подтверждённой рекомендации нет, предложи написать продавцу в чате и уточнить конкретный недостающий факт. Не отправляй в поддержку площадки без случая доставки или получения.',
       'Поблагодари один раз, не переписывай весь отзыв. Учитывай все названные замечания и достоинства. Не обещай замену, возврат или компенсацию.']
FACT={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED','source':'https://example.invalid/instruction','manufacturer_article':'T-1','text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
IRRELEVANT={'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':'Корпус серого цвета. Внешний вид проверяется при получении.'}
CASES={'lid-fact':('Крышка закрывается только с третьей попытки.',1,[FACT,IRRELEVANT]),
       'lid-chat':('Крышка закрывается только с третьей попытки.',1,[IRRELEVANT]),
       'praise':('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,[IRRELEVANT])}
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint',required=True)
    parser.add_argument('--isolated-model',action='store_true',required=True)
    parser.add_argument('--cases',nargs='+',choices=list(CASES),default=list(CASES))
    parser.add_argument('--fixture-only',action='store_true')
    parser.add_argument('--action-cards',action='store_true',help='Model chooses/declines reviewed natural rule-composed action cards, never raw model-authored text')
    parser.add_argument('--repair-log',type=Path,help='Prior synthetic QA JSON lines; one targeted repair per case')
    args=parser.parse_args()
    if args.action_cards and args.repair_log:
        parser.error('Action cards and free-text repair are mutually exclusive')
    if args.repair_log and args.fixture_only:
        parser.error('Choose fixture-only or repair, not both')
    args.repair_rows={}
    if args.repair_log:
        for line in args.repair_log.read_text(encoding='utf-8').splitlines():
            try: row=json.loads(line)
            except ValueError: continue
            if row.get('phase')=='candidate' and row.get('case') in CASES and isinstance(row.get('answer'),str):
                args.repair_rows[row['case']]=row['answer']
        if any(cid not in args.repair_rows for cid in args.cases):
            parser.error('Missing prior synthetic case candidate')
    e=urlsplit(args.endpoint)
    if e.scheme!='http' or e.hostname!='127.0.0.1' or not e.port or e.username or e.password or e.path not in ('','/') or e.query or e.fragment:
        parser.error('Only dedicated loopback endpoint')
    with tempfile.TemporaryDirectory(prefix='wb-editorial-qa-') as tmp:
        os.environ.update(WB_DATA_DIR=tmp,DATABASE_URL='',WB_ENABLE_REAL_PUBLISH='0',OLLAMA_MODEL='qwen2.5:3b',OLLAMA_SUPERVISOR_MODEL='')
        os.environ.pop('WB_CONTAINER',None)
        from cryptography.fernet import Fernet
        key=Path(tmp)/'synthetic.key';key.write_bytes(Fernet.generate_key());os.environ['WB_SECRET_KEY_FILE']=str(key)
        sys.path.insert(0,str(ROOT/'backend'))
        return asyncio.run(run(args))
async def run(args):
    from types import SimpleNamespace
    from app.db import Base,engine,Session,set_setting
    from app import services
    from app.security import guard
    from app.safety import classify
    from app.review_editorial import isolated_experiment,prepare_candidate,generate_candidate,editorial_issues
    from app import review_action_cards as cards
    from app.owner_reply_policy import enforce_owner_rules,apply_signature,local_issues
    from app.rule_execution import complete_verdict,select_rules
    from app.owner_reply_policy import semantic_rules
    from app.rule_check_plan import prepare as prepare_rule_check
    from app.review_context import context_current
    assert engine.url.get_backend_name()=='sqlite'
    assert str(engine.url.database).startswith(os.environ['WB_DATA_DIR'])
    Base.metadata.create_all(engine)
    guard.ENDPOINTS={('ollama','health'):('GET',args.endpoint.rstrip('/')+'/api/tags'),
                     ('ollama','chat'):('POST',args.endpoint.rstrip('/')+'/api/chat')}
    original=guard.request
    async def isolated(provider,operation,**kwargs):
        if (provider,operation) not in guard.ENDPOINTS:
            raise ValueError('Outside egress denied')
        return await original(provider,operation,**kwargs)
    guard.request=isolated
    product=SimpleNamespace(id='synthetic-product',name='Синтетический органайзер',category='Тест',brand='TEST',part_number='T-1',facts=[])
    reports=[]
    with Session() as db:
        set_setting(db,'test_mode',True);db.commit()
        with isolated_experiment(db):
            for cid in args.cases:
                text,rating,facts=CASES[cid]
                review=SimpleNamespace(id='synthetic-'+cid,text=text,rating=rating,marketplace='wb' if rating<4 else 'ozon',sections={},**classify(text,'Тест'))
                plan=cards.prepare(review,product,RULES,facts) if args.action_cards else prepare_candidate(review,product,RULES,facts)
                assert plan
                row={'case':cid,'request_tokens':plan['estimated_tokens'],'evidence_ids':plan.get('evidence_ids',[]),'fixture_only':args.fixture_only}
                if args.action_cards:
                    row.update(action_type=plan['action_type'],selection_role='model selects or declines; text composed by reviewed rules',candidates=plan['candidates'])
                if not args.fixture_only:
                    start=time.monotonic()
                    try:
                        prior=args.repair_rows.get(cid)
                        if args.action_cards:
                            answer,choice=await cards.choose(plan,services.ollama.chat,review,product,RULES,facts)
                            row['model_choice']=choice
                            if answer is None:
                                row.update(human_editorial_status='REVIEW_REQUIRED',seconds=round(time.monotonic()-start,2))
                                print(json.dumps(row,ensure_ascii=False),flush=True)
                                reports.append(row)
                                continue
                        elif prior is not None:
                            prior_check=services.assess_reply(review,product,prior,facts)
                            repairs=list(dict.fromkeys([*prior_check['issues'],*editorial_issues(review,product,prior,facts),*local_issues(prior,RULES,review)]))
                            if not repairs:
                                raise ValueError('Previous candidate has no machine-detectable repair issue; human editorial review still needed')
                            row['repair_issues']=repairs
                            answer=await generate_candidate(plan,services.ollama.chat,previous=prior,issues=repairs)
                        else:
                            answer=await generate_candidate(plan,services.ollama.chat)
                        answer=apply_signature(answer,RULES)
                        quality=services.assess_reply(review,product,answer,facts)
                        issues=editorial_issues(review,product,answer,facts)+local_issues(answer,RULES,review)
                        row.update(answer=answer,local_pass=quality['passed'],local_issues=quality['issues'],editorial_issues=issues)
                        print(json.dumps({**row,'phase':'candidate','seconds':round(time.monotonic()-start,2)},ensure_ascii=False),flush=True)
                        if quality['passed'] and not issues:
                            checked,proof=await enforce_owner_rules(answer,review,product,RULES,facts,
                                lambda v:services.assess_reply(review,product,v,facts),
                                check_only=True,require_review_context=True,background_heavy=True,check_seconds=240)
                            _,_,_,groups=prepare_rule_check(review,product,semantic_rules(select_rules(RULES,review,product)[0]),facts,answer,
                                check_only=True,style_rules=RULES,verify_context=True)
                            row['full_rule_proof']=bool(checked==answer and complete_verdict(proof) and context_current(review,answer,proof)
                                and proof.get('verification_method')=='model'
                                and proof.get('semantic_groups')==len(groups) and proof.get('verified_groups')==len(groups))
                            row['proof_groups']=[proof.get('verified_groups',0),len(groups)]
                            row['proof_status']=proof.get('status')
                            row['proof_issues']=proof.get('issues',[])
                        row['human_editorial_status']='REVIEW_REQUIRED'
                    except Exception as error:
                        row.update(error=type(error).__name__,reason=str(error)[:300],human_editorial_status='REVIEW_REQUIRED')
                    row['seconds']=round(time.monotonic()-start,2)
                reports.append(row)
                print(json.dumps(row,ensure_ascii=False),flush=True)
    return 0
if __name__=='__main__':raise SystemExit(main())
