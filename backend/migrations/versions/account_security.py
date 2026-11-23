"""Add authenticator enrollment and session metadata."""
from alembic import op
import sqlalchemy as sa

revision = 'account_security'
down_revision = 'receipt_readings'


def upgrade():
    op.add_column('sessions', sa.Column('created_at', sa.BigInteger(), nullable=True))
    op.add_column('sessions', sa.Column('user_agent', sa.String(length=250), nullable=True))
    op.create_index('ix_sessions_user_id', 'sessions', ['user_id'])
    op.create_table(
        'two_factors',
        sa.Column('user_id', sa.String(length=36), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('encrypted_secret', sa.Text(), nullable=False),
        sa.Column('pending_session', sa.String(length=64), nullable=True),
        sa.Column('pending_until', sa.BigInteger(), nullable=True),
        sa.Column('enabled_at', sa.BigInteger(), nullable=True),
        sa.Column('last_counter', sa.BigInteger(), nullable=True),
        sa.Column('recovery_codes', sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table('two_factors')
    op.drop_index('ix_sessions_user_id', table_name='sessions')
    op.drop_column('sessions', 'user_agent')
    op.drop_column('sessions', 'created_at')
