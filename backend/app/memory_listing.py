"""Read all rules and their display metadata in one portable SQL query."""
from sqlalchemy import select, literal
from .db import Memory, Setting, public


def list_rules(db):
    query = select(Memory, Setting.value).outerjoin(
        Setting, Setting.key == literal('memory-meta:') + Memory.id
    ).order_by(Memory.id)
    return [{**public(rule), **(meta if isinstance(meta, dict) else {})}
            for rule, meta in db.execute(query)]
