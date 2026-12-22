"""Remember the research goal and the selected scientific records on each project."""

import sqlalchemy as sa
from alembic import op

revision = "b20_study_0001"
down_revision = "b20_integrated_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("study_preferences", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "study_preferences")
