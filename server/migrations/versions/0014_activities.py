"""Workouts from every app in Apple Health, and more daily numbers beside the first three.

A new, empty table, and more names allowed in `heart_days`. Nothing that was there changes.

Going back deletes the new numbers and activities; the phones still have them.

Revision ID: 0014
Revises: 0013
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None

BEFORE = "metric in ('resting_hr', 'hrv', 'vo2_max')"
AFTER = ("metric in ('resting_hr', 'hrv', 'vo2_max', 'avg_hr', 'max_hr', 'steps', 'active_kcal', "
         "'exercise_min', 'walk_run_mi', 'respiratory_rate', 'weight_lb')")


def upgrade() -> None:
    op.drop_constraint('heart_days_metric', 'heart_days', type_='check')
    op.create_check_constraint('heart_days_metric', 'heart_days', AFTER)
    op.create_table(
        'activities',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('health_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('type', sa.String(length=40), nullable=False),
        sa.Column('source', sa.String(length=80), nullable=False),
        sa.Column('own', sa.Boolean(), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('seconds', sa.Integer(), nullable=False),
        sa.Column('distance_mi', sa.Float(), nullable=True),
        sa.Column('kcal', sa.Float(), nullable=True),
        sa.Column('avg_hr', sa.Integer(), nullable=True),
        sa.Column('max_hr', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'health_id', name='activities_user_health'),
    )
    op.create_index(op.f('ix_activities_user_id'), 'activities', ['user_id'])
    op.create_index('ix_activities_user_started', 'activities', ['user_id', 'started_at'])


def downgrade() -> None:
    op.drop_table('activities')
    op.execute(f"delete from heart_days where not ({BEFORE})")
    op.drop_constraint('heart_days_metric', 'heart_days', type_='check')
    op.create_check_constraint('heart_days_metric', 'heart_days', BEFORE)
