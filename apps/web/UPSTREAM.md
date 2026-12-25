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
- Avatars from dicebear.com, and the logo and icon from boxyhq.com. The name of the brand and its first letter replace them.
- The mode that uses a separate Jackson server, and the webhook for it. The kit routes use the library directly.
- The kit has only English text, so there was no other language to remove.
- The kit tests that need its SAML test server.
  Our own tests in `tests/e2e/sso.spec.ts` and `tests/e2e/flow.spec.ts` replace a part of them.

## Behaviour that we changed

- A person who joins with an invitation link must confirm the email. An invitation by email confirms it.
- Only an owner can invite an owner.
- Sessions are only in the database, and only with a hash of the token. There are no session tokens (JWT).
- `pages/api/auth/login.ts` does the sign-in with a password. `pages/api/auth/idp-login.ts` does the sign-in that starts at an identity provider.
- Single sign-on and directory sync are off. A team needs a domain that staff confirmed: `npm run team:domain -- TEAM_SLUG DOMAIN`.
- An identity provider signs in only people of the confirmed domains of its team. It cannot make an owner or change a role.
- A team cannot lose its last owner. An admin gives only the roles admin and member.
- `lib/api.ts` makes all API routes: it checks the origin and sends each error in one format.
- `lib/limits.ts` holds all limits. They replace the lock of an account and its unlock mail.
- Join, forgot password and resend give one answer, also when the account exists.
- Sign-out removes the cookie of an https site, and loads the login page again.
- The forms read validation errors in the format of zod 4.
- `/api/core/**` goes to the core service. `lib/core/path-guard.ts` refuses paths that are not safe.
- The build makes `.next/standalone` for the container.
- All pages and emails use our own dark components in `components/ui`. The packages of daisyui and the theme switch are not here.
- The name, logo, colours, favicon, support address and legal links come from the core service. See `lib/brand.ts`.
- The link in the confirmation mail opens a page with a button. Only the button confirms the email.
- After two sign-ups with one email, the owner sees the name of the first sign-up and can change it.
- A role list shows only the roles that the user can give.
- The content security policy permits only script files of our own server.
- `styles/sso-library.css` gives `@boxyhq/react-ui` the dark design. It uses the class names of the library, so examine it at each update.

## Dependencies

`npm audit --omit=dev` shows no high or critical finding on 2026-12-24.
It shows 16 moderate findings in OpenTelemetry, typeorm (glob, minimatch) and i18next.
The newest `@boxyhq/saml-jackson` (26.2.0) needs exact old versions of these packages.
The `overrides` in `package.json` replace the packages that had high or critical findings.
When you update `next-auth` or `@boxyhq/saml-jackson`, examine each override again.

The build tools are in `dependencies`, because the container installs without `devDependencies`.

## Install scripts

These packages have an install script. We use `npm ci --ignore-scripts`, so no script runs:

- `@prisma/client`, `@prisma/engines` and `prisma`: `npm run generate` does the necessary work.
- `better-sqlite3`: a driver of typeorm that we do not use.
- `core-js`: its script only prints a message.
- `fsevents`: only for macOS.
- `unrs-resolver`: only for the lint. Its binary comes from a different package.

## Licence exceptions

These packages are not in our list of licences:

| Package                                                       | Licence           | Reason                                                                        |
| ------------------------------------------------------------- | ----------------- | ----------------------------------------------------------------------------- |
| caniuse-lite                                                  | CC-BY-4.0         | Browser data for the build. Next.js needs it.                                 |
| jackspeak, minipass, package-json-from-dist, path-scurry, sax | BlueOak-1.0.0     | A permissive licence. `@boxyhq/saml-jackson` needs them.                      |
| minimatch 10                                                  | BlueOak-1.0.0     | Only for the lint. The container does not contain it.                         |
| argparse                                                      | Python-2.0        | A permissive licence. Only for the lint and the tests.                        |
| language-subtag-registry                                      | CC0-1.0           | Public domain data. Only for the lint.                                        |
| nodemailer                                                    | MIT-0             | MIT without the notice duty.                                                  |
| @img/sharp-libvips-\*                                         | LGPL-3.0-or-later | Optional in Next.js. We do not use it, and the container does not contain it. |
| @img/sharp-win32-\*, @img/sharp-wasm32                        | a part is LGPL    | The same as above. npm installs them only on other systems.                   |

These packages have more than one licence, and we select one from our list:
`expand-template` (MIT), `node-forge` (BSD-3-Clause), `rc` (MIT) and `type-fest` (MIT).
`sha.js` has parts under MIT and BSD-3-Clause. `@boxyhq/saml-jackson` writes "Apache 2.0" for Apache-2.0.
