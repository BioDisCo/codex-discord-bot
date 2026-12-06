# Security model

Codex Discord Bot executes model-generated commands and accepts input from Discord and the web. Run it on a dedicated Linux machine or VM, using a trusted source checkout and a dedicated unprivileged `codex` account. Restrict participation to trusted collaborators and explicitly enrolled discussions.

## Isolation boundaries

- Each enrolled channel or thread has its own rootless Podman container, writable `/workspace` volume, and separate Codex state and login volume. Containers are started on demand. No host home, SSH agent, Discord token, or Podman socket is mounted into them.
- The container root filesystem is read-only, Linux capabilities are dropped, privilege escalation is disabled, and CPU, memory, process and temporary-storage limits apply.
- Codex's native Bubblewrap permission profile further restricts command execution. It does not expose `/state` to tools except for the narrow helper path required by the sandbox. Approval escalation is denied; local memories, apps, plugins and subagents are disabled.
- A root-managed nftables service restricts outbound traffic by the dedicated account's host UID. It rejects private, local, link-local and reserved IPv4 destinations and IPv6, except for a narrow local DNS allowance. Public IPv4 internet access is allowed. The installer checks that actual rootless-container traffic reaches the rejection rule. Incoming SSH rules are not modified.
- Each channel must pass live verification before enrollment. The probes check the existence and inaccessibility of the authentication file, a nonsecret canary, workspace writes, Python, public HTTPS and actual native shell/web-search events, including a Lean/Mathlib check. Do not bypass these checks or substitute an unrestricted sandbox. The stored verification fingerprint covers the configuration, launcher and app-server client; it is not a full attestation of the image, firewall or host. Reverify after changes to any isolation boundary.
- Attachment import accepts only actual Discord attachment URLs for the originating channel, bounds download size/count, disables redirects, and creates files without following symlinks or overwriting existing files. Uploaded content is untrusted; it is not scanned for malware. The agent can read it in its own workspace and can potentially transmit it over the public internet.
- Recovery journals are private host-side files, not mounted into the model environment; recovery rechecks authorization, verification and the original request. Each task has a durable bounded recovery budget. Explicit cancellation and channel removal revoke recovery. Resumption is at-least-once and can repeat external operations after a crash.
- Artifact export is limited to the originating workspace. The bridge rejects path traversal, symlinks, nonregular files and conventional credential paths; this is not a scanner for arbitrary secrets in files.

## Host administration

Initial host provisioning is run by a trusted administrator and installs a root-owned launcher and source-archive receiver. When invoked through sudo, it enrolls that administrator in a narrowly scoped sudoers rule permitting only the launcher with `codex` as the target user. The launcher accepts documented operations, including installing a committed source archive and editing configuration, as the service account. An enrolled operator is trusted to control that account and its data; source updates can execute arbitrary code as `codex`. They cannot run as root through this delegation. The source receiver rejects archive links, traversal and oversized archives. The service account receives no sudo permission. Routine upgrades do not execute repository code as root. Do not grant the service account access to the administrator-owned source checkout. Host firewall changes and root-owned launcher updates still require system administration privileges.

## Residual risks

These controls are targeted checks and containment measures, not a complete security audit or a proof of isolation. In particular:

- Public internet access means commands can upload data. Prompt injection in webpages, packages or collaborator messages, malicious software, abusive traffic, and unintended disclosure of research material remain possible. Do not put secrets in research workspaces or install untrusted code.
- Separate local Codex state and disabled memories do not establish that server-side personalization is absent. Use a separate appropriately authorized account for shared work where necessary, and test with disposable privacy canaries before automatic publication.
- A local firewall cannot identify every sensitive service with a public address. Unusual routing, network configuration, kernel or container bugs, and resource exhaustion require additional assessment. Persistent volumes have no hard disk quota.
- Discord messages, uploaded files and model answers are visible to the authorized channel and may be processed by external services. Automatic publication is not subject to human approval. Set `PUBLISH_MODE=review` if review is required.
- A ChatGPT subscription does not automatically authorize other people to use that account. New configurations default to all-member invocation in explicitly enrolled discussions. Set `codex-discord invokers owner` before enrollment unless the provider's account or workspace arrangement permits shared invocation. Upgrades preserve the existing policy.

Do not commit `bot.env`, channel configuration, OAuth state, logs, verification records, recovery journals, backups or exported volumes. Review staged changes before publishing. Report security issues privately to the repository maintainers rather than publishing credentials or exploitable details in an issue.
