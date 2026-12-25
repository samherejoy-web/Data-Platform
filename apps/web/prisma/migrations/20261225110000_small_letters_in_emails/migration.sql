-- The web app finds an account only by an email in small letters.
-- Accounts that would get the same email stay as they are. Staff must join them.
UPDATE "User" AS u SET "email" = lower(u."email")
WHERE u."email" <> lower(u."email")
  AND NOT EXISTS (
    SELECT 1 FROM "User" AS o
    WHERE o."id" <> u."id" AND lower(o."email") = lower(u."email")
  );

-- A team can have one invitation for each email.
UPDATE "Invitation" AS i SET "email" = lower(i."email")
WHERE i."email" <> lower(i."email")
  AND NOT EXISTS (
    SELECT 1 FROM "Invitation" AS o
    WHERE o."id" <> i."id" AND o."teamId" = i."teamId" AND lower(o."email") = lower(i."email")
  );
