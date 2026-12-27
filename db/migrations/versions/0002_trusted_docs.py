"""Trusted docs: documents and doc_chunks, and a read-only login for the knowledge server.

Drafted with alembic revision --autogenerate, then edited: the login and its grants aren't
things autogenerate can see.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-27
"""

import os
from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The knowledge server's login. It may read the docs and nothing else: no interview record,
# no writes. The loader writes the docs as the owner, like a migration, because loading is
# a deliberate admin job, not something the running server does.
READER = "knowledge_reader"
PASSWORD_VARIABLE = "KNOWLEDGE_DB_PASSWORD"  # noqa: S105 - the variable's name, not a password


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("ref", sa.String(length=100), nullable=False),
        sa.Column("link", sa.Text(), nullable=False),
        sa.Column("licence", sa.String(length=50), nullable=False),
        sa.Column(
            "loaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.UniqueConstraint("source", "path", name=op.f("uq_documents_source_path")),
    )
    op.create_table(
        "doc_chunks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_doc_chunks_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_doc_chunks")),
        sa.UniqueConstraint(
            "document_id", "position", name=op.f("uq_doc_chunks_document_id_position")
        ),
    )
    op.create_index(
        "ix_doc_chunks_embedding",
        "doc_chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_doc_chunks_search_vector",
        "doc_chunks",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )

    # Logins belong to the whole Postgres server, not one database, so the test database's
    # migration finds it already made: then only its password is set again.
    password = os.environ.get(PASSWORD_VARIABLE)
    if not password:
        raise RuntimeError(f"Set {PASSWORD_VARIABLE} in .env: the knowledge server's password.")
    # The password goes in as a bound value, then into the statement with format('%L'), which
    # quotes it safely. CREATE ROLE can't take a bound value itself.
    op.execute(
        sa.text("SELECT set_config('knowledge.password', :password, true)").bindparams(
            password=password
        )
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{READER}') THEN
                EXECUTE format('ALTER ROLE {READER} LOGIN PASSWORD %L',
                               current_setting('knowledge.password'));
            ELSE
                EXECUTE format('CREATE ROLE {READER} LOGIN PASSWORD %L',
                               current_setting('knowledge.password'));
            END IF;
        END
        $$
        """
    )
    op.execute(f"GRANT CONNECT ON DATABASE {op.get_bind().engine.url.database} TO {READER}")
    op.execute(f"GRANT SELECT ON documents, doc_chunks TO {READER}")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON documents, doc_chunks FROM {READER}")
    op.drop_index("ix_doc_chunks_search_vector", table_name="doc_chunks")
    op.drop_index("ix_doc_chunks_embedding", table_name="doc_chunks", postgresql_using="hnsw")
    op.drop_table("doc_chunks")
    op.drop_table("documents")
    # The login stays: other databases on this server (the test one) may still use it.
