from .desearchsearch import DesearchSearch


async def setup(bot):
    await bot.add_cog(DesearchSearch())
