import asyncio
import json
import os
import re
from urllib.parse import unquote, urlsplit

import aiohttp
import discord
from redbot.core import commands

SEARCH_URL = "https://api.desearch.ai/search"
REQUEST_TIMEOUT = 15
MAX_RESPONSE_BYTES = 256 * 1024
MAX_QUERY_LENGTH = 1000
DISPLAY_LIMIT = 5
DISCORD_MESSAGE_LENGTH = 2000


class SearchError(Exception):
    """A search failure with a message safe to show in Discord."""


async def search(query, api_key):
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                SEARCH_URL,
                json={"query": query, "count": 10, "highlights": False},
                headers={"Authorization": api_key},
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    raise SearchError(
                        "Desearch rejected the API key. Check the key on the Red host."
                    )
                if response.status == 429:
                    raise SearchError("Desearch rate limit reached. Try again later.")
                if 300 <= response.status < 400:
                    raise SearchError("Desearch returned an unexpected redirect.")
                if response.status != 200:
                    raise SearchError(
                        "Desearch Search is unavailable for this request."
                    )

                try:
                    await response.content.readexactly(MAX_RESPONSE_BYTES + 1)
                except asyncio.IncompleteReadError as end:
                    data = json.loads(end.partial)
                else:
                    raise SearchError(
                        "Desearch returned a response that was too large."
                    )
    except asyncio.TimeoutError:
        raise SearchError("The Desearch request timed out.") from None
    except (ValueError, RecursionError):
        raise SearchError("Desearch returned an invalid response.") from None
    except aiohttp.ClientError:
        raise SearchError("Could not complete the connection to Desearch.") from None

    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise SearchError("Desearch returned an invalid response.")
    return data["results"]


def safe_source_url(url):
    if not isinstance(url, str) or len(url) > 1600:
        return False
    if any(char.isspace() or not char.isprintable() or char in "<>\\" for char in url):
        return False
    try:
        source = urlsplit(url)
        return (
            source.scheme in ("http", "https")
            and bool(source.hostname)
            and source.username is None
            and source.password is None
            and source.port != 0
        )
    except ValueError:
        return False


def result_messages(results, api_key):
    message = ""
    displayed = 0
    for result in results:
        if not isinstance(result, dict):
            continue
        url = result.get("url")
        title = result.get("title")
        if not safe_source_url(url) or not isinstance(title, str):
            continue
        if api_key in title or api_key in url or api_key in unquote(url):
            continue

        # Inline code keeps source titles literal. Replace backticks and line breaks first.
        title = "".join(char if char.isprintable() else " " for char in title).strip()
        if not title:
            continue
        title = title[:160].replace("`", "ˋ")
        line = f"{displayed + 1}. `{title}`\n<{url}>"
        if len(line.encode("utf-16-le")) > DISCORD_MESSAGE_LENGTH * 2:
            continue
        combined = f"{message}\n\n{line}" if message else line
        if len(combined.encode("utf-16-le")) > DISCORD_MESSAGE_LENGTH * 2:
            yield message
            message = line
        else:
            message = combined
        displayed += 1
        if displayed == DISPLAY_LIMIT:
            break
    if message:
        yield message


class DesearchSearch(commands.Cog):
    """Search the web with Desearch."""

    @commands.command(name="desearch")
    @commands.is_owner()
    async def desearch(self, ctx, *, query: str):
        """Search the web and display source links."""
        options = {
            "allowed_mentions": discord.AllowedMentions.none(),
            "suppress_embeds": True,
        }
        query = query.strip()
        if not query or len(query) > MAX_QUERY_LENGTH:
            await ctx.send("Enter a search query of 1 to 1,000 characters.", **options)
            return

        api_key = os.environ.get("DESEARCH_API_KEY", "").strip()
        if not re.fullmatch(r"[!-~]+", api_key):
            await ctx.send(
                "Set DESEARCH_API_KEY in the Red host environment.", **options
            )
            return

        try:
            results = await search(query, api_key)
        except SearchError as error:
            await ctx.send(str(error), **options)
            return

        if not results:
            await ctx.send("Desearch found no results.", **options)
            return

        messages = list(result_messages(results, api_key))
        if not messages:
            await ctx.send("Desearch returned no usable source links.", **options)
            return
        for message in messages:
            await ctx.send(message, **options)
