# Configuration and operations

## Host requirements

The installer targets Debian 13 with systemd, rootless Podman, nftables and public IPv4 connectivity. A dedicated VM or machine is recommended. For the standard Lean-enabled image, 8 GiB RAM and at least 35 GiB free disk space before building are a reasonable starting point. Fresh dedicated accounts prefer fuse-overlayfs when available, because native OverlayFS without UID shifting can duplicate large images when running with `--userns=keep-id`. Lightweight conversations can use less RAM, but the cached Mathlib image and build layers need disk space. These are sizing recommendations, not benchmark results.

The container build pins the Codex CLI to `0.174.0`, and Lean and Mathlib to `v4.36.0`. Models and native tool availability depend on provider entitlements. Treat changes to these pinned dependencies as runtime changes requiring live testing and renewed verification.

## Configuration

The installer creates `/home/codex/discord-bot/bot.env` with mode 0600. See [`bot.env.example`](../bot.env.example). The separate `channels.json` access policy is maintained by `codex-discord`; it is not part of the source checkout. Runtime state and backups must stay outside the Git repository.

| Environment variable | Default | Meaning |
| --- | --- | --- |
| `DISCORD_BOT_TOKEN` | Required | Bot token from the Discord Developer Portal. |
| `DISCORD_OWNER_ID` | Required | Administrator's Discord user ID. |
| `PUBLISH_MODE` | `auto` | `auto` posts directly; `review` sends drafts privately. |
| `CODEX_DISCORD_MAX_ACTIVE` | `1` | Concurrent inference turns across all channels. |
| `CODEX_DISCORD_MAX_LIVE` | `2` | Maximum resident channel containers. |
| `CODEX_DISCORD_MEMORY` | `2g` | Memory limit per container. Increase for Lean. |
| `CODEX_DISCORD_CPUS` | `2` | CPU limit per container. |
| `CODEX_DISCORD_IDLE_SECONDS` | `600` | Stop a container after ten minutes without an active turn; zero disables timed eviction. |

The active-turn limit must be at least one and no greater than the resident-container limit (maximum 32). Containers have a 256-PID limit and a 512 MiB temporary filesystem. Idle eviction preserves named volumes, the native thread ID and login state. Containers start again on demand. When the resident limit is reached, the least recently used idle container is retired first; queued requests and recovery backoff do not pin containers. A turn holding a slot is never evicted just for being long-running. Detached background processes are not persistent jobs: save their results in the workspace and keep the turn active while they run.

Use `codex-discord resources` to inspect host memory, available filesystem capacity and running containers (CPU, memory and process counts). Add `--disk` to measure each channel's persistent state and workspace, including those retained after revocation. This uses a read-only disk scan that may take time for large workspaces. Missing stats are reported as unavailable. The report never deletes data. CPU and memory are capped per container by the existing launcher; disk space is monitored, not hard-quota limited. A single computation can still fill storage. Leave headroom for the OS, bridge, downloads and temporary rendering containers; administrative enrollment probes also consume resources.

Update global settings with `codex-discord config`, then use `codex-discord restart` when no work is active. The native harness controls turn duration and tool execution; there is no separate per-turn command-count limit. Ordinary mentions and the legacy `!research` alias use the same adaptive prompt, tools, progress reporting and recovery. No special long-task mode is required; provider limits still apply.

## Channels and conversations

`codex-discord add CHANNEL_URL` authenticates a workspace when necessary, verifies it and enrolls it. Re-adding an already verified workspace is idempotent. Explicitly enroll every channel or thread you intend to use. The bot must also have the necessary Discord permissions in that server and channel.

Access-policy changes are read live. Removal rejects new requests immediately and cancels work on the next maintenance pass; messages already being uploaded cannot be recalled. Re-enrollment preserves existing files and login state.

The per-channel model, reasoning effort and math setting can be changed by the owner from Discord. Supported reasoning effort names are `none`, `low`, `medium`, `high`, and `xhigh`, subject to provider support. The default is Sol with medium effort. `!new` starts a new native conversation, preserving the workspace.

In review mode, the requester receives a private draft and can type `!publish` or `!discard` in the originating channel. The default automatic mode needs no such commands. Only completed assistant messages are relayed; raw tool logs and internal reasoning are not sent to Discord.

### Renewing channel logins

Codex normally refreshes its ChatGPT credentials during use. If a session is revoked or can no longer refresh, sign in again on the Linux bot host. Each channel and thread has independent credentials. A `verified` entry in `codex-discord list` means the workspace passed its last runtime checks. It can still have an expired session. Repeating `add` for a verified workspace skips login. Removing a channel discards its pending request.

**One-time upgrade for existing hosts.** If `codex-discord help` lacks `reauth`, run `sudo bash install.sh` from the updated, trusted checkout on the host. This updates the root-owned launcher and the bridge together. An ordinary `./install.sh` update cannot replace that launcher. Schedule the upgrade when the bridge can restart.

Use the enrolled administrator account in an interactive terminal. Run `codex-discord list` to get the URL, then choose one command.

```sh
# One enrolled channel or thread
codex-discord reauth 'https://discord.com/channels/SERVER_ID/CHANNEL_ID'

# Every enrolled channel and thread, including any with working logins
codex-discord reauth --all
```

Open the displayed link in your browser and enter the one-time code for each workspace. Keep codes private. The command forces a new login and repeats the live sandbox and native-tool checks. It preserves enrollment, invoker policy, workspace files, conversation IDs, settings and pending requests. No service restart is needed for reauthentication.

The bridge releases idle containers on request. If a channel stays busy for 15 seconds, the command skips it with its existing verification intact. Once login starts, that channel stays unavailable until verification passes. A failed or interrupted login leaves it enrolled and marked `needs setup`. The `--all` command continues after individual failures and exits with a nonzero status, listing commands to retry just the affected channels. Ctrl+C cancels the remaining logins.

After verification, check `!status` in the channel. The requester or owner can use `!resume` to continue a saved request. For an idle channel, send a short mention to test a real response.

## Files and tools

To share a generated file, have Codex save it under `/workspace` and include a Markdown link such as `![Plot](/workspace/plot.png)` or `[Proof](/workspace/proof.lean)`. The bridge uploads referenced files. `!files plot.png` retrieves an existing file. Attachments are limited to 8 MiB each, 20 MiB and five files per completed assistant message. Incoming attachments are imported from the invoking message, the retained recent human discussion (up to 40 messages, subject to the context budget), and an explicitly replied-to message in the same discussion. Files are placed under `/workspace/uploads/MESSAGE_ID/`, with sanitized filenames prefixed by the attachment ID. Imports use only Discord attachment CDN URLs; they do not follow redirects, extract archives or execute files. The per-request budget is 25 MiB per file, 64 MiB total and ten files. Failed imports are reported to the model. Repeated explicit imports may create a new copy. Uploads persist until removed from the workspace; monitor disk consumption. The agent may need a suitable user-space parser for a particular file format.

Simple inline expressions use Unicode; display equations are rendered in a separate offline math container. Complex inline LaTeX cannot be typeset natively in standard Discord clients.

The agent can download software and install it under writable workspace paths. System-level packages require an administrator image rebuild and renewed verification. Lean, Lake and Mathlib are installed once in the shared channel image. Directly run `/usr/local/bin/lean Proof.lean` from the writable workspace (e.g. `import Mathlib.Data.Nat.Basic`); the wrapper supplies the cached library search paths and defaults to warnings as errors. Use `/usr/local/bin/lake` for project-specific builds. `codex-discord resources` shows the installed image’s Mathlib version label; it does not replace a live proof check. Prefer the shared toolchain before creating a workspace-local installation, which may otherwise duplicate the cache and fill disk or temporary storage. Increase `CODEX_DISCORD_MEMORY` to `4g` or more on a sufficiently large host for heavier imports, and keep concurrency within available RAM. A passing Lean invocation is not itself an audit that a proof is free of inappropriate axioms. The image build downloads the pinned Mathlib cache and performs an offline proof smoke test inside the actual Codex Bubblewrap permission profile, using disposable state without credentials. A previously built compatible image is reused when possible. Native-tool verification invokes the immutable image-side probe rather than relying on model-generated shell syntax. Lean and Lake run with their native executable and library lookup, using a fresh procfs in the inner PID namespace. The outer Podman container uses a private PID namespace and unmasked procfs so Bubblewrap can mount its own procfs. The probe verifies the namespace separation, checks that protected state, environment variables and file descriptors are inaccessible, checks the installation prefix and compiles a Mathlib proof before live promotion.

The shared image includes Debian TeX Live: pdfLaTeX, XeLaTeX, LuaLaTeX, latexmk, BibTeX, Biber, common mathematical and publisher packages, TikZ/PGFPlots, Beamer and PDF inspection tools (`pdfinfo`, `pdftotext`). It deliberately omits `texlive-full` and optional documentation packages. Build documents in `/workspace`, for example `latexmk -pdf -interaction=nonstopmode -halt-on-error main.tex`. For large temporary files, create a writable directory in `/workspace` and set `TMPDIR` to it. Do not install a second TeX distribution in a channel just to compile ordinary documents. Save and link the `.tex` and PDF outputs from the workspace. Image upgrades perform an offline sandbox PDF build with mathematics, a diagram and a Biber bibliography; `codex-discord resources` reports the image installation label. The installer reuses the existing Mathlib layers when adding LaTeX, but a host without UID shifting can still allocate a new remapped image and retain the rollback image, so allow additional disk headroom. The TeX data directory `/var/lib/texmf` is read-only in the inner sandbox; output and user caches belong in the writable workspace.


## Service lifecycle and updates

Routine commands are run from the administrator account that invoked `sudo bash install.sh`. The root-owned launcher delegates to the `codex` account using a per-operator sudoers entry for that launcher only. No password prompt or explicit sudo is required for these commands or routine application updates. The trusted operator can update the service-account code and edit its private configuration; this effectively grants control of the `codex` account, not root. The service account needs no sudo privileges and cannot administer the host. A direct root install does not enroll any non-root operator; run the installer through sudo from the intended administrator account to enroll it. To revoke that delegation, a host administrator can remove `/etc/sudoers.d/codex-discord-USERNAME` using sudo (this does not revoke any independent administrator privileges).

`codex-discord start` enables and starts the service. `stop` stops it without disabling automatic startup; `restart`, `status` and `logs` provide the corresponding administrative operations. The service survives terminal disconnection and starts at boot.

Unfinished turns are journaled privately before starting. The service restarts automatically after an unexpected exit, and requeues saved work when Discord reconnects. A lost app-server process, broken transport or unexpected failed/interrupted native turn also triggers recovery without restarting the bridge or unrelated channels. The same native conversation ID and workspace files are reused; the original request and latest saved steering direction are supplied as a continuation. Stale containers are cleaned up without removing named volumes, taking the channel lock to avoid conflicting with login or verification.

Each request has five automatic recovery attempts, with delays of 5, 15, 45, 120 and 300 seconds before the respective attempts. The attempt counter is written to disk before recovery starts, so repeated crashes or reboots cannot reset it. When that budget is exhausted the request stays saved, but automatic recovery pauses. `!status` reports its state; the requester or owner can use `!resume` to reset the recovery budget, or `!stop` to discard it. Successful completion clears the journal. Explicit cancellation and channel removal discard it and prevent further recovery. Startup and every recovery attempt recheck enrollment, sandbox verification, the originating message and the requester's Discord access. If the original message or access is gone, recovery is cancelled. New requests in that discussion wait until the saved turn has been resolved.

Recovery is at-least-once, not an exact process checkpoint. Shell processes and in-memory state do not survive a reboot or container crash; save intermediate files and design computations to be restartable. A crash between posting a message and recording completion can repeat a message or operation. Private drafts are still in-memory only. The first upgrade introducing this feature cannot recover pre-upgrade turns that were never journaled. `pending-turns/` contains private saved prompts; do not copy it into a source checkout.

From the trusted source checkout, `git pull --ff-only` followed by `./install.sh` updates the bridge. Only committed tracked source is transferred; uncommitted tracked edits are rejected. The Git checkout can stay private and owned by the operator. Run `sudo bash install.sh` only for initial host provisioning or an intentional update to the root-managed launcher or host setup. The installer runs the offline tests, validates the configuration, preserves the existing login, access policy, volumes and verified runtime files, and restarts the service if it was running. If the shared image does not yet include the pinned Mathlib release or the standard LaTeX installation, it builds a candidate before stopping the service, saves the old image and markers, and rechecks the previously verified enrolled channels using their existing logins. The disposable sandbox test must pass before stopping the service. The installer recognizes the previous restrictive procfs profile and switches the profile and launcher together with the image. Failed live re-verification restores the old image, profile, launcher and markers; if restoration itself fails, the service is left stopped for repair. No per-channel re-login is expected, except if the provider has revoked the session. Subsequent application-only updates do not rebuild the image. The final research-image overlay uses `--layers=false` and a single grouped copy of launcher/probe files, avoiding separate intermediate image commits for tiny changes while retaining parent layers. The expensive Mathlib build remains cached; compatible completed candidates and already installed TeX packages can be reused. All offline sandbox checks and live verification remain mandatory when changing the image. Hosts without UID shifting can still spend time and disk space creating the final remapped image. It refuses to overwrite an unrecognized installation or unexpectedly modified verified runtime. A private backup of the replaced bridge and service files is printed during an update. The image-switch backup also contains the old verification records and a separately tagged previous image. Restore the corresponding files, image and service settings together to roll back; a version without recovery support will not resume pending turns; do not delete the channel volumes.

## Container storage and maintenance

The shared research image is large (Mathlib and TeX Live). Check physical usage with `codex-discord resources --disk` and, on the host as the service account, `podman info --format '{{json .Store.GraphStatus}}'`. If `Supports shifting` is false, rootless Podman may physically copy the entire image to remap UIDs for `--userns=keep-id`, including separate copies for image candidates. `podman system df` may not account for these remapped copies. On successful image installation, the installer removes redundant candidate/cache tags and attempts non-forced removal of obsolete candidate images. Production, rendering, rollback images and all volumes are protected. Never use `podman system prune -a` or `podman volume prune` to clean this dedicated account: idle channels intentionally have unused images and volumes.

### Migrate an existing native OverlayFS installation

On the standard dedicated Debian installation (`/home/codex/.local/share/containers/storage`), a one-time migration can transfer the working production and rendering images and **all** named local volumes to a separate FUSE-backed store, without redownloading Mathlib. Make an independent backup of important research data first. Require at least 45 GiB free staging space, accessible `/dev/fuse`, the installed `fuse-overlayfs` package, no pending requests and no concurrent administration, builds or Podman operations. Run from a trusted source checkout on the host:

```sh
bash scripts/migrate-storage.sh migrate
```

This invokes the dedicated service account (using sudo to switch users, not to run the migration as root), temporarily stops the bot, copies and compares the volume contents/metadata, checks image IDs and UID shifting, and runs disposable Lean and per-channel direct isolation checks. It switches the user storage configuration only after those checks pass. No credentials are transmitted by the migration. It preserves the native conversation IDs and OAuth files, and does not change the sandbox configuration or firewall. It keeps the original store intact; older unused images and rollback images remain there, not in the replacement. The script refuses nonstandard storage layouts or custom volume drivers.

After the bot restarts, test both a normal response in each enrolled channel and a shared Lean/Mathlib proof. **Only then** explicitly delete the retired store to reclaim space:

```sh
bash scripts/migrate-storage.sh finalize
codex-discord resources
```

Finalization is irreversible for the old store, requires no unfinished turns, and briefly stops the service again. The new volumes remain intact. Do not start the old store after cutover: the new OAuth tokens or research state may have changed, so simply switching back can lose data or invalidate authentication. If migration fails before cutover, the original storage configuration is retained/restored and the previously running service restarted. Inspect the error; the failed staging store can be discarded with `bash scripts/migrate-storage.sh discard` **only while the old store is still active**. The script refuses to discard an activated store. If an interruption occurs during cutover or the newly activated service fails, keep both stores and seek recovery assistance rather than running `podman system reset` or changing `storage.conf` blindly. The migration is deliberately not automatic during routine application updates.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Bot is silent in a new channel | `codex-discord list`; check enrollment, Message Content Intent and Discord channel permissions. `!settings` tests routing without invoking Codex. |
| Device login fails | Use an interactive terminal; enable device-code authentication in ChatGPT account settings if required. |
| ChatGPT login expired or was revoked | Run `codex-discord reauth CHANNEL_URL` or [renew all channel logins](#renewing-channel-logins). |
| An enrolled workspace needs verification only | When idle, run `codex-discord add CHANNEL_URL` to verify it using its existing login. If the login has expired, use `codex-discord reauth CHANNEL_URL`. |
| Shell or web-search verification fails | Check the local diagnostic and container/firewall configuration. Do not relax isolation to make the probe pass. |
| No image attachment | Grant Attach Files permission and ask the bot to link a file in `/workspace`, or use `!files PATH`. |
| A request fails | `!status` and `codex-discord logs`; after the retry budget is exhausted, `!resume` retries or `!stop` discards it. The workspace remains available. |

For the threat model and limitations, see [SECURITY.md](../SECURITY.md).
