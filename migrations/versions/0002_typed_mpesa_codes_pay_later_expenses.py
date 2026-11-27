"""typed mpesa codes, pay later, expenses

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-02 06:48:42.841232
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('expenses',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('spent_on', sa.Date(), nullable=False),
    sa.Column('category', sa.String(length=24), nullable=False),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('note', sa.String(length=255), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('voided_at', sa.DateTime(), nullable=True),
    sa.Column('void_reason', sa.String(length=255), nullable=False),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('expenses', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_expenses_spent_on'), ['spent_on'], unique=False)

    with op.batch_alter_table('mpesa_callbacks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mpesa_cb_checkout'))

    op.drop_table('mpesa_callbacks')
    with op.batch_alter_table('sales', schema=None) as batch_op:
        batch_op.add_column(sa.Column('collected_by_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_sales_collected_by', 'users', ['collected_by_id'], ['id'])

    # Old rows: orders that never got paid were never real sales, so they are closed off;
    # paid rows were collected by the cashier who made them.
    op.execute("UPDATE sales SET status = 'cancelled' WHERE status IN ('pending_payment', 'payment_failed')")
    op.execute("UPDATE sales SET collected_by_id = cashier_id WHERE status IN ('paid', 'reversed') AND collected_by_id IS NULL")

    with op.batch_alter_table('sales', schema=None) as batch_op:
        batch_op.drop_column('payment_note')
        batch_op.drop_column('checkout_request_id')



def downgrade() -> None:
    # Not reversible without losing data: the Safaricom columns come back empty.
    with op.batch_alter_table('sales', schema=None) as batch_op:
        batch_op.add_column(sa.Column('checkout_request_id', sa.VARCHAR(length=64), nullable=True))
        batch_op.add_column(sa.Column('payment_note', sa.VARCHAR(length=255), nullable=False, server_default=''))
        batch_op.drop_constraint('fk_sales_collected_by', type_='foreignkey')
        batch_op.drop_column('collected_by_id')

    op.create_table('mpesa_callbacks',
    sa.Column('id', sa.INTEGER(), nullable=False),
    sa.Column('checkout_request_id', sa.VARCHAR(length=64), nullable=False),
    sa.Column('receipt', sa.VARCHAR(length=32), nullable=True),
    sa.Column('result_code', sa.INTEGER(), nullable=True),
    sa.Column('amount', sa.NUMERIC(precision=14, scale=2), nullable=True),
    sa.Column('outcome', sa.VARCHAR(length=40), nullable=False),
    sa.Column('payload', sa.TEXT(), nullable=False),
    sa.Column('received_at', sa.DATETIME(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('mpesa_callbacks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_mpesa_cb_checkout'), ['checkout_request_id'], unique=False)

    with op.batch_alter_table('expenses', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_expenses_spent_on'))

    op.drop_table('expenses')
