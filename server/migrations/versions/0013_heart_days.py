"""Heart data from Apple Health: a number a day for resting heart rate, HRV and VO2 max.

A new, empty table. Nothing that was there changes.

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'heart_days',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('metric', sa.String(length=16), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('value', sa.Float(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.CheckConstraint("metric in ('resting_hr', 'hrv', 'vo2_max')", name='heart_days_metric'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'metric', 'date', name='heart_days_user_metric_date'),
    )
    op.create_index(op.f('ix_heart_days_user_id'), 'heart_days', ['user_id'])


def downgrade() -> None:
    op.drop_table('heart_days')
