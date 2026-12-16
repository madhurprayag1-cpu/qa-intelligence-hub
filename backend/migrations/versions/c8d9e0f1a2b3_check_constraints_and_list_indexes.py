"""CHECK constraints, unique flight instances, list indexes, duplicate indexes

Revision ID: c8d9e0f1a2b3
Revises: a7c8d9e0f1b2
Create Date: 2026-12-14 12:00:00.000000

Roadmap P2-7, P2-16 (index part) and gap review S1.

1. CHECK constraints (P2-7): seat, stock-free quantities and money columns
   can't go negative (payment, transfer and refund amounts must be positive),
   and status columns accept only the values the code writes. Two mismatches
   between enums and code are allowed explicitly: payments.status 'REFUNDED'
   (routers/bookings.py, cancel of a paid booking) and ecommerce_returns.status
   'DISBURSED' (routers/ecommerce.py, refunds).

   Left out on purpose, because a demo defect writes the "bad" value on
   purpose and its tests assert it: flights.available_seats >= 0
   (OVERBOOKING_RACE) and ecommerce_products.stock_quantity >= 0
   (OVERSELLING_RACE). They need the router to simulate the defect without
   writing it first, as routers/fintech.py does for DOUBLE_DEBIT_RACE.

   On PostgreSQL every CHECK is added NOT VALID: existing rows are neither
   scanned nor rewritten, so a production row that breaks a rule can't fail
   the deploy, and every new INSERT/UPDATE is checked. VALIDATE CONSTRAINT is a
   later, owner-approved step. SQLite (local runs only) has no NOT VALID and no
   ALTER TABLE ... ADD CONSTRAINT, so batch mode rebuilds the table.

2. flights (flight_number, departure_time) is unique (P2-7): the seed and the
   schedule migrations already treat it as the instance key. A UNIQUE
   constraint can't be NOT VALID, so on a database that already holds
   duplicates it is skipped with a warning instead of failing the deploy
   (the model then declares a constraint that database lacks: remove the
   duplicates and run this migration's SQL by hand).

3. "Filter, then newest first" list indexes (S1, P2-16): ecommerce orders by
   owner, fintech transactions by source and by destination account, telecom
   call records by MSISDN, quality gate runs by policy. Each replaces the
   single-column index on its first column, which it covers. The healthcare
   observations index is not here: models/healthcare.py belongs to another
   change.

4. Exact duplicate indexes dropped: a plain or unique index on a column that a
   UNIQUE constraint already indexes (fintech_accounts.iban,
   telecom_subscribers msisdn/iccid/imsi, the three lifecycle id columns).
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c8d9e0f1a2b3"
down_revision: Union[str, Sequence[str], None] = "a7c8d9e0f1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# Frozen copies of the conditions declared in the models' __table_args__.
CHECKS: dict[str, list[tuple[str, str]]] = {
    "flights": [
        ("ck_flights_total_seats_non_negative", "total_seats >= 0"),
        ("ck_flights_base_price_non_negative", "base_price >= 0"),
    ],
    "bookings": [
        ("ck_bookings_seats_positive", "seats > 0"),
        ("ck_bookings_base_fare_non_negative", "base_fare >= 0"),
        ("ck_bookings_ancillary_amount_non_negative", "ancillary_amount >= 0"),
        ("ck_bookings_total_amount_non_negative", "total_amount >= 0"),
        ("ck_bookings_status", "status IN ('CONFIRMED', 'PAID', 'CANCELLED')"),
    ],
    "payments": [
        ("ck_payments_amount_positive", "amount > 0"),
        ("ck_payments_retry_count_non_negative", "retry_count >= 0"),
        (
            "ck_payments_method",
            "method IN ('CASH', 'CREDIT_CARD', 'CREDIT_CARD_3DS', 'DEBIT_CARD', 'EASY_PAY', 'UPI', 'WALLET')",
        ),
        (
            "ck_payments_status",
            "status IN ('PENDING', 'PROCESSING', 'AUTHENTICATED', 'PAID', 'FAILED', 'DECLINED', "
            "'CANCELLED', 'TIMEOUT', 'REFUNDED')",
        ),
        (
            "ck_payments_three_ds_status",
            "three_ds_status IN ('NOT_REQUIRED', 'PENDING', 'SUCCESS', 'FAILED', 'TIMEOUT', 'CANCELLED')",
        ),
        (
            "ck_payments_authorization_status",
            "authorization_status IN ('PENDING', 'AUTHORIZED', 'DECLINED', 'CANCELLED')",
        ),
    ],
    "ecommerce_products": [
        ("ck_ecommerce_products_price_non_negative", "price >= 0"),
        ("ck_ecommerce_products_weight_non_negative", "weight_kg >= 0"),
    ],
    "ecommerce_orders": [
        ("ck_ecommerce_orders_subtotal_non_negative", "subtotal >= 0"),
        ("ck_ecommerce_orders_discount_non_negative", "discount_amount >= 0"),
        ("ck_ecommerce_orders_shipping_non_negative", "shipping_cost >= 0"),
        ("ck_ecommerce_orders_tax_non_negative", "tax_amount >= 0"),
        ("ck_ecommerce_orders_total_non_negative", "total_amount >= 0"),
        (
            "ck_ecommerce_orders_status",
            "status IN ('PENDING', 'PAYMENT_AUTHORIZED', 'PROCESSING', 'SHIPPED', 'DELIVERED', "
            "'CANCELLED', 'RETURN_REQUESTED', 'RETURNED')",
        ),
    ],
    "ecommerce_returns": [
        ("ck_ecommerce_returns_quantity_positive", "quantity > 0"),
        ("ck_ecommerce_returns_refund_amount_positive", "refund_amount > 0"),
        (
            "ck_ecommerce_returns_status",
            "status IN ('REQUESTED', 'ITEM_INSPECTED', 'REFUND_PROCESSED', 'REJECTED', 'DISBURSED')",
        ),
    ],
    "fintech_transactions": [
        ("ck_fintech_transactions_amount_positive", "amount > 0"),
        ("ck_fintech_transactions_status", "status IN ('SETTLED')"),
    ],
    "telecom_subscribers": [
        (
            "ck_telecom_subscribers_status",
            "status IN ('pending_activation', 'active', 'suspended', 'barred', 'cancelled', 'terminated')",
        ),
        ("ck_telecom_subscribers_minutes_used_non_negative", "minutes_used >= 0"),
        ("ck_telecom_subscribers_sms_used_non_negative", "sms_used >= 0"),
        ("ck_telecom_subscribers_data_used_non_negative", "data_used_mb >= 0"),
    ],
    "telecom_cdrs": [
        ("ck_telecom_cdrs_duration_non_negative", "duration_seconds >= 0"),
        ("ck_telecom_cdrs_bytes_non_negative", "bytes_transferred >= 0"),
        ("ck_telecom_cdrs_rated_amount_non_negative", "rated_amount >= 0"),
    ],
    "quality_gate_runs": [
        ("ck_quality_gate_runs_status", "status IN ('PASSED', 'FAILED')"),
        *[
            (f"ck_quality_gate_runs_{column}_non_negative", f"{column} >= 0")
            for column in (
                "total_tests",
                "passed_tests",
                "failed_tests",
                "skipped_tests",
                "critical_defects",
                "contract_failures",
                "security_vulnerabilities",
            )
        ],
    ],
    "requirement_traces": [
        (
            "ck_requirement_traces_status",
            "status IN ('READY_FOR_IMPLEMENTATION', 'PLAN_READY_FOR_CONTROLLED_IMPLEMENTATION')",
        ),
    ],
    "production_incidents": [
        ("ck_production_incidents_status", "status IN ('OPEN', 'RESOLVED')"),
    ],
}

FLIGHT_UNIQUE = "uq_flights_flight_number_departure_time"

# (table, new index, its columns, replaced single-column index, its column)
LIST_INDEXES = [
    (
        "ecommerce_orders",
        "ix_ecommerce_orders_owner_user_id_created_at",
        "owner_user_id",
        "ix_ecommerce_orders_owner_user_id",
    ),
    (
        "fintech_transactions",
        "ix_fintech_transactions_source_created_at",
        "source_account_id",
        "ix_fintech_transactions_source_account_id",
    ),
    (
        "fintech_transactions",
        "ix_fintech_transactions_destination_created_at",
        "destination_account_id",
        "ix_fintech_transactions_destination_account_id",
    ),
    ("telecom_cdrs", "ix_telecom_cdrs_msisdn_created_at", "msisdn", "ix_telecom_cdrs_msisdn"),
    (
        "quality_gate_runs",
        "ix_quality_gate_runs_policy_name_created_at",
        "policy_name",
        "ix_quality_gate_runs_policy_name",
    ),
]

# (table, index, column, unique): each duplicates the index of a UNIQUE constraint.
DUPLICATE_INDEXES = [
    ("fintech_accounts", "ix_fintech_accounts_iban", "iban", False),
    ("telecom_subscribers", "ix_telecom_subscribers_msisdn", "msisdn", False),
    ("telecom_subscribers", "ix_telecom_subscribers_iccid", "iccid", False),
    ("telecom_subscribers", "ix_telecom_subscribers_imsi", "imsi", False),
    ("requirement_traces", "ix_requirement_traces_requirement_id", "requirement_id", True),
    ("production_observations", "ix_production_observations_observation_id", "observation_id", True),
    ("production_incidents", "ix_production_incidents_incident_id", "incident_id", True),
]


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _flight_duplicate_keys() -> int:
    return (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM (SELECT 1 FROM flights GROUP BY flight_number, departure_time "
                "HAVING count(*) > 1) AS duplicates"
            )
        )
        .scalar_one()
    )


def _has_flight_unique() -> bool:
    uniques = sa.inspect(op.get_bind()).get_unique_constraints("flights")
    return any(u["name"] == FLIGHT_UNIQUE for u in uniques)


def upgrade() -> None:
    postgres = _is_postgres()

    duplicates = _flight_duplicate_keys()
    if duplicates:
        log.warning(
            "flights holds %d duplicate (flight_number, departure_time) keys: %s not created. "
            "Remove the duplicates, then add the constraint by hand.",
            duplicates,
            FLIGHT_UNIQUE,
        )

    # CHECKs (and the flight key) first: SQLite batch mode rebuilds each table,
    # which is simpler before the expression indexes below exist.
    for table, checks in CHECKS.items():
        add_unique = table == "flights" and not duplicates
        if postgres:
            for name, condition in checks:
                op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({condition}) NOT VALID")
            if add_unique:
                op.create_unique_constraint(FLIGHT_UNIQUE, table, ["flight_number", "departure_time"])
            continue
        with op.batch_alter_table(table) as batch_op:
            for name, condition in checks:
                batch_op.create_check_constraint(name, condition)
            if add_unique:
                batch_op.create_unique_constraint(FLIGHT_UNIQUE, ["flight_number", "departure_time"])

    for table, name, column, replaced in LIST_INDEXES:
        op.create_index(name, table, [column, sa.text("created_at DESC")])
        op.drop_index(replaced, table_name=table)

    for table, name, _column, _unique in DUPLICATE_INDEXES:
        op.drop_index(name, table_name=table)


def downgrade() -> None:
    postgres = _is_postgres()

    for table, name, column, unique in DUPLICATE_INDEXES:
        op.create_index(name, table, [column], unique=unique)

    for table, name, column, replaced in LIST_INDEXES:
        op.create_index(replaced, table, [column])
        op.drop_index(name, table_name=table)

    has_unique = _has_flight_unique()
    for table, checks in CHECKS.items():
        drop_unique = table == "flights" and has_unique
        if postgres:
            if drop_unique:
                op.drop_constraint(FLIGHT_UNIQUE, table, type_="unique")
            for name, _condition in checks:
                op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
            continue
        with op.batch_alter_table(table) as batch_op:
            if drop_unique:
                batch_op.drop_constraint(FLIGHT_UNIQUE, type_="unique")
            for name, _condition in checks:
                batch_op.drop_constraint(name, type_="check")
