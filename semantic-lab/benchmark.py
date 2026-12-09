"""Experimental retrieval on a fixed synthetic corpus; no application import."""
import argparse
import json
import math
import os
import resource
import time
from pathlib import Path

MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
DIM = 384
ROOT = Path(__file__).resolve().parent
SCOPE_FIELDS = ('store','market','sku','rating','group','policy_revision','facts_revision')


def eligible(query, row):
    """The model may rank candidates, not decide eligibility or approve replies."""
    if not query.get('complete') or query.get('question') or query.get('risk') != 'NORMAL':
        return False
    if row.get('verified') is not True or row.get('quarantined') or not row.get('complete') or row.get('risk') != 'NORMAL':
        return False
    a, b = query['scope'], row['scope']
    return all(key in a and key in b and a[key] == b[key] for key in SCOPE_FIELDS)


def dataset():
    data = json.loads((ROOT/'corpus.json').read_text(encoding='utf-8'))
    if data.get('synthetic') is not True:
        raise ValueError('Synthetic corpus required')
    rows, queries = data['rows'], data['queries']
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('Duplicate row IDs')
    for query in queries:
        allowed = {r['id'] for r in rows if eligible(query,r)}
        expected = set(query['expected'])
        if not expected <= allowed or (not expected and allowed):
            raise ValueError('Invalid synthetic fixture: '+query['id'])
    return rows, queries


def normalize(value):
    return ' '.join(value.casefold().replace('ё','е').split())


def model(cache, *, download=False):
    if not download:
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['TRANSFORMERS_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    from fastembed import TextEmbedding
    return TextEmbedding(model_name=MODEL, cache_dir=str(cache), threads=1,
                         local_files_only=not download, enable_cpu_mem_arena=False)


def embeddings(encoder, texts):
    import numpy as np
    vecs = np.asarray(list(encoder.embed(texts,batch_size=4)),dtype=np.float32)
    if vecs.shape != (len(texts),DIM) or not np.isfinite(vecs).all():
        raise ValueError('Invalid embedding size or value')
    norms = np.linalg.norm(vecs,axis=1,keepdims=True)
    if np.any(norms==0):
        raise ValueError('Empty vector')
    return vecs/norms


def ordered(scores):
    return [key for key,score in sorted(scores.items(),key=lambda item:(-item[1],item[0]))]


def metrics(results):
    positive = [row for row in results if row['expected']]
    negative = [row for row in results if not row['expected']]
    return {'positive_cases':len(positive),'empty_cases':len(negative),
        'top1_correct':sum(bool(row['ranked'] and row['ranked'][0] in row['expected']) for row in positive),
        'top3_correct':sum(bool(set(row['ranked'][:3]) & set(row['expected'])) for row in positive),
        'empty_correct':sum(not row['ranked'] for row in negative)}


def verify_pgvector(rows, queries, vectors, query_vectors, expected_scores):
    """Use ONLY the disposable, loopback GitHub service. No app DSN accepted."""
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('WB_SEMANTIC_LAB') != '1':
        raise RuntimeError('pgvector test is restricted to the isolated GitHub job')
    import psycopg
    with psycopg.connect(host='127.0.0.1',port=5432,dbname='wb_semantic_lab',
            user='semantic_lab',password='disposable-semantic-lab',connect_timeout=5) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user")
            if cur.fetchone()!=('wb_semantic_lab','semantic_lab'):
                raise RuntimeError('Unexpected test database')
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute("CREATE TEMP TABLE lab_embeddings (id text PRIMARY KEY, embedding vector(384) NOT NULL)")
            cur.executemany("INSERT INTO lab_embeddings VALUES (%s, %s::vector)",
                [(row['id'],json.dumps(vec.tolist())) for row,vec in zip(rows,vectors)])
            for query,vec,scores in zip(queries,query_vectors,expected_scores):
                allowed=[r['id'] for r in rows if eligible(query,r)]
                cur.execute("SELECT id, 1-(embedding <=> %s::vector) AS score FROM lab_embeddings "
                    "WHERE id=ANY(%s::text[]) ORDER BY score DESC, id",
                    (json.dumps(vec.tolist()),allowed))
                result=cur.fetchall()
                if {key for key,_ in result} != set(scores):
                    raise AssertionError('pgvector candidate scope mismatch: '+query['id'])
                for key,score in result:
                    if not math.isclose(score,scores[key],abs_tol=1e-5):
                        raise AssertionError('pgvector cosine mismatch: '+query['id'])
                if result and result[0][1] < max(scores.values())-1e-5:
                    raise AssertionError('pgvector ranking mismatch: '+query['id'])
        conn.rollback()
    return {'cases':len(queries),'scope_and_cosine_match':True,'storage':'temporary table; rolled back'}


def benchmark(cache, postgres=False):
    from rapidfuzz import fuzz
    rows, queries = dataset()
    start = time.perf_counter()
    encoder = model(cache)
    load_seconds = time.perf_counter()-start
    start = time.perf_counter()
    vectors = embeddings(encoder,[r['text'] for r in rows])
    index_seconds = time.perf_counter()-start
    start = time.perf_counter()
    query_vectors = embeddings(encoder,[q['text'] for q in queries])
    query_seconds = time.perf_counter()-start
    lexical, semantic, expected_scores = [],[],[]
    for query,qvec in zip(queries,query_vectors):
        options=[(row,vec) for row,vec in zip(rows,vectors) if eligible(query,row)]
        lexical_scores={r['id']:fuzz.ratio(normalize(query['text']),normalize(r['text'])) for r,_ in options}
        semantic_scores={r['id']:float(qvec@vec) for r,vec in options}
        expected_scores.append(semantic_scores)
        for group,scores in ((lexical,lexical_scores),(semantic,semantic_scores)):
            ranked=ordered(scores)
            if set(ranked)!={row['id'] for row,_ in options}:
                raise AssertionError('Eligibility changed during ranking')
            group.append({'id':query['id'],'expected':query['expected'],'ranked':ranked})
    pg = verify_pgvector(rows,queries,vectors,query_vectors,expected_scores) if postgres else None
    cache_bytes=sum(p.stat().st_size for p in cache.rglob('*') if p.is_file() and not p.is_symlink())
    report={'synthetic_only':True,'model':MODEL,'dimension':DIM,'documents':len(rows),
        'queries':len(queries),'lexical':metrics(lexical),'semantic':metrics(semantic),
        'model_load_seconds':round(load_seconds,3),'document_embedding_seconds':round(index_seconds,3),
        'query_embedding_seconds':round(query_seconds,3),
        'mean_query_embedding_ms':round(query_seconds*1000/len(queries),2),
        'peak_process_rss_mib':round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1),
        'model_cache_regular_file_bytes':cache_bytes,'pgvector':pg,
        'cases':[{'id':a['id'],'expected':a['expected'],'lexical_top3':a['ranked'][:3],
                  'semantic_top3':b['ranked'][:3]} for a,b in zip(lexical,semantic)]}
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache-dir',type=Path,required=True)
    parser.add_argument('--prepare-model',action='store_true',help='Explicitly download model weights; no text input')
    parser.add_argument('--postgres',action='store_true')
    args=parser.parse_args()
    if args.prepare_model:
        if args.postgres:
            parser.error('Model preparation is separate from the benchmark')
        model(args.cache_dir,download=True)
        print('Model cache prepared')
        return
    print(json.dumps(benchmark(args.cache_dir,args.postgres),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
