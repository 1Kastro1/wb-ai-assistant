"""Opt-in native predicate fence for reusable article-scoped template proofs."""
from alembic import op
revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None

def upgrade():
    from app.scoped_proof_fence import install
    install(op.get_bind())

def downgrade():
    raise RuntimeError('Scoped certificate history requires reviewed forward recovery')
