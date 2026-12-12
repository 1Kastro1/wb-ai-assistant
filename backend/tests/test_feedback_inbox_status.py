from app.db import Session, set_setting


def test_inboxes_receive_independent_generation_and_publication_settings(client):
    with Session() as db:
        set_setting(db, 'automation_schedule', {
            'enabled': True, 'drafts_enabled': False,
            'question_drafts_enabled': True, 'question_drafts_hours': 4,
            'publication_reviews': False, 'publication_low_ratings': False,
            'publication_questions': True, 'min_quality': 96,
        })
        db.commit()
    status = client.get('/auto-replies/status').json()
    assert status['account_id'] == client.get('/stores').json()['active']
    assert status['enabled'] is False
    assert status['questions']['enabled'] is True
    assert status['questions']['interval_hours'] == 4
    assert status['questions']['next_run_at'] is not None
    assert status['publication_scope'] == {'reviews': False, 'questions': True}
    assert client.get('/settings/schedule').json()['min_quality'] == 96
