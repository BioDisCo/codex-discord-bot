# Codex Discord Bot

Bring [Codex](https://openai.com/codex/) into your Discord conversations. Each authorized channel or thread gets its own persistent conversation and isolated Linux workspace.

Ask questions, search the web, run experiments, write and check proofs, generate plots, or delegate longer research tasks. The bot uses Codex's native tools through the [app-server protocol](https://developers.openai.com/codex/app-server/), with ChatGPT sign-in instead of an API key.

## Features

- **Collaborative conversations:** participants can discuss a problem and bring Codex into the discussion by mentioning the bot.
- **Persistent workspaces:** independent conversations and files for each enrolled channel or thread, across multiple Discord servers.
- **Research tools:** native web search and shell execution, Python's scientific stack, C/C++, Node.js, Z3, Lean 4 with precompiled Mathlib, and TeX Live for research documents.
- **Long-running tasks:** progress messages, steering, interruption and automatic crash/restart recovery.
- **File exchange:** upload papers, datasets and source files for analysis; receive generated plots, documents and code. Display equations are rendered locally.

## Installation

Use a dedicated Linux host with Git, systemd and public IPv4 connectivity. Initial provisioning requires a host administrator; subsequent application updates are unprivileged. The installer targets Debian 13. A separate machine or VM is recommended; do not install on a host containing sensitive personal or institutional data. See the [security model](SECURITY.md) before deploying.

**1. Create a Discord bot.** In the [Developer Portal](https://discord.com/developers/applications), create an application, enable **Message Content Intent**, generate a bot token and invite the bot to your server with the `bot` scope. Grant View Channels, Read Message History, Send Messages, Send Messages in Threads and Attach Files. Do not grant Administrator. Restrict its channel visibility using Discord permissions.

**2. Install.** Review the source before provisioning the host. This one-time step installs the host prerequisites and firewall, creates the service account, builds the shared research image and enrolls your administrator account.

```sh
git clone https://github.com/BioDisCo/codex-discord-bot.git
cd codex-discord-bot
sudo bash install.sh
```

Lean 4, Lake, the precompiled Mathlib cache and TeX Live (including latexmk and Biber) are included by default. Allow substantial disk space and memory; see [host requirements](docs/operations.md#host-requirements).

The installer authorizes the administrator who ran it through sudo to run routine `codex-discord` commands directly. The bot itself always runs as the unprivileged `codex` service account.

**3. Configure the bot.** Edit the private configuration created by the installer:

```sh
codex-discord config
```

```dotenv
DISCORD_BOT_TOKEN=your_bot_token
DISCORD_OWNER_ID=your_discord_user_id
PUBLISH_MODE=auto
```

Find your user ID by enabling Discord's Developer Mode and choosing **Copy User ID** from your profile. Keep the bot token private.

**4. Add a channel and start the bot.** Copy the channel's URL from Discord and substitute it below.

```sh
codex-discord add 'https://discord.com/channels/SERVER_ID/CHANNEL_ID'
codex-discord start
```

Follow the ChatGPT device-login prompt. Enrollment runs live sandbox, credential-isolation and native-tool checks; do not proceed if verification fails. The service runs independently of your terminal.

## Usage

Mention `@Codex` in an enrolled channel for anything from a quick question to a sustained research investigation. Codex adapts its work to the request and posts meaningful progress during longer tasks. No special research command is necessary. For example:

> @Codex Plot y = sin(x) and attach the PNG.

> @Codex Investigate the conjecture above, search the literature and test small cases computationally.

> @Codex Formalize the lemma in Lean with Mathlib, check the proof and attach the `.lean` file.

> @Codex Write a LaTeX note about the theorem, compile it and attach the PDF and `.tex` file.

| Discord command | Action |
| --- | --- |
| `@Codex …` | Ask a question, delegate an investigation, or steer an active turn. |
| `!steer …` | Redirect ongoing work. |
| `!status` / `!stop` | Inspect progress / interrupt and cancel automatic recovery. |
| `!resume` | Retry an interrupted request if automatic recovery could not start it. |
| `!files PATH` | Retrieve a file from the channel's workspace. |
| `!settings` | Show the current channel settings. |
| `!model sol` / `!model astra` | Select the model (owner only). |
| `!effort high` | Set reasoning effort (owner only). |
| `!math on` / `!math off` | Toggle equation rendering (owner only). |
| `!new` | Start a new conversation, keeping workspace files (owner only). |
| `!help` | Show available commands. |

### Working with files and long tasks

Attach files to a message mentioning Codex, or mention Codex after uploading them. Reply to an older upload to include it explicitly. Files are downloaded into the originating discussion’s `/workspace/uploads/` directory; Codex can inspect them using its native tools. Upload limits are 25 MiB per file, 64 MiB total and ten files per request. No client plugin is needed.

Unfinished turns are saved before execution. If Codex crashes, a turn fails, or the service restarts, the bot automatically attempts to recover the same conversation and workspace. Five attempts with increasing delays are allowed before pausing; `!resume` resets that recovery budget. `!stop` cancels recovery. Recovery is not a suspended Linux process: checkpoint long computations to disk, and expect occasional repeated work or messages after a crash.

## Administration

Run the following commands from your usual administrator account; there is no need to switch to the service account. Add channels from any server to which the bot has been invited. Each new workspace has an independent device login. Adding and removing channels does not require restarting other conversations.

```sh
codex-discord add CHANNEL_URL
codex-discord remove CHANNEL_URL
codex-discord list
codex-discord status
codex-discord resources
codex-discord logs
```

Enroll threads explicitly using their own URLs. Removing a channel revokes access without deleting its research files or conversation. New installations use `all`: any human participant in an explicitly enrolled discussion can invoke Codex. Before enrolling a channel, run `codex-discord invokers owner` if you want owner-only invocation or your account does not permit shared use. Use `codex-discord invokers all` to enable collaborative invocation again. Updates preserve the existing invocation policy. The software does not grant account-sharing rights.

If ChatGPT asks you to sign in again, run **one** of these commands in an interactive terminal on the bot host. Use `--all` only when every enrolled channel needs a fresh login.

```sh
codex-discord reauth CHANNEL_URL
codex-discord reauth --all
```

Follow each device prompt and wait for live verification. Other channels stay online. Conversations, files and saved requests are retained. Check `!status` in Discord and use `!resume` for paused work. See [renewing channel logins](docs/operations.md#renewing-channel-logins) for retries and the one-time launcher upgrade.

Update from your administrator-owned, trusted Git checkout (active turns are interrupted and recovered by the new service; finish them first if exact continuity matters). The installer sends the committed source to the unprivileged service account; it needs no explicit sudo or password:

```sh
git pull --ff-only
./install.sh
```

Changing root-managed host components or the installed delegation launcher still requires an administrator. See [operations](docs/operations.md#service-lifecycle-and-updates).

By default, idle containers stop automatically after ten minutes, retaining their files, conversation and authentication. Active tasks are not interrupted by idle eviction. Use `codex-discord resources --disk` to inspect persistent storage as well as running containers. Fresh hosts prefer fuse-overlayfs to avoid large UID-remapped image copies. Existing native-overlay installations can migrate using the [storage maintenance guide](docs/operations.md#container-storage-and-maintenance).

See [configuration and operations](docs/operations.md) for resource limits, deployment details and troubleshooting.

## Development

```sh
PYTHONPATH="$PWD:$PWD/bridge" python3 -m unittest discover -s tests -v
```

The repository separates the Discord bridge, container images, deployment scripts and offline tests. No credentials or live Discord connections are required to run the tests.

This is an experimental, independent integration, not an official OpenAI or Discord product. Provider entitlements and limits apply. See [security and limitations](SECURITY.md); the fresh-host installation and Lean image build have not been independently validated end to end.
