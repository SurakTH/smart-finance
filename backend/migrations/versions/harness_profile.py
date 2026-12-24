"""Add provider harness_profile for hybrid Standard/Compact agent runtime."""
from alembic import op
import sqlalchemy as sa

revision = 'harness_profile'
down_revision = 'account_security'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('providers', sa.Column('harness_profile', sa.String(16), nullable=False, server_default='auto'))


def downgrade():
    op.drop_column('providers', 'harness_profile')
