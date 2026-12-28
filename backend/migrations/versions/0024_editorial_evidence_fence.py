"""Native predicate writer fence, default-off until explicit reviewed opt-in."""
from alembic import op
revision='0024'
down_revision='0023'
branch_labels=None
depends_on=None

def upgrade():
    from app.editorial_evidence_fence import install
    install(op.get_bind())

def downgrade():
    raise RuntimeError('Editorial evidence fence requires explicit reviewed forward recovery')
