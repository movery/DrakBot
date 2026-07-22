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

# All grammatically singular so templates can conjugate verbs ("is", "completes")
# without needing separate plural forms.
SUBJECTS = [
    "Jupiter", "the Moon", "Mars", "Saturn's ring system", "the Sun", "Venus",
    "the Milky Way", "the average black hole", "Neptune", "the average comet",
    "the asteroid belt", "Pluto", "Mercury", "Uranus", "the International Space Station",
    "Io", "Europa", "Titan", "the Kuiper Belt", "the Oort Cloud", "a shooting star",
    "the Andromeda Galaxy", "the aurora borealis", "the cosmic microwave background",
    "a quasar", "Halley's Comet", "the Great Red Spot", "a solar eclipse", "the Perseids",
]

MATERIALS = [
    "cheese", "compressed cotton candy", "recycled soda cans", "solid maple syrup",
    "leftover packing peanuts", "fossilized bubble wrap", "hardened marshmallow",
    "space glitter", "expired gelatin", "unsold Halloween candy", "gummy bears",
    "decommissioned trampolines", "snow cone syrup", "static cling", "expired sunscreen",
    "packing tape residue", "a discontinued breakfast cereal", "novelty erasers",
    "glow stick fluid", "leftover holiday tinsel",
]

CONSEQUENCES = [
    "tides taste faintly sweet", "compasses point toward the nearest bakery",
    "astronauts gain weight just by looking at it", "radio signals bounce back as elevator music",
    "it smells like a birthday party from orbit", "migratory birds keep flying the wrong way",
    "satellite photos always come out slightly blurry", "pigeons refuse to fly anywhere near it",
    "GPS units briefly start speaking in rhyme", "houseplants lean toward it at night",
    "nearby vending machines dispense a free snack", "phone batteries last exactly 3% longer",
    "tap water fizzes for a few seconds",
]

NUMBERS = list(range(2, 97))

TIME_UNITS = [
    "minutes", "hours", "Tuesdays", "sneezes", "microwave cycles", "coffee breaks",
    "leap years", "school semesters", "long weekends", "dog years", "presidential terms",
]

MUNDANE_THINGS = [
    "a load of laundry", "a pizza baking", "a commercial break",
    "a cat nap", "a kettle boiling", "a crossword puzzle", "a haircut",
    "a car wash", "a grocery run", "an episode of a sitcom",
]

DISCOVERERS = [
    "an intern using a kitchen strainer", "a retired librarian with binoculars",
    "a raccoon that wandered into the observatory", "a group of confused pigeons",
    "a toddler pointing at the sky", "a night-shift security guard on a smoke break",
    "a marching band that took a wrong turn", "a barista on a slow shift",
    "a group of overly confident squirrels", "an unpaid intern's cousin",
    "a fisherman who forgot his GPS",
]

SOUNDS = [
    "kazoo noise", "dial-up modem screech", "polite cough", "slide whistle",
    "wet sneaker squeak", "distant foghorn", "muffled trombone",
]

COLORS = [
    "turquoise", "beige", "neon pink", "matte gray", "iridescent purple",
    "burnt orange", "pastel yellow",
]

CLASSIFICATIONS = [
    "a household appliance", "a public nuisance", "a semi-precious stone",
    "an emotional support object", "a minor deity", "a seasonal decoration",
    "a controlled substance",
]

BANKS = {
    "subject": SUBJECTS,
    "material": MATERIALS,
    "consequence": CONSEQUENCES,
    "number": NUMBERS,
    "time_unit": TIME_UNITS,
    "mundane_thing": MUNDANE_THINGS,
    "discoverer": DISCOVERERS,
    "sound": SOUNDS,
    "color": COLORS,
    "classification": CLASSIFICATIONS,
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
    ("According to {discoverer}, {subject} makes a faint {sound} whenever {mundane_thing} happens nearby.",
     ["discoverer", "subject", "sound", "mundane_thing"]),
    ("{subject} shrinks by exactly {number} percent every time {mundane_thing} happens, "
     "which is why {consequence}.",
     ["subject", "number", "mundane_thing", "consequence"]),
    ("NASA has quietly confirmed that {subject} is towed into position every morning by {discoverer}.",
     ["subject", "discoverer"]),
    ("If you stare at {subject} for {number} {time_unit} straight, {consequence}.",
     ["subject", "number", "time_unit", "consequence"]),
    ("The real reason {subject} appears {color} is a coat of {material} applied by {discoverer}.",
     ["subject", "color", "material", "discoverer"]),
    ("{subject} is legally classified as {classification} in at least {number} countries.",
     ["subject", "classification", "number"]),
]


def generate_fact(rng: random.Random | None = None) -> str:
    """Build one nonsense "space fact" by filling a random template from word banks.

    Accepts an optional `random.Random` so tests can seed it for reproducible output.
    """
    rng = rng or random
    template, keys = rng.choice(TEMPLATES)
    values = {key: rng.choice(BANKS[key]) for key in keys}
    fact = template.format(**values)
    return fact[0].upper() + fact[1:]  # subjects like "the Moon" start lowercase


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
