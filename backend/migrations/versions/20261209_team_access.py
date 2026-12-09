"""Record team login devices for commander session control."""

from alembic import op
import sqlalchemy as sa

revision = "20261209_team_access"
down_revision = "20261113_event_rehearsal"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("team_sessions", sa.Column("login_ip", sa.String(45), nullable=True))
    op.add_column("team_sessions", sa.Column("user_agent", sa.String(255), nullable=True))


def downgrade():
    op.drop_column("team_sessions", "user_agent")
    op.drop_column("team_sessions", "login_ip")
