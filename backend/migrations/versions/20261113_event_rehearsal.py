"""Install PostgreSQL outbox notifications and reconcile recorded team progress."""

from alembic import op

revision = "20261113_event_rehearsal"
down_revision = "af1288144f9e"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE team_progress
        SET current_seq = COALESCE((
            SELECT MIN(p.seq)
            FROM team_puzzles AS p
            WHERE p.team_id = team_progress.team_id
              AND NOT EXISTS (
                  SELECT 1 FROM checkpoint_completions AS c
                  WHERE c.team_id = p.team_id AND c.team_puzzle_id = p.id
              )
        ), 6)
        WHERE EXISTS (SELECT 1 FROM team_puzzles AS p WHERE p.team_id = team_progress.team_id)
    """)
    op.execute("UPDATE team_progress SET finished = (current_seq = 6)")
    if op.get_context().dialect.name == "postgresql":
        op.execute("""
            CREATE OR REPLACE FUNCTION p27_notify_outbox()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                PERFORM pg_notify('p27_outbox', NEW.id::text);
                RETURN NEW;
            END;
            $$
        """)
        op.execute("DROP TRIGGER IF EXISTS trg_p27_notify_outbox ON outbox_events")
        op.execute("""
            CREATE TRIGGER trg_p27_notify_outbox
            AFTER INSERT ON outbox_events
            FOR EACH ROW EXECUTE FUNCTION p27_notify_outbox()
        """)


def downgrade():
    if op.get_context().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_p27_notify_outbox ON outbox_events")
        op.execute("DROP FUNCTION IF EXISTS p27_notify_outbox()")
