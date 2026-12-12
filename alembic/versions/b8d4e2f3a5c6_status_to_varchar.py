"""Keep submissions.status as text for the current application states.

SQLite stores this field as VARCHAR directly, so no schema change is needed.

Revision ID: b8d4e2f3a5c6
Revises: a7c3d9e1f2b4
"""
from typing import Sequence, Union

revision: str = "b8d4e2f3a5c6"
down_revision: Union[str, Sequence[str], None] = "a7c3d9e1f2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    # Not reversible: the current status names don't fit the old enum.
    pass
