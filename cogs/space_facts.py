import datetime
import json
import logging
import os
import random
import zoneinfo
from pathlib import Path

import discord
from discord.ext import commands, tasks

log = logging.getLogger(__name__)

_EST = zoneinfo.ZoneInfo("America/New_York")

SPACE_FACT_CHANNEL = os.getenv("SPACE_FACT_CHANNEL", "minerals")
POST_TIME = datetime.time(hour=9, minute=0, tzinfo=_EST)

FACTS_PATH = Path(__file__).resolve().parent.parent / "data" / "space_facts.json"

# The shuffle seed only decides the *order* facts rotate in, not which facts
# exist, so it can be a fixed constant without needing to be configurable.
_ROTATION_SEED = 1234


def load_facts(path: Path = FACTS_PATH) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fact_for_day(facts: list[str], date: datetime.date, seed: int = _ROTATION_SEED) -> str:
    """Deterministically pick that day's fact so every fact is shown once before
    any repeat, rather than a plain random choice which could repeat soon.

    The list is shuffled once (with a fixed seed) into a fixed day-order, then
    indexed by the day count since an epoch, wrapping around after a full cycle.
    """
    if not facts:
        raise ValueError("facts list is empty")
    order = list(range(len(facts)))
    random.Random(seed).shuffle(order)
    day_index = date.toordinal() % len(facts)
    return facts[order[day_index]]


FACTS = load_facts()


class SpaceFactsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.post_daily_fact.start()

    def cog_unload(self):
        self.post_daily_fact.cancel()

    @tasks.loop(time=POST_TIME)
    async def post_daily_fact(self):
        fact = fact_for_day(FACTS, datetime.datetime.now(_EST).date())
        for guild in self.bot.guilds:
            channel = discord.utils.get(guild.text_channels, name=SPACE_FACT_CHANNEL)
            if channel is None:
                continue
            try:
                await channel.send(f"🪐 **Space Fact of the Day:** {fact}")
            except discord.HTTPException as exc:
                log.warning("failed to post space fact in %s: %s", guild, exc)

    @post_daily_fact.before_loop
    async def before_post_daily_fact(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(SpaceFactsCog(bot))
