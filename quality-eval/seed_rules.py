"""Seed only the isolated disposable browser-smoke database."""
import os
from pathlib import Path

def main():
    if (os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('WB_BROWSER_SMOKE_ISOLATED') != '1'
            or os.environ.get('WB_ENABLE_REAL_PUBLISH') != '0'
            or os.environ.get('DATABASE_URL','').strip()
            or not os.environ.get('WB_DATA_DIR')):
        raise RuntimeError('Disposable GitHub smoke required')
    root=Path(os.environ['WB_DATA_DIR']).resolve()
    if not root.is_relative_to(Path('/tmp')) or not (root/'database/wb_assistant.db').is_file():
        raise RuntimeError('Unexpected disposable database')
    from app.config import DATABASE,REAL_PUBLISH
    from app.db import Session,Memory,IS_SQLITE
    if not IS_SQLITE or REAL_PUBLISH or DATABASE.resolve()!=root/'database/wb_assistant.db':
        raise RuntimeError('Unexpected database configuration')
    with Session() as db:
        db.add_all([Memory(id=f'smoke-rule-{i:03d}',text=f'Синтетический пример правила {i:03d}',
            kind='REVIEW_RULE',scope='global',enabled=True) for i in range(85)])
        db.commit()

if __name__=='__main__':
    main()
