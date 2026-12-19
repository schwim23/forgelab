"""Sign-in for the MCP server: AI clients, who let them in, and their tokens (as hashes).

Nothing that was there changes. Going back deletes the three tables, which disconnects every AI client.

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def when(name: str, **kw) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **kw)


def upgrade() -> None:
    op.create_table(
        'oauth_clients',
        sa.Column('id', sa.String(64), primary_key=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('redirect_uris', JSONB(), nullable=False),
        when('created_at', server_default=sa.text('now()'), nullable=False),
    )
    op.create_table(
        'oauth_grants',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', name='oauth_grants_user_id_fkey'), nullable=False),
        sa.Column('client_id', sa.String(255), nullable=False),
        sa.Column('client_name', sa.String(80), nullable=False),
        sa.Column('scopes', JSONB(), nullable=False),
        sa.Column('resource', sa.String(255), nullable=False),
        when('created_at', server_default=sa.text('now()'), nullable=False),
        when('last_used_at', server_default=sa.text('now()'), nullable=False),
        when('revoked_at', nullable=True),
    )
    op.create_index('ix_oauth_grants_user_id', 'oauth_grants', ['user_id'])
    op.create_table(
        'oauth_tokens',
        sa.Column('token_hash', sa.String(64), primary_key=True),
        sa.Column('grant_id', sa.Integer(), sa.ForeignKey('oauth_grants.id', name='oauth_tokens_grant_id_fkey',
                                                          ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(8), nullable=False),
        when('expires_at', nullable=False),
        when('used_at', nullable=True),
        sa.CheckConstraint("kind in ('access', 'refresh')", name='oauth_tokens_kind'),
    )
    op.create_index('ix_oauth_tokens_grant_id', 'oauth_tokens', ['grant_id'])
    op.create_index('ix_oauth_tokens_expires_at', 'oauth_tokens', ['expires_at'])


def downgrade() -> None:
    op.drop_table('oauth_tokens')
    op.drop_table('oauth_grants')
    op.drop_table('oauth_clients')
