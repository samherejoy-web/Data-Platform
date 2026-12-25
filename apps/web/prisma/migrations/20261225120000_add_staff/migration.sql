-- CreateEnum
CREATE TYPE "StaffRole" AS ENUM ('superadmin', 'support', 'operations', 'finance', 'compliance');

-- CreateTable
CREATE TABLE "StaffMember" (
    "userId" TEXT NOT NULL,
    "role" "StaffRole" NOT NULL,
    "totpSecretEnc" TEXT,
    "totpConfirmedAt" TIMESTAMPTZ(3),
    "lastStep" INTEGER,
    "recoveryHashes" TEXT[] DEFAULT ARRAY[]::TEXT[],
    "failedAt" TIMESTAMPTZ(3)[] DEFAULT ARRAY[]::TIMESTAMPTZ(3)[],
    "lockedUntil" TIMESTAMPTZ(3),
    "disabledAt" TIMESTAMPTZ(3),
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT clock_timestamp(),

    CONSTRAINT "StaffMember_pkey" PRIMARY KEY ("userId")
);

-- CreateTable
CREATE TABLE "StaffSession" (
    "sessionId" TEXT NOT NULL,
    "expiresAt" TIMESTAMPTZ(3) NOT NULL,

    CONSTRAINT "StaffSession_pkey" PRIMARY KEY ("sessionId")
);

-- CreateTable
CREATE TABLE "StaffEvent" (
    "id" SERIAL NOT NULL,
    "at" TIMESTAMPTZ(3) NOT NULL DEFAULT clock_timestamp(),
    "actor" TEXT NOT NULL,
    "action" TEXT NOT NULL,
    "target" TEXT NOT NULL,
    "before" JSONB,
    "after" JSONB,
    "reason" TEXT,

    CONSTRAINT "StaffEvent_pkey" PRIMARY KEY ("id")
);

-- AddForeignKey
ALTER TABLE "StaffMember" ADD CONSTRAINT "StaffMember_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "StaffSession" ADD CONSTRAINT "StaffSession_sessionId_fkey" FOREIGN KEY ("sessionId") REFERENCES "Session"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- Rows of StaffEvent stay as they are. The owner of the table can still remove this trigger.
CREATE FUNCTION "refuse_staff_event_change"() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Rows of StaffEvent cannot change';
END
$$;

CREATE TRIGGER "StaffEvent_append_only"
BEFORE UPDATE OR DELETE OR TRUNCATE ON "StaffEvent"
FOR EACH STATEMENT EXECUTE FUNCTION "refuse_staff_event_change"();

-- One active superadmin must stay. This rule is in the database, so it applies to the web app, to
-- the command staff:grant and to direct SQL. Two changes at the same time wait for each other
-- here, and the second one sees the result of the first one.
CREATE FUNCTION "keep_one_superadmin"() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('prooflead.staff'));
    IF NOT EXISTS (
        SELECT 1 FROM "StaffMember" WHERE "role" = 'superadmin' AND "disabledAt" IS NULL
    ) THEN
        RAISE EXCEPTION 'last_superadmin' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END
$$;

CREATE TRIGGER "StaffMember_keep_one_superadmin"
AFTER UPDATE OF "role", "disabledAt" OR DELETE ON "StaffMember"
FOR EACH ROW WHEN (OLD."role" = 'superadmin' AND OLD."disabledAt" IS NULL)
EXECUTE FUNCTION "keep_one_superadmin"();

-- TRUNCATE starts no trigger for a row, so it gets its own rule.
CREATE FUNCTION "refuse_staff_truncate"() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'StaffMember cannot be empty';
END
$$;

CREATE TRIGGER "StaffMember_no_truncate"
BEFORE TRUNCATE ON "StaffMember"
FOR EACH STATEMENT EXECUTE FUNCTION "refuse_staff_truncate"();
