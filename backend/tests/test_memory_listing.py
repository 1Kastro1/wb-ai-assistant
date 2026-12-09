from sqlalchemy import event
from app.db import Session, Memory, set_setting
from app.memory_listing import list_rules


def test_metadata_join_reads_all_rules_in_one_statement_and_keeps_history(client):
    with Session() as db:
        db.add_all([Memory(id=f'list-rule-{i:03d}',text=f'Синтетическое правило {i}',kind='REVIEW_RULE',
            scope='global',enabled=i!=1) for i in range(75)])
        set_setting(db,'memory-meta:list-rule-001',{'created_by_name':'Test owner','duplicate_of':'list-rule-000'})
        set_setting(db,'memory-meta:orphan',{'created_by_name':'Unused'})
        set_setting(db,'memory-meta:list-rule-002',None)
        db.commit()
        statements=[]
        connection=db.connection()
        def count(conn,cursor,statement,parameters,context,executemany):
            statements.append(statement)
        event.listen(connection,'before_cursor_execute',count)
        try:
            rows=list_rules(db)
        finally:
            event.remove(connection,'before_cursor_execute',count)
        assert len(statements)==1
        assert len(rows)==75
        assert rows[1]['id']=='list-rule-001' and rows[1]['enabled'] is False
        assert rows[1]['duplicate_of']=='list-rule-000' and rows[1]['created_by_name']=='Test owner'
        assert rows[2]['text']=='Синтетическое правило 2'
        assert not any(row['id']=='orphan' for row in rows)
    response=client.get('/memory')
    assert response.status_code==200 and response.json()==rows
