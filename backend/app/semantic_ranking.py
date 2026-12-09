"""Optional offline semantic ranking; never changes candidate eligibility or approval."""
import logging
import math
import os
from pathlib import Path
from threading import Lock

MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
DIM = 384
MAX_CANDIDATES = 32
MAX_TEXT = 2000
_lock = Lock()
_encoder = None
_encoder_path = None
_log = logging.getLogger(__name__)


def _load_encoder(cache):
    global _encoder, _encoder_path
    if _encoder is None or _encoder_path != cache:
        from fastembed import TextEmbedding
        _encoder = TextEmbedding(model_name=MODEL, cache_dir=cache, threads=1,
                                 local_files_only=True, enable_cpu_mem_arena=False)
        _encoder_path = cache
    return _encoder


def _unit(vector):
    values = tuple(float(v) for v in vector)
    if len(values) != DIM or not all(math.isfinite(v) for v in values):
        raise ValueError('Invalid embedding')
    norm = math.sqrt(sum(v*v for v in values))
    if not norm or not math.isfinite(norm):
        raise ValueError('Invalid embedding norm')
    return tuple(v/norm for v in values)


def rerank(target, items, source):
    """Only reorder a bounded, already scoped list. Fall back on any failure."""
    cache = os.getenv('WB_SEMANTIC_CACHE', '')
    if os.getenv('WB_SEMANTIC_RANKING') != '1' or not cache or not target.strip():
        return items
    if len(items) < 2 or len(items) > MAX_CANDIDATES or not Path(cache).is_dir():
        return items
    texts = [source.get(item.get('source'), '') for item in items]
    if not all(text.strip() for text in texts):
        return items
    # Do not make concurrent generation workers wait for the semantic model.
    if not _lock.acquire(blocking=False):
        return items
    try:
        encoder = _load_encoder(cache)
        vectors = [_unit(v) for v in encoder.embed(
            [target[:MAX_TEXT], *(text[:MAX_TEXT] for text in texts)], batch_size=4)]
        if len(vectors) != len(items)+1:
            return items
        scores = [sum(a*b for a,b in zip(vectors[0], vector)) for vector in vectors[1:]]
        return [items[i] for i in sorted(range(len(items)), key=lambda i: -scores[i])]
    except Exception:
        # Never log buyer text, cache paths or exception payloads.
        _log.warning('Optional semantic ranking unavailable; using lexical order')
        return items
    finally:
        _lock.release()
