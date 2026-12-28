"""Default-off editorial receipts and read-only indexed action membership."""
from alembic import op
import sqlalchemy as sa

revision='0023'
down_revision='0022'
branch_labels=None
depends_on=None


def upgrade():
    inspector=sa.inspect(op.get_bind())
    if 'editorial_gate_activations' not in inspector.get_table_names():
        op.create_table('editorial_gate_activations',sa.Column('id',sa.String(),primary_key=True),sa.Column('store_id',sa.String(),nullable=False),
            sa.Column('marketplace',sa.String(),nullable=False),sa.Column('owner_id',sa.String(),nullable=False),
            sa.Column('version',sa.String(),nullable=False),sa.Column('release_sha',sa.String(),nullable=False),
            sa.Column('authorized_at',sa.String(),nullable=False),sa.UniqueConstraint('store_id','release_sha'))
    if 'ix_editorial_gate_activations_store_id' not in {i['name'] for i in sa.inspect(op.get_bind()).get_indexes('editorial_gate_activations')}:
        op.create_index('ix_editorial_gate_activations_store_id','editorial_gate_activations',['store_id'])
    if 'editorial_audit_receipts' not in inspector.get_table_names():
        op.create_table('editorial_audit_receipts',
            sa.Column('id',sa.String(),primary_key=True),sa.Column('review_id',sa.String(),nullable=False),
            sa.Column('account_id',sa.String(),nullable=False),sa.Column('marketplace',sa.String(),nullable=False),
            sa.Column('draft_id',sa.String(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False),
            sa.Column('input_key',sa.String(),nullable=False),sa.Column('audit_job_id',sa.String(),nullable=False),
            sa.Column('proof',sa.JSON(),nullable=False),sa.Column('created_at',sa.String(),nullable=False),
            sa.UniqueConstraint('draft_id','revision','input_key'))
    indexes={i['name'] for i in sa.inspect(op.get_bind()).get_indexes('editorial_audit_receipts')}
    if 'ix_editorial_audit_receipts_review_id' not in indexes:
        op.create_index('ix_editorial_audit_receipts_review_id','editorial_audit_receipts',['review_id'])
    if 'ix_editorial_audit_receipts_draft_id' not in indexes:
        op.create_index('ix_editorial_audit_receipts_draft_id','editorial_audit_receipts',['draft_id'])
    # No backfill or write to existing publication/action/draft history.
    from app.editorial_action_index import install_indexes
    install_indexes(op.get_bind())
    from app.editorial_action_index import install_immutability
    install_immutability(op.get_bind())


def downgrade():
    # Never silently discard real receipt evidence or disable the additional gate.
    raise RuntimeError('Editorial audit receipts are immutable; use an explicit reviewed forward recovery')
