"""Brand versions. They are global, so they have no account_id."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
_ASSET = "nullif(current_setting('app.brand_asset', true), '')"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.brand_versions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            status text NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
            version integer NOT NULL UNIQUE CHECK (version > 0),
            product_name text NOT NULL CHECK (char_length(product_name) BETWEEN 1 AND 80),
            logo_dark_key text,
            logo_light_key text,
            favicon_key text,
            accent text NOT NULL CHECK (accent ~ '^#[0-9a-f]{6}$'),
            accent_ink text NOT NULL CHECK (accent_ink ~ '^#[0-9a-f]{6}$'),
            support_email text,
            sender_name text,
            sender_email text,
            terms_url text,
            privacy_url text,
            custom_domain text,
            published_at timestamptz
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX brand_versions_one_draft_one_published
        ON core.brand_versions (status) WHERE status IN ('draft', 'published')
    """)
    # Before the row security starts, because its policies also apply to the owner.
    op.execute("""
        INSERT INTO core.brand_versions
            (status, version, product_name, accent, accent_ink, published_at)
        VALUES ('published', 1, 'ProofLead', '#ff8d6b', '#331005', now())
    """)
    op.execute("ALTER TABLE core.brand_versions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.brand_versions FORCE ROW LEVEL SECURITY")
    # Everybody reads the published brand. Only staff see the other rows and write.
    op.execute("""
        CREATE POLICY public_read ON core.brand_versions FOR SELECT USING (status = 'published')
    """)
    # An old brand is visible only to a session that names one of its files.
    op.execute(f"""
        CREATE POLICY old_asset_read ON core.brand_versions FOR SELECT USING (
            status = 'archived' AND {_ASSET} IN (logo_dark_key, logo_light_key, favicon_key)
        )
    """)
    op.execute(f"CREATE POLICY staff_all ON core.brand_versions USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, UPDATE ON core.brand_versions TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.brand_versions")
