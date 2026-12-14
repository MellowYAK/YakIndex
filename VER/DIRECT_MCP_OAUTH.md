# Direct MCP OAuth candidate

Managed HTTP MCP supports RFC 9728 discovery, authorization server metadata, public dynamic registration, authorization code with S256 PKCE, expiring hashed tokens and rotating refresh tokens. Static bearer remains compatible. No OpenID identity service is claimed. Local owner approval via tray pairing code is mandatory; existing project scope and role apply. Public access requires a separately configured HTTPS origin and an HTTPS reverse proxy to the existing loopback MCP port preserving Host. No public listener or network exposure is created automatically. Set origin while MCP is stopped; restart MCP and copy its public endpoint. A local client can use the loopback URL. Revocation clears OAuth grants; changing scope, port, token or origin invalidates old OAuth state. Client support depends on actual OAuth/DCR capabilities. Standalone HTTP CLI remains legacy bearer in this candidate. Do not release until live OAuth flow, native tray, scope enforcement and security regressions pass.

## Owner workflow

1. Select MCP projects and role in the tray. For a remote client, stop MCP and set its public HTTPS origin. Configure your own HTTPS endpoint to route to the existing local MCP port. Local clients do not need a public origin.
2. Start MCP and copy its endpoint URL. Add it in a client supporting Streamable HTTP and OAuth public-client registration.
3. On the authorization page, note the pairing code. In the local tray choose Approve MCP connection, enter the code, verify the client name, callback URL and granted role/project count, then approve or deny. The browser completes the redirect without manual token copying.
4. Revoke OAuth connections in the tray to invalidate OAuth tokens and registrations. Static bearer credentials are separate. No OAuth grant is issued without local approval.

CLI equivalents: `python -m yakindex.mcp_control oauth-origin --origin https://your-host.example`, `oauth-pending`, `oauth-approve --code CODE`, `oauth-deny --code CODE`, `oauth-revoke-all`. Each accepts `--db`. Existing `start`, `stop`, `status`, and `configure` remain available. Cloud clients require reachable HTTPS and compatible OAuth behavior; no specific third-party client has been accepted live yet.

## Explicit trusted local compatibility

Secure OAuth/bearer remains the default. For a trusted local client unable to perform native authentication, the owner can stop MCP and choose **MCP authentication mode > Trusted local client (read-only, no token)**, then confirm the warning. Requires read-only selected roots, no public origin, loopback peer and local Host. Forwarded headers and invalid bearer credentials are not accepted as trusted access. Any local process may read the selected roots in this mode, including a local proxy; only use a proxy that authenticates its own clients. Never publish this endpoint directly. Changing scope or setting a public origin disables this mode. CLI: `auth-mode --mode trusted-local-read --confirm-local-trust`; revert with `auth-mode --mode secure`. No existing installation is switched automatically.
