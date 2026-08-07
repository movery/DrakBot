# DrakBot — Claude Guide

## Running the Bot

Always use the virtual environment. The launcher is the intended entry point — it enforces a single instance (advisory file lock on `drakbot.lock`), sets up per-run logging under `logs/`, and verifies `DISCORD_TOKEN` before connecting:
```bash
source .venv/bin/activate && python launcher.py
```

`python main.py` still works for quick dev (it falls back to discord.py's own console logging), but it does **not** take the single-instance lock — only `launcher.py` does.

**Important:** When restarting, kill existing processes first in a separate command, then start fresh. Combining kill and start in a single shell command causes the shell to kill itself before the new bot launches:
```bash
# Step 1 — kill
kill $(ps aux | grep "[p]ython /home/movery/DrakBot/\(launcher\|main\).py" | awk '{print $2}') 2>/dev/null; true
# Step 2 — start (separate command)
source .venv/bin/activate && python launcher.py
```

Multiple instances connecting with the same token will race to handle interactions — old instances must be cleared before starting a new one. The launcher's lock prevents a second launcher from starting, but a stale `main.py` process must still be killed manually.

## Architecture

### Cogs
Each feature lives in its own file under `cogs/`. Every cog must be registered in `main.py`'s `setup_hook()`:
```python
await bot.load_extension("cogs.my_feature")
```
Each cog file must expose an `async def setup(bot)` function that calls `await bot.add_cog(...)`.

### Database (`db.py`)
Raw `sqlite3` — no ORM. All DB access goes through `db.py`. The `bullets` table is the single persistent store:

```
bullets(guild_id, user_id, amount, nickname, last_daily)
```

**SQLite migration note:** `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` is not supported on the installed SQLite version. Use a `PRAGMA table_info` check instead:
```python
columns = [row[1] for row in conn.execute("PRAGMA table_info(bullets)").fetchall()]
if "my_column" not in columns:
    conn.execute("ALTER TABLE bullets ADD COLUMN my_column TEXT")
```

### Slash Commands
All commands use `discord.app_commands` on `commands.Cog` subclasses. Commands are synced to Discord via `bot.tree.sync()` in `on_ready`. After adding a new command, Discord can take up to a minute to propagate it to clients.

### In-memory vs. Persistent State
- **Persistent** (survives restart): store in SQLite via `db.py`
- **Ephemeral** (lost on restart): plain Python dicts/sets on the cog instance — used for active deathroll games, pending challenges, flee mode target, stream guard join times

## Key Patterns

### Admin permission check
```python
BULLET_ADMIN_ROLE = os.getenv("BULLET_ADMIN_ROLE", "")
discord.utils.get(interaction.user.roles, name=BULLET_ADMIN_ROLE) is not None
```

### Discord UI Views
- `timeout=None` — buttons never expire but state is lost on restart (no persistence)
- `timeout=N` — discord.py resets the timer after each button interaction
- Always call `self.stop()` when a view is done to cancel pending timeouts
- Store `self.message` on the view to allow `on_timeout` to edit the original message

### Static data (`data/`)
`data/space_facts.json` holds the space-facts list — a flat JSON array of strings, each a real,
verified space fact curated for sounding too strange to be true. `cogs/space_facts.py` loads it
once at import time into `FACTS`; `fact_for_day()` shuffles the index order with a fixed seed and
picks by day-of-cycle, so every fact is shown once before any repeat instead of a plain random
choice that could repeat soon.

### Scheduled posting (`discord.ext.tasks`)
`cogs/space_facts.py` is the only cog on a recurring schedule rather than a slash command
or event listener. Pattern: `@tasks.loop(time=datetime.time(hour, minute, tzinfo=...))` on a
cog method, `.start()` in `__init__`, `.cancel()` in `cog_unload`, and a
`@loop.before_loop` that awaits `bot.wait_until_ready()` so it doesn't fire before the
gateway connection (and guild cache) is ready.

### Ephemeral error replies in button handlers
```python
await interaction.response.send_message("Error message", ephemeral=True)
return
```
Do not call `self.stop()` on recoverable errors — the user should still be able to interact with the view.

## Environment Variables

| Variable | Purpose |
|---|---|
| `DISCORD_TOKEN` | Bot token |
| `BULLET_ADMIN_ROLE` | Role name that gates admin commands |
| `DAILY_BULLET_AMOUNT` | Bullets granted per `/daily` claim (default: 5) |
| `STREAM_GUARD_ENABLED` | `true` to auto-disconnect early streamers (default: false) |
| `SPACE_FACT_CHANNEL` | Channel name the daily false space fact posts to (default: minerals) |

## Testing

Tests live in `tests/` and use the stdlib `unittest` module (no extra dependencies). Run them with:
```bash
source .venv/bin/activate && python -m unittest discover -s tests
```

- `tests/test_db.py` — characterization tests for every `db.py` function, run against a throwaway SQLite file (`db.DB_PATH` is repointed in `setUp`).
- `tests/test_deathroll.py` — pure message builders and the in-memory game/pending state tracking on `DeathrollCog`.
- `tests/test_blackjack.py` — the pure `blackjack_engine` (totals, dealer S17, naturals, double, insurance, split/re-split/DAS) plus the blackjack `db.py` functions. The engine draws from the front of its shoe, so tests fix the draw order via `_test_shoe`.
- `tests/test_space_facts.py` — the pure `fact_for_day` rotation logic in `cogs/space_facts.py` (deterministic per date, covers every fact once per cycle) and a duplicate check on `data/space_facts.json`.

When changing `db.py` or deathroll state logic, run the suite first to capture a green baseline, then again after the change. Discord interaction handlers are not unit-tested (they require heavy mocking) — verify those by running the bot.

## Cogs Overview

| File | Key responsibility |
|---|---|
| `cogs/bullets.py` | `/arm`, `/disarm`, `/shoot`, `/trade`, `/ammo` |
| `cogs/daily.py` | `/daily` — once-per-calendar-day bullet grant (resets midnight EST) |
| `cogs/flee.py` | `/flee` — moves other users out of a designated user's voice channel |
| `cogs/deathroll.py` | `/deathroll` — bullet gambling game with Discord UI buttons |
| `cogs/blackjack.py` | `/blackjack`, `/blackjack-leaderboard` — solo blackjack vs the dealer for bullets |
| `cogs/stream_guard.py` | Disconnects users who stream within 5s of joining voice |
| `cogs/space_facts.py` | Posts a real, unbelievable-sounding "space fact" daily at 9am EST to the `SPACE_FACT_CHANNEL` channel |

### Blackjack (`cogs/blackjack.py` + `blackjack_engine.py`)
Pure game logic lives in the discord-free `blackjack_engine.py` (so it is unit-tested
directly); the cog is only the Discord UI, bullet escrow, and persistence. House rules are
fixed: 6-deck shoe with a continuous shuffler (a fresh shuffled shoe per round — nothing to
count), 3:2 blackjack (floored, since bullets are integers), dealer stands on soft 17,
dealer peeks on an Ace/ten up-card, double on any first two cards, double-after-split,
split/re-split up to four hands, split aces get one card and can't re-split, insurance on a
dealer Ace, and **no surrender**. Minimum buy-in is 5 bullets.

Bullets are escrowed like deathroll: the base bet is deducted up front and each
double/split/insurance deducts more, with the running total stored in `blackjack_games.escrow`
so an interrupted round is fully refunded by `db.recover_blackjack_games()` on startup.
