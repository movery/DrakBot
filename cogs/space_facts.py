import datetime
import logging
import os
import random
import zoneinfo

import discord
from discord.ext import commands, tasks

log = logging.getLogger(__name__)

_EST = zoneinfo.ZoneInfo("America/New_York")

SPACE_FACT_CHANNEL = os.getenv("SPACE_FACT_CHANNEL", "minerals")
POST_TIME = datetime.time(hour=9, minute=0, tzinfo=_EST)

SUBJECTS = [
    "Jupiter", "the Moon", "Mars", "Saturn's rings", "the Sun", "Venus",
    "the Milky Way", "black holes", "Neptune", "comets", "the asteroid belt",
    "Pluto", "Mercury", "Uranus", "the International Space Station",
]

MATERIALS = [
    "cheese", "compressed cotton candy", "recycled soda cans", "solid maple syrup",
    "leftover packing peanuts", "fossilized bubble wrap", "hardened marshmallow",
    "space glitter", "expired gelatin", "unsold Halloween candy",
]

CONSEQUENCES = [
    "tides taste faintly sweet", "compasses point toward the nearest bakery",
    "astronauts gain weight just by looking at it", "radio signals bounce back as elevator music",
    "it smells like a birthday party from orbit", "migratory birds keep flying the wrong way",
    "satellite photos always come out slightly blurry",
]

NUMBERS = list(range(2, 97))

TIME_UNITS = ["minutes", "hours", "Tuesdays", "sneezes", "microwave cycles", "coffee breaks"]

MUNDANE_THINGS = [
    "a load of laundry", "a pizza to bake", "a commercial break",
    "a cat nap", "a kettle to boil", "a crossword puzzle",
]

DISCOVERERS = [
    "an intern using a kitchen strainer", "a retired librarian with binoculars",
    "a raccoon that wandered into the observatory", "a group of confused pigeons",
    "a toddler pointing at the sky", "a night-shift security guard on a smoke break",
]

BANKS = {
    "subject": SUBJECTS,
    "material": MATERIALS,
    "consequence": CONSEQUENCES,
    "number": NUMBERS,
    "time_unit": TIME_UNITS,
    "mundane_thing": MUNDANE_THINGS,
    "discoverer": DISCOVERERS,
}

TEMPLATES = [
    ("{subject} is actually made entirely of {material}, which is why {consequence}.",
     ["subject", "material", "consequence"]),
    ("{subject} completes one full orbit every {number} {time_unit} — about the same "
     "time it takes to finish {mundane_thing}.",
     ["subject", "number", "time_unit", "mundane_thing"]),
    ("{subject} was recently found to be completely hollow, first noticed by {discoverer}.",
     ["subject", "discoverer"]),
    ("Gravity on {subject} is exactly {number} times stronger on Tuesdays, according to {discoverer}.",
     ["subject", "number", "discoverer"]),
]


def generate_fact(rng: random.Random | None = None) -> str:
    """Build one nonsense "space fact" by filling a random template from word banks.

    Accepts an optional `random.Random` so tests can seed it for reproducible output.
    """
    rng = rng or random
    template, keys = rng.choice(TEMPLATES)
    values = {key: rng.choice(BANKS[key]) for key in keys}
    return template.format(**values)


class SpaceFactsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.post_daily_fact.start()

    def cog_unload(self):
        self.post_daily_fact.cancel()

    @tasks.loop(time=POST_TIME)
    async def post_daily_fact(self):
        fact = generate_fact()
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
