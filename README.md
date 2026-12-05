# Codex Discord Bot

A self-hosted Discord research assistant using the native **Codex app-server** and ChatGPT sign-in, rather than a separate API key. Each explicitly enrolled Discord channel or thread has its own persistent Codex conversation, rootless Podman container, and Linux research workspace. The bridge forwards completed assistant messages and workspace artifacts, not raw tool logs or hidden reasoning.

**Status: v6.2 preview.** Developed for a dedicated Debian VPS and the Codex 0.174.0 protocol. Offline tests exercise protocol handling, access controls and artifact export. A live verification is required for every new workspace. The consolidated installer has not been live-tested on a fresh machine. This is not an official OpenAI or Discord integration.

## Quick start (existing v6 / v6.1 installation)

From a trusted checkout on the VPS, as your SSH administrator (not the bot user):

```sh
sudo bash install.sh
sudo codex-discord list
```

This runs the offline tests, checks that the verified runtime files are unchanged, backs up the old bridge and service, installs the consolidated bridge and restarts the service once. Finish or stop active turns before upgrading. Existing tokens, verification records, invocation policy, channel volumes and native conversation IDs are preserved. No image rebuild or device login is needed if the existing runtime matches. An unexpected local runtime modification causes the upgrade to stop rather than overwrite it.

The old v5 tool loop, old `access.py` command-line interface, and duplicate README are no longer part of this source distribution. Only after confirming the upgraded bot works, optionally archive old local code (no volumes are removed):

```sh
sudo codex-discord archive-legacy
```

Private rollback backups remain under `/home/codex/discord-bot`. Do not publish that deployed directory or its backups.

## Add or remove a channel

Invite the same Discord bot into the desired server. Grant it access to the channel, copy the channel URL from Discord, then run on the VPS:

```sh
sudo codex-discord add 'https://discord.com/channels/SERVER_ID/CHANNEL_ID'
```

One command authenticates via the existing ChatGPT subscription if needed, runs the live sandbox/shell/search verification, and adds the channel to the allowlist. Open the device login link in your own browser; do not share the login code. For a previously verified workspace, the command only updates the allowlist. No service restart is needed.

```sh
sudo codex-discord list
sudo codex-discord remove 'https://discord.com/channels/SERVER_ID/CHANNEL_ID'
sudo codex-discord invokers owner  # owner-only
sudo codex-discord invokers all    # all human members of enrolled channels, if provider terms permit
sudo codex-discord status
sudo codex-discord logs
```

An explicitly enrolled thread is treated as its own channel. Parent-channel authorization does not automatically authorize all threads; enroll a thread using its own URL. Previously verified threads can be enrolled without a new login. Guilds are not blanket-authorized. Channel removal rejects new requests immediately and cancels existing work on a maintenance pass; in-flight messages/uploads cannot be recalled. It preserves the conversation, files and login for later re-enrollment. No unrelated channel is interrupted by ordinary access changes.

Each workspace uses a separate device-login state; the code does not copy/share a writable OAuth token across channel instances. Subscription limits and account/workspace terms still apply. Allow other users to invoke the agent only under a provider-authorized subscription or workspace arrangement; this software does not confer account-sharing rights.

## New installation on a dedicated Debian VPS

Recommended: Debian 13, systemd, SSH administrator with sudo, at least 4 GiB RAM for light use, 8 GiB or more for Lean, sufficient SSD space, public IPv4 connectivity. Review the source before running the root installer. Use a separate machine with no personal or institutional credentials. The installer uses a dedicated `codex` Linux user, not your administrator account.

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create a bot, enable **Message Content Intent**, and invite it to the private server using the `bot` scope. Grant View Channels, Read Message History, Send Messages, Send Messages in Threads and Attach Files. Do not grant Administrator. Restrict its channel visibility at the Discord role level too.
2. Clone this source repository into your administrator's home directory (never into the deployed runtime directory). Run the installer:

   ```sh
   git clone https://github.com/BioDisCo/codex-discord-bot.git
   cd codex-discord-bot
   sudo bash install.sh
   ```

   To include prebuilt Lean 4 / Mathlib during the initial image build, use `sudo bash install.sh --with-lean` instead. The optional build uses Lean/Mathlib v4.36.0 and requires substantial RAM and disk. It has not been tested end-to-end by the author. The base image includes Bash, Python, NumPy, SciPy, SymPy, NetworkX, matplotlib, Node.js, C/C++, Z3 and common utilities. A native v6 upgrade reuses your existing image, including Lean if present.
3. Set the token and owner ID. The owner ID is your own Discord user ID, available from Discord's developer mode or **Copy User ID**. The installer creates a private config with placeholders:

   ```sh
   sudo -H -u codex nano /home/codex/discord-bot/bot.env
   ```

   ```dotenv
   DISCORD_BOT_TOKEN=replace_with_your_bot_token
   DISCORD_OWNER_ID=replace_with_your_user_id
   PUBLISH_MODE=auto
   ```

4. Enroll the first channel using `sudo codex-discord add 'https://discord.com/channels/SERVER_ID/CHANNEL_ID'`. Complete device authentication in your browser. If necessary, enable ChatGPT device-code authentication in account security settings. Do not proceed unless the command reports native shell/search verification success.
5. Start the bridge permanently:

   ```sh
   sudo systemctl --user --machine=codex@.host enable --now codex-discord.service
   sudo codex-discord status
   ```

The root installer sets up a UID-scoped nftables egress policy, rootless Podman, Python dependencies, math renderer, user systemd service and the administration command. It probes the rootless network path before allowing a fresh deployment. Do not disable sandboxing or bypass a failed verification. It deliberately refuses to overwrite a pre-v6 installation; migrate such installations to v6 first.

## Use in Discord

| Command | Behavior |
| --- | --- |
| `@Codex …` | Start a native conversation turn; mention again to steer the active turn. |
| `!research …` | Start a long-running turn; meaningful completed assistant messages appear as progress. |
| `!steer …` | Redirect ongoing work. |
| `!status` | Elapsed time, phase and completed tool count. |
| `!stop` | Interrupt your own active turn (or any turn if owner). Files and conversation remain. |
| `!files PATH` | Attach a workspace file, e.g. `!files sine.png`. |
| `!settings` | Current model, reasoning effort, math and publication settings. |
| `!model sol` / `!model astra` | Owner only; change model per discussion. |
| `!effort none` / `low` / `medium` / `high` / `xhigh` | Owner only; set reasoning effort. |
| `!math on` / `!math off` | Owner only; toggle local display-equation images. |
| `!new` | Owner only; start a new native conversation, preserving files. |
| `!help` | Command summary. |

For example, `@Codex Plot y = sin(x) and attach the PNG` will invoke the native research tools and upload the file if the model references it with a Markdown link under `/workspace`. Simple inline math is Unicode; display math is rendered locally between paragraphs. The attachment limit is 8 MiB per file, 20 MiB and five files per completed assistant message. Artifacts and user files may contain sensitive data: everything published goes to the originating Discord channel. Incoming ordinary human messages are included as text, but incoming Discord attachments are not automatically imported. Discord is not a private local scratchpad.

`PUBLISH_MODE=auto` posts directly. Optional `review` mode sends a draft privately to the requester (`!publish` / `!discard` in the channel). It is not required for normal use. Model settings and files are retained independently per channel. Model and tool availability depend on account entitlements.

## Configuration and runtime

Only the deployed configuration files are edited in normal operation:

- `bot.env`: token, owner, global settings; example in the repository. No server/channel IDs here.
- `channels.json`: allowlist and invocation policy, managed by `codex-discord`.

Default resource settings are one active inference across the VPS, two resident channel containers, 2 GiB and 2 CPUs per container, 256 PIDs, 512 MiB temporary filesystem. Optional `V6_MAX_ACTIVE`, `V6_MAX_LIVE`, `V6_MEMORY`, `V6_CPUS`, `V6_IDLE_SECONDS` in `bot.env` control these defaults; restart for global settings changes. A workspace is lazily started and its idle process can be evicted without deleting named volumes. There is no custom per-turn command-count limit. Native provider/harness limits and host resources apply. Files and native conversation pointers survive restarts; **interrupted jobs do not automatically resume** after service or VPS restart. Monitor disk use: persistent volumes do not have a hard quota. Software can be downloaded and installed in writable workspace paths; system packages require an administrator image rebuild and fresh verification. There is no privileged `apt` inside the agent.

## Security model and limitations

- Rootless Podman, no capabilities, no privilege escalation, read-only root filesystem, separate named state and work volumes; no host-home, SSH-agent, Discord-token or Podman-socket mount.
- Native Bubblewrap permission allowlist hides `/state` credentials and history from executed commands, except for the helper directory needed by the sandbox. Approval escalation requests are denied. Local Codex memories, apps, plugins and subagents are disabled.
- The root-owned nftables service restricts the entire `codex` UID from private, local, link-local/reserved IPv4 destinations and IPv6, allowing public IPv4 internet and a narrow DNS exception. It does not modify incoming SSH rules. It is not a general-purpose data-loss prevention system. Host routes, unusual networking, publicly addressed private services and kernel/container bugs need separate assessment. Do not flush these rules while agents run.
- Each channel's device login and live verification is independent. Verification checks credential and canary invisibility, workspace writes, Python, public HTTPS, and actual native shell/web-search events. These are targeted checks, not a complete security audit. They do not prove that server-side personalization is absent. Test with disposable canaries if using an account with personal history, and consider a separate authorized account for shared work.
- Web content, collaborators and downloaded software are untrusted; prompt injection, harmful network traffic and disclosure of research material remain possible. Public internet uploads are possible from executed programs. Restrict use to trusted collaborators and explicitly authorized projects. Use review mode if public replies need human approval.
- The bridge supports explicit workspace file export only; symlinks, traversal and conventional credential paths are blocked. This does not detect every secret stored in a research file.

The installed v6 runtime files are intentionally not changed by a bridge-only upgrade. Existing verification records attest the original config, launcher and app-server client bytes, not a complete security proof. Reverify if the runtime, container image, firewall or isolation assumptions change. If a previously verified environment needs a new check, first interrupt work, revoke its access, wait for the instance to stop, and have the local administrator run `v6/channelctl.py verify` as the dedicated user, then `codex-discord add` again. Never work around a failed check with `danger-full-access`, privileged containers or shared credential volumes.

## Development and publishing

Run offline tests (mock native app-server, no Discord/OpenAI credentials needed):

```sh
PYTHONPATH="$PWD:$PWD/v6" python3 -m unittest discover -s v6 -p 'test_*.py' -v
```

GitHub Actions runs the same tests. The native protocol is documented at <https://developers.openai.com/codex/app-server/>. Python sources and the scripts are standard editable files; `v6/` retains its name for compatibility with the deployed state and verification records. Runtime state stays on the VPS, outside the Git checkout. Never commit `bot.env`, `channels.json`, state/verification records, backups or exported volumes; `.gitignore` is defense in depth, not a substitute for checking `git diff --cached`.

For a bridge-only upgrade, run `git pull` on a trusted administrator checkout, inspect changes, and use `sudo bash install.sh` when idle. If this upgrade fails after stopping the service, the installer prints the private backup directory. Restore its bridge/config files and systemd unit/drop-ins as the `codex` user, reload systemd, and start the previous service. Do not delete the channel volumes to roll back. After archiving legacy files, retain their backup if you still need an older pre-v6 service.
