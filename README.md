# QuestLogBot-Fluxer

QuestLogBot-Fluxer connects [Fluxer](https://fluxer.app/) communities to [QuestLog](https://questlog.casual-heroes.com/) for finding groups, looking up games, tracking community activity, and sharing server updates. The bot is open source and self-hostable.

## Final Fantasy XIV

Run `!ff` for the in-chat tool menu, or open the [FFXIV tools on QuestLog](https://questlog.casual-heroes.com/ffxiv/tools/).

| In Fluxer | What it shows |
| --- | --- |
| `!ff gathering [item or zone]` | Active and upcoming timed gathering nodes. |
| `!ff ocean` | Upcoming Ocean Fishing routes and departures. |
| `!ff status [world or data center]` | FFXIV world status. |
| `!ff housing [world]` | Available housing plots on a world. |
| `!ff mb <item> \| [world]` | Market Board prices for a specific item and world. |
| `!ff resets` | Next daily and weekly resets. |
| `!ff collection`, `!ff mounts`, `!ff minions`, `!ff achievements` | Synced character collections and achievement progress. |
| `!ff deepdungeon`, `!ff fieldops`, `!ff tripletriad`, `!ff fc` | Personal dungeon, field operation, card collection, and tracked raid-clear progress. |
| `!ff jobs`, `!ff hunts`, `!ff pf`, `!ff apply` | Links to QuestLog’s job guides, Hunt Board, Party Finder, and Free Company application. |

Link your Fluxer account and Lodestone character on QuestLog for personal progress. The linked character’s world can also supply the default for housing and Market Board lookups.

### Scheduled FFXIV broadcasts

Configure destinations in **QuestLog Admin → Broadcasts**. In-chat commands work separately from the scheduled posts.

| Broadcast | Delivery options |
| --- | --- |
| Timed gathering | Edit one live board or post batched digests. Filter by expansion, gathering job, node type, or item. The board can show Just Spawned, Still Active, and Coming Up. |
| Ocean Fishing | Keep one live board with the current registration status and route details, or send individual registration alerts. |
| Daily and weekly resets | Show Just Reset and Next Reset on a live board, or use batched reset notifications. Enable daily, weekly, or both. |
| Lodestone maintenance | Route supported game-server and Lodestone maintenance notices to a configured Fluxer news channel through QuestLog. |

Gathering, Ocean Fishing, and reset delivery settings are configurable separately for Fluxer and Discord in deployments with the QuestLog timer relay. Pin a live board in its channel to keep it easy to find as QuestLog edits the message.

## QuestLog integration

| Where to manage it | What connects to Fluxer |
| --- | --- |
| **QuestLog profile and FFXIV character tools** | Link Fluxer for account-aware tools, Lodestone for FFXIV character progress, and Steam for opt-in Game Presence. |
| **Fluxer dashboard → LFG** | Set up server games and announcements, manage groups, review attendance and the calendar, and configure QuestLog Network LFG where enabled. Members use QuestLog to create a group or join a roster. |
| **Fluxer dashboard → Game Presence** | Choose a channel for opt-in playing-now cards. QuestLog can add session time, an active Journey and its shared objectives or progress where available, and Play Together links when the member enables them. |
| **Fluxer dashboard → Community tools** | Configure welcome messages, verification, XP and level roles, leaderboards, legacy points, flairs, reaction roles, moderation and audit logging, and channel stat trackers. The dashboard also provides server templates, role management, and message and embed tools. |
| **Fluxer dashboard → Discovery and creators** | Use IGDB game discovery, RSS feeds, and Twitch or YouTube live alerts. Manage featured creators, raffles, and community spotlights and nominations. |
| **Fluxer dashboard → Bridge** | Link authorized Fluxer and Discord channels for message and supported media relay. |
| **QuestLog Admin → Quest Control** | Link game-server instances to a community, choose notification channels and manager roles, and expose status and supported management actions backed by AMP. V Rising also has dedicated bot commands where configured. |

Features depend on the bot build, connected accounts, enabled integrations, and guild permissions. QuestLog’s site admin, guild dashboard, and member profile settings serve different roles.

## Game databases and tools

Run `!commands` for the game lookup menu.

| Command | Game | What you can look up |
| --- | --- | --- |
| `!dd2` | Dragon’s Dogma 2 | Database entries and map links where available. |
| `!er` | Elden Ring | Base-game database entries. |
| `!err` | Elden Ring Reforged | Database entries specific to Reforged. |
| `!ens` | Enshrouded | Wiki entries for crafting, NPCs, quests, and locations. |
| `!ms2` | Mortal Shell II | Weapons, shells, tarstones, items, and bosses. |
| `!r2` | Remnant 2 | Weapons, archetypes, traits, mods, mutators, and bosses. |
| `!nr` | No Rest for the Wicked | Gear, runes, gems, bosses, and world entries. |
| `!cd` | Crimson Desert | Gear, skills, companions, mounts, bosses, and world entries. |
| `!ff` | Final Fantasy XIV | Live tools and character progress trackers. |

## Commands

The default prefix is `!`. Start with `!help` for the bot’s command list.

| Command | Description |
| --- | --- |
| `!ping` / `!info` | Check bot latency or view bot information. |
| `!admin_help` | Show staff commands available to your role. |
| `!xp [@user]` | View your XP or another member’s XP. |
| `!leaderboard` | View the server XP leaderboard. |
| `!lfg` / `!lfglist` | Browse your server’s QuestLog groups or list active groups. |
| `!lfg create` | Open the server’s QuestLog page and select Create Group. |
| `!lfgjoin <id>` | Open QuestLog to join the specified group. |
| `!dd2 <name>` | Search Dragon’s Dogma 2. |
| `!er <name>` / `!err <name>` | Search Elden Ring or Elden Ring Reforged. |
| `!gs_status`, `!gs_players`, `!gs_serverinfo` | Check configured game servers, player lists, and instance details. |
| `!gs_start`, `!gs_stop`, `!gs_restart`, `!gs_backup` | Manage a linked game-server instance with the required permissions. |
| `!checkgames` / `!checkrss` | Run a game discovery or RSS check where configured. |
| `!reactionrole` / `!refreshtrackers` | Manage reaction roles or refresh configured channel trackers. |
| `!raffle`, `!cotw`, `!cotm` | Open the server raffle page or view the featured creator of the week or month. |
| `!nominate` / `!nominations` | Nominate a community member or view nominations. |
| `!heroshop` | Open the Hero Shop on QuestLog. |
| `!invite` | Request a QuestLog early-access code where enabled. |
| `!ban @user [reason]` / `!kick @user [reason]` | Ban or kick a member. |
| `!tempban @user <hours> [reason]` | Temporarily ban a member. |
| `!timeout @user <minutes> [reason]` | Time out a member. |

Moderation commands require the corresponding Fluxer permissions.

## Self-hosting

You’ll need a Fluxer bot application and token, and a MySQL database with the schema required by the features you plan to use. For QuestLog integrations, use your own authorized QuestLog configuration.

1. Clone this repository and set up a virtual environment. The example uses Python 3.11.

   ```sh
   git clone https://github.com/Casual-Heroes/QuestLogBot-Fluxer.git
   cd QuestLogBot-Fluxer
   python3.11 -m venv .venv
   . .venv/bin/activate
   python -m pip install -r requirements.txt
   cp .env.example .env
   ```

2. Set `FLUXER_BOT_TOKEN` and the `DB_*` values in `.env`. Review [`.env.example`](.env.example) for optional QuestLog URLs and integration credentials. Keep tokens, database passwords, and webhook credentials out of Git.
3. Add your bot application to a Fluxer server you manage. If you are provisioning a fresh bot database, review the [migration scripts](migrations/) for the features you intend to enable. QuestLog integrations also use tables owned by the QuestLog platform.
4. Start the bot with `python bot.py`, then run `!ping` in the server. Check the bot’s channel permissions and integration settings before testing announcements or a bridge.

For bridge builds with media conversion, install FFmpeg and make sure both `ffmpeg` and `ffprobe` are available on `PATH`. GIF-picker animations can be converted to looping GIFs. Uploaded videos stay videos, with compression available for supported oversized clips.

## Repository layout

| Path | Purpose |
| --- | --- |
| [`bot.py`](bot.py) | Starts the `fluxer.py` client and registers cogs. |
| [`config.py`](config.py) | Loads environment settings and configures database access. |
| [`cogs/`](cogs/) | Commands, event handlers, and scheduled integrations. |
| [`webhooks/`](webhooks/) | QuestLog webhook delivery helpers. |
| [`migrations/`](migrations/) | Scripts for provisioning bot tables. |
| [`tests/`](tests/) | Regression tests for commands and integrations. |

The bot uses `fluxer.py` for Fluxer gateway and REST access. A QuestLog deployment can share MySQL with the [QuestLog web platform](https://github.com/Casual-Heroes/QuestLog) and the [Discord bot](https://github.com/Casual-Heroes/QuestLogBot).

## License

[GNU Affero General Public License v3.0](LICENSE). If you modify the bot and let users interact with it over a network, the license requires offering those users the corresponding source of your modified version at no charge.
