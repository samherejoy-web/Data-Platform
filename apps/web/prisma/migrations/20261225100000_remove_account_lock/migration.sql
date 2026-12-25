-- The limits in Valkey replace the lock of an account. See lib/limits.ts.
ALTER TABLE "User" DROP COLUMN "invalid_login_attempts", DROP COLUMN "lockedAt";
