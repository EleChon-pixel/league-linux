# Reporting a security issue

Keep sensitive reports private. Use GitHub's **Security → Report a vulnerability**
when available. If private reporting is unavailable, ask the maintainer for a
private contact channel without posting reproduction details or private data.

Include the launcher version, runtime revision, affected feature, expected and
observed behavior, and a minimal example using invented data. Never attach a
prefix, account information, certificate store, traffic capture, session keys,
or raw logs. Review screenshots for usernames, device details and paths.

## Local data

Treat the prefix, build output and all diagnostics as sensitive. Previous audit
logs can contain credentials. New logs still contain network metadata. A forced
shutdown can leave temporary files or certificate trust behind. After an audit
cleanup warning, keep the prefix offline until you have checked its trust store
and temporary files. If real credentials were exposed, revoke affected sessions
and rotate the relevant credentials.

Security fixes target the current main branch. This experimental launcher has
no long-term support branches. The separate runtime has its own maintainers.
