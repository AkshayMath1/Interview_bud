"""First tables: users, sessions, main questions, turns and verdicts.

Drafted with alembic revision --autogenerate, then edited by hand: the vector extension,
the server's grants and the local user aren't things autogenerate can see.

Revision ID: 0001
Revises:
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Created by deploy/postgres/create-app-login.sh when the database volume is new.
APP_LOGIN = "interview_db_app"
# The only user until login exists; the same id as LOCAL_USER_ID in the server's contract.
LOCAL_USER_ID = "00000000-0000-4000-8000-000000000001"


def upgrade() -> None:
    # Not used until the question bank and documents arrive, but enabling it now proves the
    # image has it.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("level", sa.String(length=20), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_reason", sa.Text(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=10, scale=6), nullable=True),
        sa.Column("prompt_versions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("trace_id", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('active', 'finished', 'left', 'failed')", name=op.f("ck_sessions_state")
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_sessions_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions")),
    )
    op.create_index(op.f("ix_sessions_user_id"), "sessions", ["user_id"], unique=False)
    op.create_table(
        "main_questions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("question_ref", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("rubric", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["session_id"], ["sessions.id"], name=op.f("fk_main_questions_session_id_sessions")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_main_questions")),
        sa.UniqueConstraint(
            "session_id", "position", name=op.f("uq_main_questions_session_id_position")
        ),
    )
    op.create_table(
        "turns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("main_question_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("move", sa.String(length=30), nullable=False),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("interviewer_text", sa.Text(), nullable=False),
        sa.Column("guard", sa.String(length=20), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=True),
        sa.Column("stt_confidence", sa.Float(), nullable=True),
        sa.Column("was_edited", sa.Boolean(), nullable=False),
        sa.Column("trace_id", sa.String(length=32), nullable=True),
        sa.Column("said_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["main_question_id"],
            ["main_questions.id"],
            name=op.f("fk_turns_main_question_id_main_questions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_turns")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_turns_idempotency_key")),
        sa.UniqueConstraint(
            "main_question_id", "number", name=op.f("uq_turns_main_question_id_number")
        ),
    )
    op.create_table(
        "verdicts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("turn_id", sa.Integer(), nullable=False),
        sa.Column("answer_type", sa.String(length=20), nullable=False),
        sa.Column("points_covered", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("support_level", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("judged_part", sa.String(length=10), nullable=False),
        sa.Column("misconception", sa.Text(), nullable=True),
        sa.Column("best_missing_point", sa.Integer(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["turn_id"], ["turns.id"], name=op.f("fk_verdicts_turn_id_turns")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verdicts")),
        sa.UniqueConstraint("turn_id", name=op.f("uq_verdicts_turn_id")),
    )

    op.execute(
        sa.text(
            "INSERT INTO users (id, email, role) VALUES (:id, 'local@interview-bud.invalid', "
            "'candidate')"
        ).bindparams(sa.bindparam("id", LOCAL_USER_ID, type_=sa.Uuid(as_uuid=False)))
    )

    # The server's login gets the least it needs: no DELETE, no UPDATE of saved turns, and
    # nothing at all on users. It can't change tables either; only their owner can.
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON sessions, main_questions TO {APP_LOGIN}")
    op.execute(f"GRANT SELECT, INSERT ON turns, verdicts TO {APP_LOGIN}")
    op.execute(
        "GRANT USAGE ON SEQUENCE main_questions_id_seq, turns_id_seq, verdicts_id_seq "
        f"TO {APP_LOGIN}"
    )


def downgrade() -> None:
    op.drop_table("verdicts")
    op.drop_table("turns")
    op.drop_table("main_questions")
    op.drop_index(op.f("ix_sessions_user_id"), table_name="sessions")
    op.drop_table("sessions")
    op.drop_table("users")
    # The vector extension stays: other databases' objects may use it later.
