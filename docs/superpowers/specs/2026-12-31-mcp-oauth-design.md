# OAuth for the MCP server: design

Status: the user approved this design on 2026-12-31. The code is in `services/core/src/prooflead/api/oauth.py`. The last section shows the decisions from the build.

## Goal

A person connects an assistant to ProofLead without an API key. The person gives the MCP address to the assistant, signs in to ProofLead and approves the connection. The API keys continue to work as before.

## The steps for a person

1. The person adds `https://YOUR_DOMAIN/mcp` in the assistant.
2. The assistant opens a ProofLead page in the browser.
3. The person signs in, if necessary. Single sign-on and the second factor work as usual.
4. The page shows the name of the assistant, the address that gets the answer, and the rights.
5. The person selects a team, the rights and the credit limit for each day.
6. The person clicks **Allow** or **Refuse**. The browser goes back to the assistant.

The API Keys page shows each connection in a list. A person can remove a connection there, and it stops immediately.

## Main decision: a connection is an API key without a visible key

Each approved connection makes a row in `core.api_keys`. A new column shows that the row is a connection. The OAuth tokens point to this row.

So these functions need no second copy of the code:

- scopes, credit limits and record limits
- the call log and the loop protection
- the ledger and the removal

## Other approaches

- **An external OAuth service.** It means less code of our own. But it adds a supplier, a cost and a second place for user data.
- **The OAuth part of the web app (`jackson`).** It is for single sign-on with SAML, where our app is the client. It does not fit this task.
- **The selected approach.** The core service is the OAuth server. It uses the OAuth routes of the MCP library that we have already. The web app has only the approval page.

## Parts

| Part | Place | Function |
|---|---|---|
| Discovery documents | core | Tell the assistant where to register and sign in |
| `/register` | core | An assistant registers itself (Dynamic Client Registration) |
| `/authorize` | core | Checks the request, stores it for 10 minutes, and opens the approval page |
| Approval page | web | Shows the request to the signed-in person |
| `/token`, `/revoke` | core | Give, renew and stop tokens |
| Key check | core | Accepts an API key or an access token on `/mcp` |

New tables: the registered assistants, the open requests and codes, and the tokens. `deploy/Caddyfile`, the Helm ingress and the codespace proxy must send the new paths to the core service.

## Security rules

- PKCE with S256 is necessary for each request.
- The return address must be the same as the registered address. For `localhost` and `127.0.0.1`, the port can be different. All other addresses need HTTPS.
- A code works one time, for 60 seconds.
- An access token works for 1 hour, and only for our `/mcp` address. The public API at `/api/v1` refuses it.
- A refresh token works for 30 days, and each use replaces it. If somebody uses an old refresh token, the connection stops.
- The database stores only the hash of each code and token.
- The approval page needs a click each time. It cannot open in a frame, and it has the same request protection as the other forms.
- An assistant selects its own name, so the page also shows the return address. The page tells the person that ProofLead did not examine the assistant.
- `/register` has a limit for each network address. A job removes assistants that nobody approved in 24 hours.
- The audit log records each approval, change and removal. It contains no token.

## Rights

- The same people who can make an API key can approve a connection: the owner and the admins.
- Only the owner can let a connection use credits. This is the present rule for keys.
- If the person leaves the team or loses the right, the connection stops. An API key does not stop in that case today.

## Not in this version

- Client ID Metadata Documents. The MCP rules recommend them, but the server must then read addresses that a stranger selects. Claude and ChatGPT also support registration without them.
- OAuth for the public API at `/api/v1`.
- Connections that a normal member approves.

## Tests

- Core tests: each security rule above has a test that fails without the rule.
- Browser tests: approve, refuse, wrong team, sign-in in the middle, removal, phone width and keyboard.
- The official MCP client and Claude Code connect with OAuth to the live demo.
- `stack-check.mjs` examines the discovery documents on each server.
- A test with claude.ai and ChatGPT needs a public server. The private address of this codespace is not sufficient.

## Sources

- MCP authorization: https://modelcontextprotocol.io/specification/latest/basic/authorization
- Claude: https://claude.com/docs/connectors/building/authentication
- ChatGPT: https://developers.openai.com/apps-sdk/build/auth

## Decisions from the build

- **Addresses.** The OAuth server is at `/oauth`, so it does not mix with the routes of the web app.
- **Refresh tokens.** An assistant can lose the answer to a refresh. So a used refresh token works again for 30 seconds. After that, its use stops the connection. This differs from the first text above.
- **No client secret.** Each assistant is a public client, and PKCE protects its code. So we store no secret of an assistant.
- **A person leaves.** The web app tells the core service before the change of the team is final. If the core service does not answer, the change fails, and the person sees an error. An approval in the same moment can stay. The time for this is the end of one database transaction.
- **Lower role.** An owner who becomes an admin also loses the connections, because an admin cannot give credits.
- **The team is gone.** All API keys of the team also stop. Before this work, they stayed active.
- **Second approval.** If the same person connects the same assistant to the same team again, the new connection replaces the old one.
- **Unsafe address.** Without `https`, the OAuth server is off, except on `localhost`.
