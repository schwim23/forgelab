"""Equipment profiles: notes, and who made each one.

Nothing that was there changes: both are empty on the profiles there already are.

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('equipment_profiles', sa.Column('notes', sa.Text(), nullable=True))
    op.add_column('equipment_profiles', sa.Column('created_by', sa.Integer(), nullable=True))
    op.create_foreign_key('equipment_profiles_created_by_fkey', 'equipment_profiles', 'users', ['created_by'], ['id'],
                          ondelete='SET NULL')


def downgrade() -> None:
    op.drop_column('equipment_profiles', 'created_by')
    op.drop_column('equipment_profiles', 'notes')
