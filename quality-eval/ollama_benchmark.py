"""Opt-in local model benchmark on the checked-in synthetic evaluation corpus.

This measures direct model generation and existing deterministic validators,
not the full application pipeline, real-shop quality or publication eligibility.
No network destination other than loopback is supported. Never downloads models.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from statistics import median
from math import ceil
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request

ROOT = Path(__file__).resolve().parent
ORIGIN = 'http://127.0.0.1:11434'
MAX_RESPONSE = 2 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call(path, body=None, timeout=120):
    if path not in ('/api/tags', '/api/chat'):
        raise ValueError('Unsupported local model operation')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(ORIGIN + path, data=json.dumps(body).encode() if body is not None else None,
                      headers={'Content-Type':'application/json'})
    with opener.open(request, timeout=timeout) as response:
        payload = response.read(MAX_RESPONSE + 1)
    if len(payload) > MAX_RESPONSE:
        raise ValueError('Model response exceeds limit')
    return json.loads(payload)


def cases_for_benchmark(entries, limit):
    # Reuse distinct positive reference cases, not the rejected candidate text.
    result, seen = [], set()
    for entry in entries:
        case = entry['vars']
        if case.get('expected') != 'ALLOW' or case.get('check') not in ('guard','facts'):
            continue
        key = json.dumps([case['product'],case['review'],case.get('sections',{}),case['rating']],
                         ensure_ascii=False, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        result.append((entry['description'],case))
        if len(result) >= limit:
            break
    return result


def messages(case):
    context = {k: case.get(k) for k in ('product','category','brand','rating','marketplace','review','sections','facts')}
    return [
        {'role':'system','content':'Подготовь краткий ответ покупателю на русском. Учти все претензии, '
         'не выдумывай характеристики, совместимость, возврат или гарантию. Используй только подтверждённые '
         'факты. Если сведений недостаточно, скажи об этом. Выведи только текст ответа, без JSON и служебных данных.'},
        {'role':'user','content':json.dumps(context, ensure_ascii=False)},
    ]


def benchmark(entries, model, limit, timeout, evaluate, request=call, include_answers=False):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+', model) or 'cloud' in model.lower():
        raise ValueError('Use an installed local model tag, for example qwen3:4b')
    installed = request('/api/tags', timeout=min(timeout, 10))
    if not any(model in (item.get('name'),item.get('model')) for item in installed.get('models',[])):
        raise ValueError('Requested model is not installed; no download was attempted')
    rows = []
    for name, case in cases_for_benchmark(entries, limit):
        started = time.monotonic()
        row = {'case': name}
        try:
            response = request('/api/chat', {'model':model,'stream':False,'think':False,
                'messages':messages(case),'options':{'temperature':.2,'num_ctx':16384,'num_predict':768}},
                timeout=timeout)
            answer = response.get('message',{}).get('content','').strip()
            if not answer:
                raise ValueError('Empty answer')
            row['seconds'] = round(time.monotonic()-started,3)
            verdict = evaluate({**case,'candidate':answer,'check':'guard'})
            row['validator'] = verdict['status']
            row['issue_count'] = len(verdict.get('issues',[]))
            if include_answers:
                row['synthetic_answer'] = answer
                row['issues'] = verdict.get('issues',[])
        except Exception as error:
            row.update(seconds=round(time.monotonic()-started,3), validator='ERROR', error_type=type(error).__name__)
        rows.append(row)
    times = sorted(row['seconds'] for row in rows if row['validator'] != 'ERROR')
    return {'model':model,'scope':'direct local generation on synthetic cases; not production pipeline',
            'cases':len(rows),'validator_allow':sum(row['validator']=='ALLOW' for row in rows),
            'validator_block':sum(row['validator']=='BLOCK' for row in rows),
            'errors':sum(row['validator']=='ERROR' for row in rows),
            'p50_seconds':round(median(times),3) if times else None,
            'p95_seconds':times[ceil(.95*len(times))-1] if times else None,
            'manual_quality_review_required':True,'results':rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',default='qwen3:4b')
    parser.add_argument('--limit',type=int,default=8)
    parser.add_argument('--timeout',type=int,default=120)
    parser.add_argument('--include-answers',action='store_true')
    parser.add_argument('--isolated-model',action='store_true',help='Confirm a dedicated local Ollama instance is used')
    args=parser.parse_args()
    if not args.isolated_model or not 1<=args.limit<=20 or not 10<=args.timeout<=300:
        parser.error('Use --isolated-model on a dedicated test instance; limit 1–20, timeout 10–300s')
    # App imports can initialize data directories. Point them to disposable
    # storage before loading any application module; ignore the live DB URL.
    with tempfile.TemporaryDirectory(prefix='wb-model-benchmark-') as directory:
        os.environ['WB_DATA_DIR']=directory
        os.environ['DATABASE_URL']=''
        os.environ['WB_ENABLE_REAL_PUBLISH']='0'
        sys.path.insert(0,str(ROOT.parent/'backend'))
        from provider import evaluate
        entries=json.loads((ROOT/'cases.json').read_text(encoding='utf-8'))
        print(json.dumps(benchmark(entries,args.model,args.limit,args.timeout,evaluate,
                                   include_answers=args.include_answers),ensure_ascii=True,indent=2))


if __name__ == '__main__':
    main()
