"""Sign in with Apple is the only way in.

The device tokens made by hand on the server stop working: they're deleted with their table, and so are
the codes for signing in by phone and any phone or Google sign-ins. Sessions from Sign in with Apple stay.
Invites can now be for the owner, which is how a new server gets its first sign-in.

Going back makes the tables again, empty.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table('device_tokens')
    op.drop_table('phone_codes')
    op.execute("delete from auth_identities where provider in ('phone', 'google')")
    op.add_column('invites', sa.Column('for_owner', sa.Boolean(), server_default='false', nullable=False))


def downgrade() -> None:
    op.execute('delete from invites where for_owner')  # the old code would take it for a new member's
    op.drop_column('invites', 'for_owner')
    op.create_table(
        'phone_codes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('phone', sa.String(16), nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('salt', sa.String(32), nullable=False),
        sa.Column('code_hash', sa.String(64), nullable=False),
        sa.Column('tries', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_phone_codes_phone', 'phone_codes', ['phone'])
    op.create_table(
        'device_tokens',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', name='device_tokens_user_id_fkey'), nullable=False),
        sa.Column('name', sa.String(64), nullable=False, unique=True),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_device_tokens_user_id', 'device_tokens', ['user_id'])
