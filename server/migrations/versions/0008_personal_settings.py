"""What the app used to assume about its one person becomes settings each person has.

The owner gets the values the code had built in, so nothing changes for them. Everyone else
starts from the general defaults, with no goals picked yet.

Revision ID: 0008
Revises: 0007
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

# The owner's numbers, which lived in the code and in docs/DESIGN.md until now.
PACE_ZONES = {'walk': [3.5, 3.5], 'easy': [6.0, 7.0], 'moderate': [7.2, 7.6], 'hard': [8.3, 8.8],
              'sprint': [10.0, 11.0]}
REST_WEEKDAY = 6
OWNER = {
    'goals': json.dumps(['strength', 'calorie_burn']),
    'program': json.dumps({
        'name': '12 weeks to March', 'starts': '2026-12-21', 'ends': '2027-03-14',
        'notes': 'Get stronger and drop 10 to 15 lb, with one Alpha Fit class a week and 3 to 5 sessions '
                 'in total. Three 4-week phases, each ending with a lighter week.'}),
    'weekday_minutes': 45, 'weekend_minutes': 60, 'incline_pct': 8,
    'full_body_class': 'Alpha Fit', 'cardio_class': 'Peloton',
}


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())
    for column in (
        sa.Column('goals', json_type, server_default='[]', nullable=False),
        sa.Column('program', json_type, nullable=True),
        sa.Column('weekday_minutes', sa.Integer(), server_default='45', nullable=False),
        sa.Column('weekend_minutes', sa.Integer(), server_default='45', nullable=False),
        sa.Column('incline_pct', sa.Integer(), server_default='4', nullable=False),
        sa.Column('full_body_class', sa.String(40), server_default='Group class', nullable=False),
        sa.Column('cardio_class', sa.String(40), server_default='Cardio', nullable=False),
        sa.Column('equipment_profile', sa.String(40), server_default='home', nullable=False),
    ):
        op.add_column('settings', column)
    keep_the_owners_settings(op.get_bind())


def keep_the_owners_settings(conn) -> None:
    zones = json.dumps(PACE_ZONES)
    # The settings row was made the first time it was needed, so it may not be there yet.
    conn.execute(sa.text(
        "insert into settings (user_id, pace_zones, rest_weekday, units) "
        "select id, cast(:zones as jsonb), :rest, 'imperial' from users where is_owner "
        "on conflict (user_id) do nothing"), {'zones': zones, 'rest': REST_WEEKDAY})
    # A zone never saved came from the code; the ones that were saved stay as they are.
    conn.execute(sa.text(
        "update settings set pace_zones = cast(:zones as jsonb) || pace_zones, "
        "goals = cast(:goals as jsonb), program = cast(:program as jsonb), "
        "weekday_minutes = :weekday_minutes, weekend_minutes = :weekend_minutes, incline_pct = :incline_pct, "
        "full_body_class = :full_body_class, cardio_class = :cardio_class "
        "where user_id in (select id from users where is_owner)"), {'zones': zones, **OWNER})


def downgrade() -> None:
    for name in ('equipment_profile', 'cardio_class', 'full_body_class', 'incline_pct', 'weekend_minutes',
                 'weekday_minutes', 'program', 'goals'):
        op.drop_column('settings', name)
