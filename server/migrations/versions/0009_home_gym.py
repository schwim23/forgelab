"""The home gym becomes a saved equipment profile, `home`, instead of something the code knows.

Profiles belong to the household, so everyone in it can train with this one. It's what the owner's
settings already point at.

Revision ID: 0009
Revises: 0008
"""
import json

from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

# The owner's gym, which lived in exercises.yaml and in the planner's defaults until now.
HOME = {
    'gear': ['Landice L890 treadmill', 'PowerBlock dumbbells, 5 to 70 lb per hand',
             'Inspire FT2 functional trainer and Smith machine, with lat bar',
             'Flat bench', 'Adjustable bench', 'Peloton bike'],
    # The weights the handles make: 2.5 lb steps to 50, then the 50-70 kit, which has no 52.5 or 62.5.
    'dumbbells': {'min_lb': 5, 'max_lb': 70, 'step_lb': 2.5,
                  'steps_lb': [5, 7.5, 10, 12.5, 15, 17.5, 20, 22.5, 25, 27.5, 30, 32.5, 35, 37.5, 40, 42.5, 45,
                               47.5, 50, 55, 57.5, 60, 65, 67.5, 70]},
    'cable': True, 'smith': True, 'treadmill': True, 'bike': True, 'bench': 'adjustable', 'bands': False,
}


def upgrade() -> None:
    save_the_home_gym(op.get_bind())


def save_the_home_gym(conn) -> None:
    conn.execute(sa.text("insert into equipment_profiles (id, name, items) values ('home', 'Home', cast(:items as jsonb)) "
                         "on conflict (id) do nothing"), {'items': json.dumps(HOME)})


def downgrade() -> None:
    op.execute("delete from equipment_profiles where id = 'home'")
