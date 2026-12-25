-- Old rows have the token as text. The app now saves only its hash, so these rows have no use.
DELETE FROM "Session";
