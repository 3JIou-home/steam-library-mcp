# Steam Library MCP

Small Python MCP server that reads a public Steam library, exposes raw Steam storefront candidates, and can optionally rank recent games based on what the player actually spends time on.

Just-for-fun project. Keep your Steam API key in a local `.env` file and never commit it.

## What it exposes

- `get_library_profile`: infer favorite genres, categories, developers, and publishers from a Steam library
- `discover_recent_games_from_store`: return raw recent Steam storefront candidates with filters, without library-fit ranking
- `recommend_recent_games_from_library`: rank newly featured Steam releases against that profile, with screenshots, links, descriptions, review summaries, and optional cleanup filters
- `steam://setup`: setup notes and required environment variables
- `steam://scoring-model`: the weighting used by the recommender

## Requirements

- Python 3.10+
- `STEAM_API_KEY` environment variable
- A public Steam profile or at least public game details for the target `steam_id`
- Optional `STEAM_ID` environment variable if you want tool calls to omit `steam_id`

## Install

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
Copy-Item .env.example .env
```

## Run over stdio

```powershell
.\.venv\Scripts\steam-library-mcp.exe
```

The server auto-loads `.env`. If `.env` is absent, it falls back to `.env.example`, but for normal use secrets should live only in `.env`.

## Example MCP client config

```json
{
  "mcpServers": {
    "steam-library": {
      "command": "C:\\path\\to\\steam-library-mcp\\.venv\\Scripts\\steam-library-mcp.exe",
      "env": {
        "STEAM_API_KEY": "your-steam-web-api-key",
        "STEAM_ID": "76561198000000000",
        "STEAM_COUNTRY_CODE": "us",
        "STEAM_LANGUAGE": "english"
      }
    }
  }
}
```

## Notes

- Steam Web API covers owned games, but store metadata comes from Steam store endpoints.
- The candidate pool is intentionally narrow for MVP quality: featured `new_releases` plus `top_sellers` released within the last year, with optional `coming_soon`.
- Private libraries will fail cleanly with a setup error instead of returning junk recommendations.
- If `STEAM_ID` is present in `.env`, both MCP tools can be called without passing `steam_id` explicitly.
- Recommendation cards now include store links, review links, short descriptions, up to 4 screenshots, and Steam review summaries.
- `discover_recent_games_from_store` is the lower-level tool. It is meant for an agent or skill to curate a final list manually instead of delegating the final choice to MCP scoring.
- Recommendation filtering supports `exclude_nsfw`, `min_reviews`, `max_price`, `must_have_genres`, `must_have_categories`, and `text_query`.
