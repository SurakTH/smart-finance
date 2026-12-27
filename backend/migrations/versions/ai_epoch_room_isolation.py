"""Exclude private room draft/preference tables from workspace-wide ai_epoch invalidation.

Ledger, account, budget, goal, recurring, provider, AI settings, and membership
changes continue advancing workspaces.ai_epoch so financial evidence stays exact,
while private ChatAction drafts in Room B no longer abort in-flight jobs in Room A.
"""
from alembic import op

revision = 'ai_epoch_room_isolation'
down_revision = 'harness_profile'
branch_labels = None
depends_on = None

ROOM_LOCAL_TABLES = ('chat_actions', 'chat_preferences')


def upgrade():
    dialect = op.get_bind().dialect.name
    if dialect == 'postgresql':
        for table in ROOM_LOCAL_TABLES:
            op.execute(f'DROP TRIGGER IF EXISTS sf_ai_epoch ON {table}')
    else:
        for table in ROOM_LOCAL_TABLES:
            for action in ('INSERT', 'UPDATE', 'DELETE'):
                op.execute(f'DROP TRIGGER IF EXISTS sf_ai_epoch_{table}_{action}')


def downgrade():
    dialect = op.get_bind().dialect.name
    if dialect == 'postgresql':
        for table in ROOM_LOCAL_TABLES:
            op.execute(
                f'CREATE TRIGGER sf_ai_epoch AFTER INSERT OR UPDATE OR DELETE '
                f'ON {table} FOR EACH ROW EXECUTE FUNCTION sf_ai_epoch()'
            )
    else:
        for table in ROOM_LOCAL_TABLES:
            for action in ('INSERT', 'UPDATE', 'DELETE'):
                row = 'OLD' if action == 'DELETE' else 'NEW'
                op.execute(
                    f'CREATE TRIGGER sf_ai_epoch_{table}_{action} AFTER {action} ON {table} '
                    f'BEGIN UPDATE workspaces SET ai_epoch=ai_epoch+1 WHERE id={row}.workspace_id; END'
                )
