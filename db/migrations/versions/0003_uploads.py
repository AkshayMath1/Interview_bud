"""The candidate's own files: uploads and upload_parts, and a login for the uploads door.

Written to match what alembic revision --autogenerate drafts for db/tables.py, then the
login and its grants added: autogenerate can't see those.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-28
"""

import os
from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The knowledge server's second login, for its uploads door. It may read and write the
# uploads tables and nothing else: not the trusted docs, not the interview records, and
# not other tables' structure.
UPLOADS_LOGIN = "uploads_app"
PASSWORD_VARIABLE = "UPLOADS_DB_PASSWORD"  # noqa: S105 - the variable's name, not a password


def upgrade() -> None:
    op.create_table(
        "uploads",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("file_modified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("profile", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "loaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('resume', 'jd', 'doc')", name=op.f("ck_uploads_kind")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_uploads_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_uploads")),
        sa.UniqueConstraint(
            "user_id", "kind", "file_name", name=op.f("uq_uploads_user_id_kind_file_name")
        ),
    )
    op.create_index(op.f("ix_uploads_user_id"), "uploads", ["user_id"], unique=False)
    op.create_index(
        "uq_uploads_one_resume",
        "uploads",
        ["user_id"],
        unique=True,
        postgresql_where="kind = 'resume'",
    )
    op.create_table(
        "upload_parts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("upload_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("part_type", sa.String(length=10), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("origin", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
        sa.CheckConstraint(
            "part_type IN ('text', 'table', 'code', 'picture')",
            name=op.f("ck_upload_parts_part_type"),
        ),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["uploads.id"],
            name=op.f("fk_upload_parts_upload_id_uploads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upload_parts")),
        sa.UniqueConstraint(
            "upload_id", "position", name=op.f("uq_upload_parts_upload_id_position")
        ),
    )
    op.create_index(op.f("ix_upload_parts_upload_id"), "upload_parts", ["upload_id"], unique=False)
    op.create_index(
        "ix_upload_parts_embedding",
        "upload_parts",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_upload_parts_search_vector",
        "upload_parts",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )

    # The same way as migration 0002 makes knowledge_reader: a login belongs to the whole
    # Postgres server, so the test database's migration finds it made and sets its password.
    password = os.environ.get(PASSWORD_VARIABLE)
    if not password:
        raise RuntimeError(f"Set {PASSWORD_VARIABLE} in .env: the uploads door's password.")
    op.execute(
        sa.text("SELECT set_config('uploads.password', :password, true)").bindparams(
            password=password
        )
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{UPLOADS_LOGIN}') THEN
                EXECUTE format('ALTER ROLE {UPLOADS_LOGIN} LOGIN PASSWORD %L',
                               current_setting('uploads.password'));
            ELSE
                EXECUTE format('CREATE ROLE {UPLOADS_LOGIN} LOGIN PASSWORD %L',
                               current_setting('uploads.password'));
            END IF;
        END
        $$
        """
    )
    op.execute(f"GRANT CONNECT ON DATABASE {op.get_bind().engine.url.database} TO {UPLOADS_LOGIN}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON uploads, upload_parts TO {UPLOADS_LOGIN}")
    # New rows take their ids from these counters.
    op.execute(f"GRANT USAGE ON SEQUENCE uploads_id_seq, upload_parts_id_seq TO {UPLOADS_LOGIN}")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON uploads, upload_parts FROM {UPLOADS_LOGIN}")
    op.execute(f"REVOKE ALL ON SEQUENCE uploads_id_seq, upload_parts_id_seq FROM {UPLOADS_LOGIN}")
    op.drop_index("ix_upload_parts_search_vector", table_name="upload_parts")
    op.drop_index("ix_upload_parts_embedding", table_name="upload_parts", postgresql_using="hnsw")
    op.drop_index(op.f("ix_upload_parts_upload_id"), table_name="upload_parts")
    op.drop_table("upload_parts")
    op.drop_index("uq_uploads_one_resume", table_name="uploads")
    op.drop_index(op.f("ix_uploads_user_id"), table_name="uploads")
    op.drop_table("uploads")
    # The login stays, as in 0002: other databases on this server may still use it.
