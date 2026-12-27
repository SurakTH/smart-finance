"""Add hot-path composite indexes and 32-bit epoch-safe xid comparison in sf_line_same_transaction."""
from alembic import op

revision = 'v032_indexes_and_guards'
down_revision = 'ai_epoch_room_isolation'
branch_labels = None
depends_on = None

INDEXES = (
    ('ix_email_tokens_delivery_next', 'email_tokens', ['delivery', 'next_attempt']),
    ('ix_email_tokens_expires', 'email_tokens', ['expires']),
    ('ix_sessions_expires', 'sessions', ['expires']),
    ('ix_link_codes_ws_user_exp', 'link_codes', ['workspace_id', 'user_id', 'expires']),
    ('ix_link_codes_expires', 'link_codes', ['expires']),
    ('ix_telegram_links_user_ws', 'telegram_links', ['user_id', 'workspace_id']),
    ('ix_telegram_links_ws', 'telegram_links', ['workspace_id']),
    ('ix_memberships_workspace', 'memberships', ['workspace_id']),
    ('ix_ai_usage_ws_month', 'ai_usage', ['workspace_id', 'month']),
    ('ix_jobs_status_created', 'jobs', ['status', 'created_at', 'id']),
    ('ix_proposals_ws_status_created', 'proposals', ['workspace_id', 'status', 'created_at']),
    ('ix_proposals_ws_attachment', 'proposals', ['workspace_id', 'attachment_id']),
    ('ix_goal_movements_ws_goal_created', 'goal_movements', ['workspace_id', 'goal_id', 'created_at', 'id']),
    ('ix_conversations_ws_user_updated', 'conversations', ['workspace_id', 'user_id', 'updated_at']),
    ('ix_entry_revisions_ws_created', 'entry_revisions', ['workspace_id', 'created_at', 'id']),
    ('ix_statement_imports_ws_digest_created', 'statement_imports', ['workspace_id', 'confirmed_digest', 'created_at']),
    ('ix_statement_imports_created', 'statement_imports', ['created_at']),
)


def upgrade():
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols, unique=False)
    if op.get_bind().dialect.name == 'postgresql':
        # Compare entries.xmin (32-bit xid) against the 32-bit xid portion of pg_current_xact_id()
        # so journal guards remain valid past 2^32 cluster transactions.
        op.execute('''
        CREATE OR REPLACE FUNCTION sf_line_same_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE entry_xid xid;
        BEGIN
          SELECT xmin INTO entry_xid FROM entries WHERE id=NEW.entry_id AND workspace_id=NEW.workspace_id;
          IF entry_xid IS DISTINCT FROM (pg_current_xact_id()::xid) THEN
            RAISE EXCEPTION 'Cannot append to a previously posted journal';
          END IF;
          RETURN NEW;
        END $$;
        ''')


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('''
        CREATE OR REPLACE FUNCTION sf_line_same_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE entry_xid text;
        BEGIN
          SELECT xmin::text INTO entry_xid FROM entries WHERE id=NEW.entry_id AND workspace_id=NEW.workspace_id;
          IF entry_xid IS DISTINCT FROM pg_current_xact_id()::text THEN
            RAISE EXCEPTION 'Cannot append to a previously posted journal';
          END IF;
          RETURN NEW;
        END $$;
        ''')
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
