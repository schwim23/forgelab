"""Users: everyone in the household gets their own data.

Creates the owner, gives every existing row to them, and only then makes user_id required.
No row is added to or removed from the existing tables.

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

OWNER = 'Mike'
# Tables that gain a plain user_id column. settings and exercise_prefs have it in their primary key.
OWNED = ('plans', 'sessions', 'set_logs', 'run_segments', 'hr_summaries', 'outside_sessions',
         'body_weights', 'coach_reviews', 'device_tokens')
# The phone's own ids only have to be unique for one person.
CLIENT_IDS = ('set_logs', 'run_segments', 'body_weights')


def upgrade() -> None:
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('is_owner', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('disabled_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('users_one_owner', 'users', ['is_owner'], unique=True, postgresql_where=sa.text('is_owner'))
    op.create_table(
        'auth_identities',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('provider', sa.String(16), nullable=False),
        sa.Column('subject', sa.String(255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('provider', 'subject', name='auth_identities_provider_subject'),
    )
    op.create_index('ix_auth_identities_user_id', 'auth_identities', ['user_id'])
    op.create_table(
        'auth_sessions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('device', sa.String(64), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_auth_sessions_user_id', 'auth_sessions', ['user_id'])
    op.create_table(
        'invites',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('name', sa.String(80), nullable=True),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('used_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    )

    owner = op.get_bind().scalar(
        sa.text("insert into users (name, is_owner) values (:name, true) returning id"), {'name': OWNER})

    for table in OWNED + ('settings', 'exercise_prefs'):
        op.add_column(table, sa.Column('user_id', sa.Integer(), nullable=True))
        op.execute(sa.text(f'update {table} set user_id = :owner').bindparams(owner=owner))
        op.alter_column(table, 'user_id', nullable=False)
        op.create_foreign_key(f'{table}_user_id_fkey', table, 'users', ['user_id'], ['id'])
    for table in OWNED:
        op.create_index(f'ix_{table}_user_id', table, ['user_id'])

    # One settings row and one set of favorites and bans each.
    op.drop_constraint('settings_single_row', 'settings', type_='check')
    op.drop_constraint('settings_pkey', 'settings', type_='primary')
    op.drop_column('settings', 'id')
    op.create_primary_key('settings_pkey', 'settings', ['user_id'])
    op.drop_constraint('exercise_prefs_pkey', 'exercise_prefs', type_='primary')
    op.create_primary_key('exercise_prefs_pkey', 'exercise_prefs', ['user_id', 'exercise_id'])

    for table in CLIENT_IDS:
        op.drop_constraint(f'{table}_client_id_key', table, type_='unique')
        op.create_unique_constraint(f'{table}_user_client', table, ['user_id', 'client_id'])


def downgrade() -> None:
    """Back to one person. Refuses while there's more than one, rather than mix their data."""
    if op.get_bind().scalar(sa.text('select count(*) from users')) > 1:
        raise RuntimeError('There is more than one user; their data would be mixed together.')
    for table in CLIENT_IDS:
        op.drop_constraint(f'{table}_user_client', table, type_='unique')
        op.create_unique_constraint(f'{table}_client_id_key', table, ['client_id'])
    op.drop_constraint('exercise_prefs_pkey', 'exercise_prefs', type_='primary')
    op.create_primary_key('exercise_prefs_pkey', 'exercise_prefs', ['exercise_id'])
    op.drop_constraint('settings_pkey', 'settings', type_='primary')
    op.add_column('settings', sa.Column('id', sa.Integer(), server_default='1', nullable=False))
    op.alter_column('settings', 'id', server_default=None)
    op.create_primary_key('settings_pkey', 'settings', ['id'])
    op.create_check_constraint('settings_single_row', 'settings', 'id = 1')
    for table in OWNED:
        op.drop_index(f'ix_{table}_user_id', table)
    for table in OWNED + ('settings', 'exercise_prefs'):
        op.drop_column(table, 'user_id')
    for table in ('invites', 'auth_sessions', 'auth_identities', 'users'):
        op.drop_table(table)
