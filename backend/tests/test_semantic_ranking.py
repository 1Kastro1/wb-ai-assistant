from app import semantic_ranking as rank


def test_disabled_and_missing_cache_keep_lexical_order(monkeypatch, tmp_path):
    items = [{'source':'a'}, {'source':'b'}]
    monkeypatch.delenv('WB_SEMANTIC_RANKING', raising=False)
    monkeypatch.setenv('WB_SEMANTIC_CACHE', str(tmp_path))
    assert rank.rerank('target', items, {'a':'a','b':'b'}) is items
    monkeypatch.setenv('WB_SEMANTIC_RANKING', '1')
    monkeypatch.setenv('WB_SEMANTIC_CACHE', str(tmp_path/'absent'))
    assert rank.rerank('target', items, {'a':'a','b':'b'}) is items


def test_ranking_only_reorders_and_failure_preserves_lexical(monkeypatch, tmp_path):
    monkeypatch.setenv('WB_SEMANTIC_RANKING','1')
    monkeypatch.setenv('WB_SEMANTIC_CACHE',str(tmp_path))
    a, b = [1.,0.]+[0.]*382, [0.,1.]+[0.]*382
    class Encoder:
        def embed(self, texts, batch_size):
            assert texts == ['target','first','second']
            return [b,a,b]
    monkeypatch.setattr(rank, '_load_encoder', lambda _: Encoder())
    items = [{'source':'a','verdict':{'passed':False}}, {'source':'b'}]
    source = {'a':'first','b':'second'}
    result = rank.rerank('target',items,source)
    assert result == [items[1],items[0]]
    assert result[1] is items[0] and not items[0]['verdict']['passed']
    assert rank.rerank('target',items,{'a':'first'}) is items
    def unavailable(_):
        raise RuntimeError('unavailable')
    monkeypatch.setattr(rank,'_load_encoder',unavailable)
    assert rank.rerank('target',items,source) is items
    assert rank._lock.acquire(blocking=False)
    try:
        assert rank.rerank('target',items,source) is items
    finally:
        rank._lock.release()


def test_invalid_vectors_and_large_bucket_keep_order(monkeypatch,tmp_path):
    monkeypatch.setenv('WB_SEMANTIC_RANKING','1')
    monkeypatch.setenv('WB_SEMANTIC_CACHE',str(tmp_path))
    class Encoder:
        def embed(self,*args,**kwargs):
            return [[float('nan')]*384]*3
    monkeypatch.setattr(rank,'_load_encoder',lambda _:Encoder())
    items=[{'source':'a'},{'source':'b'}]
    assert rank.rerank('target',items,{'a':'first','b':'second'}) is items
    items=[{'source':str(i)} for i in range(33)]
    assert rank.rerank('target',items,{str(i):str(i) for i in range(33)}) is items
