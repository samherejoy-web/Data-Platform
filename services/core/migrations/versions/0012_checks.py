"""The results of the email checks, and the email provider of each company domain.

`email_checks` and `mail_slots` have keyed hashes and no addresses. `mail_domains` has the domains
of companies, which are not personal data. The trigger on core.companies puts the stored provider
into each company, because a load makes the attributes of a company again from its sources.
"""

from alembic import op

revision = "0012"
down_revision = "0010"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
_RIGHTS = {
    "email_checks": "SELECT, INSERT, UPDATE",
    "mail_slots": "SELECT, INSERT, UPDATE, DELETE",
    "check_service": "SELECT, UPDATE",
    "mail_domains": "SELECT, INSERT, UPDATE",
}


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.email_checks (
            digest bytea PRIMARY KEY,
            status text NOT NULL
                CHECK (status IN ('Deliverable', 'Risky', 'Undeliverable', 'Unknown')),
            catch_all boolean NOT NULL DEFAULT false,
            checked_at timestamptz NOT NULL,
            -- The mail server asked us to come back at this time (greylisting).
            retry_at timestamptz,
            retries integer NOT NULL DEFAULT 0
        )
    """)
    op.execute("""
        CREATE TABLE core.mail_slots (
            domain bytea NOT NULL,
            slot smallint NOT NULL CHECK (slot IN (1, 2)),
            holder uuid NOT NULL,
            -- After this time the slot is free, because its process stopped.
            until timestamptz NOT NULL,
            PRIMARY KEY (domain, slot)
        )
    """)
    # One row: the circuit breaker and the daily budget of all processes.
    op.execute("""
        CREATE TABLE core.check_service (
            id smallint PRIMARY KEY CHECK (id = 1),
            failures integer NOT NULL DEFAULT 0,
            openings integer NOT NULL DEFAULT 0,
            open_until timestamptz,
            day date NOT NULL DEFAULT '2000-01-01',
            used integer NOT NULL DEFAULT 0
        )
    """)
    op.execute("INSERT INTO core.check_service (id) VALUES (1)")
    op.execute("""
        CREATE TABLE core.mail_domains (
            domain text PRIMARY KEY,
            provider text,
            gateway boolean NOT NULL DEFAULT false,
            checked_at timestamptz,
            next_check_at timestamptz NOT NULL DEFAULT '2000-01-01',
            -- False: the companies of this domain do not have this provider yet.
            applied boolean NOT NULL DEFAULT true
        )
    """)
    op.execute("CREATE INDEX mail_domains_next ON core.mail_domains (next_check_at)")
    op.execute("CREATE INDEX mail_domains_waiting ON core.mail_domains (domain) WHERE NOT applied")
    op.execute("CREATE INDEX companies_domain ON core.companies (domain) WHERE status = 'active'")
    # The row security applies to the owner of the tables too.
    op.execute("SELECT set_config('app.staff', 'migration', true)")
    op.execute("""
        INSERT INTO core.mail_domains (domain)
        SELECT DISTINCT domain FROM core.companies WHERE status = 'active' AND domain IS NOT NULL
    """)
    op.execute("SELECT set_config('app.staff', '', true)")
    for table, rights in _RIGHTS.items():
        op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
        op.execute(f"GRANT {rights} ON core.{table} TO pl_app")

    op.execute("""
        CREATE FUNCTION core.set_mail_provider() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            stored core.mail_domains;
        BEGIN
            SELECT * INTO stored FROM core.mail_domains m WHERE m.domain = NEW.domain;
            IF NOT FOUND THEN
                INSERT INTO core.mail_domains (domain) VALUES (NEW.domain) ON CONFLICT DO NOTHING;
            ELSIF stored.provider IS NOT NULL THEN
                NEW.attributes := (NEW.attributes - 'email_gateway')
                    || jsonb_build_object('email_provider', stored.provider)
                    || CASE WHEN stored.gateway
                        THEN jsonb_build_object('email_gateway', stored.provider)
                        ELSE '{}' END;
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER set_mail_provider BEFORE INSERT OR UPDATE ON core.companies
        FOR EACH ROW WHEN (NEW.domain IS NOT NULL AND NEW.status = 'active')
        EXECUTE FUNCTION core.set_mail_provider()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER set_mail_provider ON core.companies")
    op.execute("DROP FUNCTION core.set_mail_provider()")
    op.execute("DROP INDEX core.companies_domain")
    op.execute(
        "DROP TABLE core.mail_domains, core.check_service, core.mail_slots, core.email_checks"
    )
