# Source of this web app

- Repository: https://github.com/boxyhq/saas-starter-kit
- Commit: `abc9b686823cbfb4973c79bc36fea37a3244be6c` (version 1.6.0)
- Licence: Apache-2.0. The file `LICENSE` holds the text.
- We copied the files one time, without the Git history. We do not merge later versions.

## Files that we did not copy

- `.github`: its workflow holds a private key for tests.
- `.env.example`: it holds an example secret. The file `.env.example` in the root replaces it.
- `.do`, `app.json`, `Procfile` and `.release-it.json`: they deploy or release the original kit.

## Parts that we removed

- Svix webhooks, Retraced audit logs, Sentry, OpenTelemetry metrics, Mixpanel and Slack messages.
- The usage reports that `@boxyhq/saml-jackson` sends to Mixpanel (`noAnalytics` in `lib/jackson.ts`).
- The landing page, the sample product page, the sample API route, the seed script and the release scripts.
- Avatars from dicebear.com, and the logo and icon from boxyhq.com. A simple logo replaces them.
- The kit has only English text, so there was no other language to remove.
- The kit tests that need its SAML test server, and the test for the session list.
  Our own tests in `tests/e2e/sso.spec.ts` and `tests/e2e/flow.spec.ts` replace a part of them.

## Behaviour that we changed

- A person who joins with an invitation link must confirm the email. An invitation by email confirms it.
- Only an owner can invite an owner.
- Sign-out removes the cookie of an https site, and loads the login page again.
- The forms read validation errors in the format of zod 4.
- `/api/core/**` goes to the core service. `lib/core/path-guard.ts` refuses paths that are not safe.
- The build makes `.next/standalone` for the container.

## Dependencies

`npm audit --omit=dev` shows no high or critical finding on 2026-12-24.
It shows 16 moderate findings in OpenTelemetry, typeorm (glob, minimatch) and i18next.
The newest `@boxyhq/saml-jackson` (26.2.0) needs exact old versions of these packages.
The `overrides` in `package.json` replace the packages that had high or critical findings.
When you update `next-auth` or `@boxyhq/saml-jackson`, examine each override again.

## Licence exceptions

These packages are not in our list of licences:

| Package                                                       | Licence           | Reason                                                                        |
| ------------------------------------------------------------- | ----------------- | ----------------------------------------------------------------------------- |
| caniuse-lite                                                  | CC-BY-4.0         | Browser data for the build. Next.js needs it.                                 |
| jackspeak, minipass, package-json-from-dist, path-scurry, sax | BlueOak-1.0.0     | A permissive licence. `@boxyhq/saml-jackson` needs them.                      |
| nodemailer                                                    | MIT-0             | MIT without the notice duty.                                                  |
| @img/sharp-libvips-\*                                         | LGPL-3.0-or-later | Optional in Next.js. We do not use it, and the container does not contain it. |
