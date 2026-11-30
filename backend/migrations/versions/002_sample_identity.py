"""Identify and acknowledge firmware samples across retries."""
from alembic import op
import sqlalchemy as sa

revision = '002'
down_revision = '001'


def upgrade():
    with op.batch_alter_table('events') as table:
        table.add_column(sa.Column('sample_id', sa.String(64)))
        table.add_column(sa.Column('uptime_s', sa.Integer()))
        table.create_unique_constraint('uq_events_sample_id', ['sample_id'])


def downgrade():
    with op.batch_alter_table('events') as table:
        table.drop_constraint('uq_events_sample_id', type_='unique')
        table.drop_column('uptime_s')
        table.drop_column('sample_id')
