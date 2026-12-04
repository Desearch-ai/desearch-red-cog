"""Replay the README using a local Git remote and local Search fixtures."""

import argparse
import asyncio
import importlib
import io
import json
import logging
import os
import secrets
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import discord
from aiohttp import web
from redbot.core import _drivers, commands, data_manager
from redbot.core._cli import parse_cli_flags
from redbot.core.bot import Red
from redbot.core.core_commands import Core

QUERY = "Red Discord bot cog creation guide"
QUERY_COMMAND = f"!desearch {QUERY}"
OWNER = SimpleNamespace(id=1, bot=False)
OTHER_USER = SimpleNamespace(id=2, bot=False)


class ReplayContext(commands.Context):
    async def send(self, content=None, **kwargs):
        self.bot.replay_messages.append((content, kwargs))
        if "You have **30** seconds" in content:
            reply = SimpleNamespace(
                content="I agree", author=self.author, channel=self.channel
            )
            asyncio.get_running_loop().call_soon(self.bot.dispatch, "message", reply)

    @asynccontextmanager
    async def typing(self):
        yield


async def invoke(bot, content, author=OWNER):
    first_output = len(bot.replay_messages)
    message = SimpleNamespace(
        content=content,
        author=author,
        guild=None,
        channel=bot.replay_channel,
        attachments=[],
        _state=bot._connection,
    )
    ctx = await bot.get_context(message, cls=ReplayContext)
    assert ctx.valid, "README command was not registered"
    await asyncio.wait_for(ctx.command.invoke(ctx), timeout=20)
    return bot.replay_messages[first_output:]


def assert_no_canary(canary, text):
    assert canary not in text, "The synthetic key leaked into captured output"


def scan_files(directory, canary):
    checked = 0
    for path in directory.rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert canary not in path.read_bytes(), (
                "The synthetic key leaked into a file"
            )
            checked += 1
    return checked


async def exercise_search(bot, cog, canary, observations):
    posts = []
    redirects = []
    fixture = {"name": ""}
    secret_result = {"title": canary, "url": "https://example.com/reflection"}
    secret_url = {"title": "Reflected key", "url": f"https://example.com/{canary}"}
    long_results = [
        {
            "title": "**Special** @everyone <@123456789012345678> `Title`\nNext "
            + "x" * 180,
            "url": f"https://example.com/{index}/" + "p" * 1500,
        }
        for index in range(7)
    ]
    invalid = [
        {"title": "Non-HTTP scheme", "url": "javascript:noop"},
        {"title": "Bad delimiters", "url": "https://example.com/>"},
        {"title": "User info", "url": "https://label@example.com/"},
        {"title": "Bad port", "url": "http://example.com:not-a-port/"},
        {"title": [], "url": "https://example.com/"},
        False,
    ]
    result = {
        "title": "Cog creation",
        "url": "https://docs.discord.red/en/stable/guide_cog_creation.html",
    }

    async def search_fixture(case, status):
        if case == "success":
            return web.json_response({"results": [result], "usage_count": 10})
        if case == "formatted":
            return web.json_response(
                {"results": invalid + [secret_result, secret_url] + long_results}
            )
        if case == "invalid links":
            return web.json_response({"results": invalid})
        if case == "empty":
            return web.json_response({"results": []})
        if case == "invalid JSON":
            return web.Response(
                text="INVALID " + canary, content_type="application/json"
            )
        if case == "invalid schema":
            return web.json_response({"results": canary})
        if case == "oversized":
            return web.Response(body=b"x" * (cog.MAX_RESPONSE_BYTES + 1))
        if case == "redirect":
            return web.Response(
                status=307, headers={"Location": "/redirect-target"}, text=canary
            )
        if case == "timeout":
            await asyncio.sleep(0.5)
        return web.Response(status=status, text=canary)

    async def record_search(request):
        case = fixture["name"]
        status = fixture["status"]
        observation = observations[case]
        auth_ok = secrets.compare_digest(
            request.headers.get("Authorization", ""), canary
        )
        body = await request.json()
        posts.append((request.method, request.path, auth_ok, body))
        observation["request"] = {
            "method": request.method,
            "path": request.path,
            "authorization_matches_canary": auth_ok,
            "body": body,
        }
        response = await search_fixture(case, status)
        observation["fixture_response"] = {
            "status": response.status,
            "headers": dict(response.headers),
            "body_bytes": len(response.body),
            "body": (
                response.text.replace(canary, "[REDACTED]")
                if len(response.body) <= 16384
                else None
            ),
        }
        return response

    async def redirect_target(request):
        redirects.append(request.method)
        return web.json_response({"results": []})

    app = web.Application()
    app.router.add_post("/search", record_search)
    app.router.add_route("*", "/redirect-target", redirect_target)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()

    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}/search"
        with patch.object(cog, "SEARCH_URL", url), patch.dict(os.environ, {}):
            os.environ.pop("DESEARCH_API_KEY", None)
            output = await invoke(bot, QUERY_COMMAND)
            assert output[0][0] == "Set DESEARCH_API_KEY in the Red host environment."
            assert not posts
            os.environ["DESEARCH_API_KEY"] = canary
            try:
                await invoke(bot, QUERY_COMMAND, author=OTHER_USER)
            except commands.CheckFailure:
                pass
            else:
                raise AssertionError("Red did not reject a non-owner")
            output = await invoke(bot, "!desearch " + "q" * 1001)
            assert output[0][0] == "Enter a search query of 1 to 1,000 characters."
            assert not posts, "A local input or permission check contacted Search"
            print(
                "PASS missing credential, non-owner and long query with zero requests"
            )

            cases = [
                ("success", 200, "Cog creation"),
                ("formatted", 200, "Special"),
                ("invalid links", 200, "no usable source links"),
                ("empty", 200, "found no results"),
                ("invalid JSON", 200, "invalid response"),
                ("invalid schema", 200, "invalid response"),
                ("oversized", 200, "too large"),
                ("rejected", 401, "rejected the API key"),
                ("forbidden", 403, "rejected the API key"),
                ("rate limit", 429, "rate limit reached"),
                ("provider failure", 503, "unavailable"),
                ("redirect", 307, "unexpected redirect"),
                ("timeout", 200, "timed out"),
            ]
            for case, status, expected in cases:
                observations[case] = {}
                fixture.update(name=case, status=status)
                timeout = 0.15 if case == "timeout" else cog.REQUEST_TIMEOUT
                with patch.object(cog, "REQUEST_TIMEOUT", timeout):
                    output = await invoke(bot, QUERY_COMMAND)
                assert expected in output[0][0], (
                    f"Unexpected message for the {case} fixture"
                )
                assert len(posts) == 1, f"Expected one request for the {case} fixture"
                assert posts.pop() == (
                    "POST",
                    "/search",
                    True,
                    {"query": QUERY, "count": 10, "highlights": False},
                ), "Incorrect Search wire contract"
                for message, options in output:
                    assert options["allowed_mentions"].to_dict() == {"parse": []}
                    assert options["suppress_embeds"] is True
                    assert len(message.encode("utf-16-le")) <= 4000
                    assert_no_canary(canary, message)
                text = "\n".join(message for message, _ in output)
                observations[case]["discord_messages"] = [
                    message for message, _ in output
                ]
                if case == "success":
                    assert f"<{result['url']}>" in text
                if case == "formatted":
                    assert len(output) == 5 and text.count("<https://example.com/") == 5
                    assert (
                        "`**Special** @everyone <@123456789012345678> ˋTitleˋ Next "
                        in text
                    )
                    assert all(
                        f"<{entry['url']}>" in text for entry in long_results[:5]
                    )
                print(f"PASS {case} fixture, one POST")
            assert not redirects, (
                "Downloader replay followed an authenticated Search redirect"
            )
            print("PASS zero redirected requests")
    finally:
        await runner.cleanup()


async def replay(remote, state, canary, observations):
    data_manager.config_file = state / "config.json"
    data_path = state / "data"
    data_manager.config_file.write_text(
        json.dumps(
            {
                "qa": {
                    **data_manager.basic_config_default,
                    "DATA_PATH": str(data_path),
                    "STORAGE_TYPE": "JSON",
                    "STORAGE_DETAILS": {},
                }
            }
        ),
        encoding="utf-8",
    )
    data_manager.load_basic_configuration("qa")
    await _drivers.get_driver_class().initialize()
    bot = Red(
        cli_flags=parse_cli_flags(["qa"]), command_prefix="!", owner_ids={OWNER.id}
    )
    bot.replay_messages = []
    bot.replay_channel = SimpleNamespace(id=3, type=discord.ChannelType.private)
    bot._connection.user = SimpleNamespace(id=4, display_name="Replay")
    async with bot:
        await bot._pre_login()
        await bot.add_cog(Core(bot))
        # The replay has no Discord gateway to provide the ready event.
        bot._red_ready.set()
        output = await invoke(bot, "!load downloader")
        assert "Loaded `downloader`" in output[-1][0]
        print("PASS !load downloader")

        output = await invoke(bot, f"!repo add desearch {remote}")
        assert any("I agree" in message for message, _ in output)
        downloader = bot.get_cog("Downloader")
        repo = downloader._repo_manager.get_repo("desearch")
        assert repo is not None and repo.author == ("Desearch",)
        commit = subprocess.check_output(
            ["git", "--git-dir", str(remote), "rev-parse", "HEAD"], text=True
        ).strip()
        assert repo.commit == commit
        print(f"PASS !repo add desearch {remote} with I agree and commit {commit}")

        output = await invoke(bot, "!cog install desearch desearchsearch")
        assert "Successfully installed" in output[0][0]
        installed = await downloader.cog_install_path() / "desearchsearch"
        assert (installed / "info.json").exists()
        metadata = json.loads((installed / "info.json").read_text(encoding="utf-8"))
        assert metadata["min_bot_version"] == metadata["max_bot_version"] == "3.5.24"
        print("PASS !cog install desearch desearchsearch")

        output = await invoke(bot, "!load desearchsearch")
        assert "Loaded `desearchsearch`" in output[-1][0]
        cog = importlib.import_module("desearchsearch.desearchsearch")
        assert (
            Path(cog.__file__).parent == installed
            and bot.get_command("desearch") is not None
        )
        print("PASS !load desearchsearch from Downloader's install path")
        await exercise_search(bot, cog, canary, observations)

        output = await invoke(bot, "!unload desearchsearch")
        assert (
            "was unloaded: `desearchsearch`" in output[0][0]
            and bot.get_command("desearch") is None
        )
        print("PASS !unload desearchsearch")
        output = await invoke(bot, "!cog uninstall desearchsearch")
        assert "Successfully uninstalled" in output[0][0] and not installed.exists()
        print("PASS !cog uninstall desearchsearch")
        output = await invoke(bot, "!repo delete desearch")
        assert downloader._repo_manager.get_repo("desearch") is None
        print("PASS !repo delete desearch")

    for message, _ in bot.replay_messages:
        assert_no_canary(canary, message)
    print(f"PASS scanned {len(bot.replay_messages)} captured Discord messages")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "remote", type=Path, help="Local bare Git remote with the candidate commit"
    )
    parser.add_argument("--report", type=Path, help="Write redacted HTTP observations")
    args = parser.parse_args()
    canary = os.environ.get("DESEARCH_TEST_CANARY") or "dsr_" + secrets.token_hex(24)
    logs = io.StringIO()
    logging.basicConfig(stream=logs, level=logging.INFO)
    observations = {}
    with TemporaryDirectory(prefix="red-desearch-replay-") as directory:
        state = Path(directory)
        asyncio.run(replay(args.remote.resolve(), state, canary, observations))
        assert_no_canary(canary, logs.getvalue())
        print(
            f"PASS canary scan of Red logs, {scan_files(state, canary.encode())} Red state files "
            f"and {scan_files(Path.cwd(), canary.encode())} checkout files"
        )
    if args.report:
        report = json.dumps(observations, indent=2) + "\n"
        assert_no_canary(canary, report)
        args.report.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
