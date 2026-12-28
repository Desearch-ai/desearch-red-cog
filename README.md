# Desearch Search for Red-DiscordBot

Run a web search from Discord and open up to five source links. The `desearch`
command is available to Red bot owners.

## Set up

This cog supports Red 3.5.24 on Python 3.8.1 through 3.11. See the
[Red installation guides](https://docs.discord.red/en/stable/install_guides/index.html)
to set up Red and Git for your operating system.

Create an API key in the [Desearch Console](https://console.desearch.ai/?utm_source=github&utm_medium=referral&utm_campaign=2026-12-desearch-red-cog). Set
`DESEARCH_API_KEY` in the environment of the process that runs Red. If Red runs
as a service or container, use its host-side secret configuration. Start or
restart Red after setting the variable. Enter search queries in Discord and
manage the API key on the host.

## Install and search

Use your bot's prefix in place of `!` and the Git URL of this repository in
place of `<repository-url>`. If Downloader is already loaded, start with
`repo add`. When Downloader prompts for confirmation, read the notice and
reply with `I agree` to continue.

```text
!load downloader
!repo add desearch <repository-url>
!cog install desearch desearchsearch
!load desearchsearch
!desearch Red Discord bot cog creation guide
```

With a key configured, the cog sends a valid query and your API key to [Desearch Search](https://www.desearch.ai/docs/api-reference/post-search?utm_source=github&utm_medium=referral&utm_campaign=2026-12-desearch-red-cog)
over HTTPS. The query is the text after the command, with surrounding whitespace
removed. Use queries of up to 1,000 characters. The cog requests ten results
and posts up to five source titles and links in the same channel. It keeps no
query or result history of its own. People with access to that channel can see
the command message and bot replies. Search is metered. See
[Desearch pricing](https://www.desearch.ai/pricing?utm_source=github&utm_medium=referral&utm_campaign=2026-12-desearch-red-cog) for billing details.

## Remove access

Remove `DESEARCH_API_KEY` from Red's host-side configuration and restart Red.
Revoke the key in the Desearch Console if you no longer need it. To remove the
cog and repository from Red, run:

```text
!unload desearchsearch
!cog uninstall desearchsearch
!repo delete desearch
```
