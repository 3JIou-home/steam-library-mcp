from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated
from datetime import date, timedelta

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import Field
from dotenv import load_dotenv

from .models import DiscoveryItem, DiscoveryResult, LibraryProfileResult, RecommendationResult, ReviewSummary
from .recommender import build_profile, filter_candidates, recommend_games
from .steam_api import SteamApiClient, SteamApiError, SteamGame


mcp = FastMCP("steam-library-mcp", json_response=True)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ENV_PATH = _PROJECT_ROOT / ".env"
_ENV_EXAMPLE_PATH = _PROJECT_ROOT / ".env.example"

if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH, override=False)
elif _ENV_EXAMPLE_PATH.exists():
    load_dotenv(_ENV_EXAMPLE_PATH, override=False)


def _get_client() -> SteamApiClient:
    api_key = os.getenv("STEAM_API_KEY")
    if not api_key:
        raise SteamApiError(
            "Missing STEAM_API_KEY. Create a Steam Web API key and pass it into the MCP server environment."
        )
    return SteamApiClient(api_key=api_key)


def _default_country_code(country_code: str | None) -> str:
    return (country_code or os.getenv("STEAM_COUNTRY_CODE") or "us").lower()


def _default_language(language: str | None) -> str:
    return language or os.getenv("STEAM_LANGUAGE") or "english"


def _default_steam_id(steam_id: str | None) -> str:
    resolved = steam_id or os.getenv("STEAM_ID")
    if not resolved:
        raise SteamApiError(
            "Missing steam_id. Pass it as a tool argument or set STEAM_ID in the MCP server environment."
        )
    return resolved


def _success_result(message: str, payload) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        structuredContent=payload.model_dump(mode="json"),
    )


def _error_result(message: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        isError=True,
    )


def _recent_candidates(candidates: list[SteamGame], days: int = 365) -> list[SteamGame]:
    cutoff = date.today() - timedelta(days=days)
    return [
        candidate
        for candidate in candidates
        if candidate.release_date is None or candidate.release_date >= cutoff
    ]


def _discovery_item(candidate: SteamGame) -> DiscoveryItem:
    return DiscoveryItem(
        appid=candidate.appid,
        name=candidate.name,
        steam_url=candidate.steam_url or f"https://store.steampowered.com/app/{candidate.appid}/",
        review_url=candidate.review_url,
        release_date=candidate.release_date.isoformat() if candidate.release_date else None,
        price=candidate.price_text,
        price_final=candidate.price_final,
        price_currency=candidate.price_currency,
        popularity_signal=candidate.recommendation_total,
        header_image=candidate.header_image,
        screenshots=candidate.screenshots or [],
        short_description=candidate.short_description,
        metacritic_score=candidate.metacritic_score,
        required_age=candidate.required_age,
        genres=candidate.genres or [],
        categories=candidate.categories or [],
        developers=candidate.developers or [],
        publishers=candidate.publishers or [],
        content_descriptor_notes=candidate.content_descriptor_notes,
        review_summary=ReviewSummary(**candidate.review_summary) if candidate.review_summary else None,
    )


@mcp.resource("steam://setup")
def setup_resource() -> str:
    """Required environment and usage notes for the Steam library MCP server."""
    return json.dumps(
        {
            "required_env": ["STEAM_API_KEY"],
            "optional_env": {
                "STEAM_ID": "Default 64-bit SteamID used when tool calls omit steam_id.",
                "STEAM_COUNTRY_CODE": "Two-letter storefront country code for pricing metadata. Default: us",
                "STEAM_LANGUAGE": "Steam language slug for store metadata. Default: english",
            },
            "requirements": [
                "Target steam_id must have public game details.",
                "Steam Web API is used for the owned library.",
                "Steam store endpoints are used for genres, pricing, and release dates.",
            ],
        },
        indent=2,
    )


@mcp.resource("steam://scoring-model")
def scoring_model_resource() -> str:
    """Current scoring weights and recommendation strategy."""
    return json.dumps(
        {
            "candidate_pool": "featured new releases + top sellers released within the last year + optional coming soon",
            "weights": {
                "genre_overlap": 0.45,
                "category_overlap": 0.20,
                "creator_affinity": 0.15,
                "popularity": 0.10,
                "freshness": 0.10,
            },
            "filters": [
                "exclude already owned games",
                "exclude non-game app types",
                "optionally exclude free-to-play titles",
            ],
        },
        indent=2,
    )


@mcp.tool()
async def get_library_profile(
    steam_id: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional 64-bit SteamID. Falls back to STEAM_ID when omitted.",
        ),
    ] = None,
    sample_size: Annotated[
        int,
        Field(
            default=25,
            ge=5,
            le=50,
            description="How many top owned games by playtime to enrich and analyze.",
        ),
    ] = 25,
    country_code: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional two-letter storefront country code. Falls back to STEAM_COUNTRY_CODE or us.",
        ),
    ] = None,
    language: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional Steam language slug. Falls back to STEAM_LANGUAGE or english.",
        ),
    ] = None,
) -> Annotated[CallToolResult, LibraryProfileResult]:
    """Summarize a Steam library into preference signals. Use when the user wants to inspect their inferred tastes before asking for recommendations."""
    try:
        client = _get_client()
        resolved_steam_id = _default_steam_id(steam_id)
        normalized_country_code = _default_country_code(country_code)
        normalized_language = _default_language(language)

        owned_games = await client.get_owned_games(resolved_steam_id)
        enriched_games = await client.enrich_owned_games(
            owned_games,
            country_code=normalized_country_code,
            language=normalized_language,
            max_games=sample_size,
        )
        _, profile_result = build_profile(enriched_games, steam_id=resolved_steam_id)
        return _success_result(
            f"Profiled {profile_result.sample_size} owned Steam games for {resolved_steam_id}.",
            profile_result,
        )
    except (SteamApiError, ValueError) as exc:
        return _error_result(str(exc))
    except Exception as exc:  # pragma: no cover - defensive path
        return _error_result(f"Unexpected error while profiling the Steam library: {exc}")


@mcp.tool()
async def recommend_recent_games_from_library(
    steam_id: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional 64-bit SteamID. Falls back to STEAM_ID when omitted.",
        ),
    ] = None,
    max_results: Annotated[
        int,
        Field(
            default=15,
            ge=1,
            le=50,
            description="Maximum number of ranked recommendations to return.",
        ),
    ] = 15,
    sample_size: Annotated[
        int,
        Field(
            default=25,
            ge=5,
            le=50,
            description="How many top owned games by playtime to use when building the taste profile.",
        ),
    ] = 25,
    country_code: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional two-letter storefront country code. Falls back to STEAM_COUNTRY_CODE or us.",
        ),
    ] = None,
    language: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional Steam language slug. Falls back to STEAM_LANGUAGE or english.",
        ),
    ] = None,
    include_coming_soon: Annotated[
        bool,
        Field(
            default=False,
            description="Whether to widen the candidate pool with the Steam featured coming soon list.",
        ),
    ] = False,
    exclude_free_to_play: Annotated[
        bool,
        Field(
            default=True,
            description="Whether to drop free-to-play games from the ranked list.",
        ),
    ] = True,
    exclude_nsfw: Annotated[
        bool,
        Field(
            default=True,
            description="Whether to exclude titles that look like adult/NSFW content based on Steam content descriptors and store text.",
        ),
    ] = True,
    min_reviews: Annotated[
        int,
        Field(
            default=0,
            ge=0,
            description="Minimum Steam user review count required for a title to be included.",
        ),
    ] = 0,
    max_price: Annotated[
        float | None,
        Field(
            default=None,
            ge=0.0,
            description="Optional max price in the storefront currency, for example 1000 means 1000 RUB when cc=ru.",
        ),
    ] = None,
    must_have_genres: Annotated[
        list[str] | None,
        Field(
            default=None,
            description="Optional genre filter. Every returned title must include all listed genres. Matching is case-insensitive.",
        ),
    ] = None,
    must_have_categories: Annotated[
        list[str] | None,
        Field(
            default=None,
            description="Optional category filter. Every returned title must include all listed categories. Matching is case-insensitive.",
        ),
    ] = None,
    text_query: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional free-text filter matched against the game name, description, genres, categories, developers, and publishers.",
        ),
    ] = None,
) -> Annotated[CallToolResult, RecommendationResult]:
    """Recommend newly featured Steam games based on a user's library. Use when the user wants fresh releases that fit their existing taste profile."""
    try:
        client = _get_client()
        resolved_steam_id = _default_steam_id(steam_id)
        normalized_country_code = _default_country_code(country_code)
        normalized_language = _default_language(language)

        owned_games = await client.get_owned_games(resolved_steam_id)
        enriched_owned_games = await client.enrich_owned_games(
            owned_games,
            country_code=normalized_country_code,
            language=normalized_language,
            max_games=sample_size,
        )
        profile, _ = build_profile(enriched_owned_games, steam_id=resolved_steam_id)

        candidate_ids = await client.get_featured_candidates(
            country_code=normalized_country_code,
            language=normalized_language,
            include_coming_soon=include_coming_soon,
        )
        candidate_details = await client.get_app_details(
            candidate_ids,
            country_code=normalized_country_code,
            language=normalized_language,
        )
        filtered_candidates = _recent_candidates(list(candidate_details.values()))
        recommendations = recommend_games(
            steam_id=resolved_steam_id,
            profile=profile,
            candidates=filtered_candidates,
            max_results=max_results,
            exclude_free_to_play=exclude_free_to_play,
            exclude_nsfw=exclude_nsfw,
            min_reviews=min_reviews,
            max_price=max_price,
            must_have_genres=must_have_genres,
            must_have_categories=must_have_categories,
            text_query=text_query,
        )
        active_filters: list[str] = []
        if exclude_free_to_play:
            active_filters.append("exclude_free_to_play")
        if exclude_nsfw:
            active_filters.append("exclude_nsfw")
        if min_reviews > 0:
            active_filters.append(f"min_reviews={min_reviews}")
        if max_price is not None:
            active_filters.append(f"max_price={max_price:g}")
        if must_have_genres:
            active_filters.append(f"must_have_genres={', '.join(must_have_genres)}")
        if must_have_categories:
            active_filters.append(f"must_have_categories={', '.join(must_have_categories)}")
        if text_query:
            active_filters.append(f"text_query={text_query}")
        if active_filters:
            recommendations.notes.append(f"Applied filters: {'; '.join(active_filters)}.")
        return _success_result(
            f"Ranked {len(recommendations.recommendations)} recent Steam recommendations for {resolved_steam_id}.",
            recommendations,
        )
    except (SteamApiError, ValueError) as exc:
        return _error_result(str(exc))
    except Exception as exc:  # pragma: no cover - defensive path
        return _error_result(f"Unexpected error while generating recommendations: {exc}")


@mcp.tool()
async def discover_recent_games_from_store(
    steam_id: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional 64-bit SteamID. Used to exclude already-owned games when exclude_owned is true. Falls back to STEAM_ID.",
        ),
    ] = None,
    max_results: Annotated[
        int,
        Field(
            default=100,
            ge=1,
            le=200,
            description="Maximum number of raw candidates to return after filtering.",
        ),
    ] = 100,
    country_code: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional two-letter storefront country code. Falls back to STEAM_COUNTRY_CODE or us.",
        ),
    ] = None,
    language: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional Steam language slug. Falls back to STEAM_LANGUAGE or english.",
        ),
    ] = None,
    include_coming_soon: Annotated[
        bool,
        Field(
            default=True,
            description="Whether to widen the candidate pool with the Steam featured coming soon list.",
        ),
    ] = True,
    recent_days: Annotated[
        int,
        Field(
            default=365,
            ge=1,
            le=3650,
            description="Keep only games released within this many recent days when Steam has a release date.",
        ),
    ] = 365,
    exclude_owned: Annotated[
        bool,
        Field(
            default=True,
            description="Whether to exclude games already present in the target Steam library.",
        ),
    ] = True,
    exclude_free_to_play: Annotated[
        bool,
        Field(
            default=True,
            description="Whether to drop free-to-play titles from the candidate set.",
        ),
    ] = True,
    exclude_nsfw: Annotated[
        bool,
        Field(
            default=True,
            description="Whether to exclude titles that look like adult/NSFW content based on Steam content descriptors and store text.",
        ),
    ] = True,
    min_reviews: Annotated[
        int,
        Field(
            default=0,
            ge=0,
            description="Minimum Steam user review count required for a title to be included.",
        ),
    ] = 0,
    max_price: Annotated[
        float | None,
        Field(
            default=None,
            ge=0.0,
            description="Optional max price in the storefront currency, for example 1000 means 1000 RUB when cc=ru.",
        ),
    ] = None,
    must_have_genres: Annotated[
        list[str] | None,
        Field(
            default=None,
            description="Optional genre filter. Every returned title must include all listed genres. Matching is case-insensitive.",
        ),
    ] = None,
    must_have_categories: Annotated[
        list[str] | None,
        Field(
            default=None,
            description="Optional category filter. Every returned title must include all listed categories. Matching is case-insensitive.",
        ),
    ] = None,
    text_query: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional free-text filter matched against the game name, description, genres, categories, developers, and publishers.",
        ),
    ] = None,
) -> Annotated[CallToolResult, DiscoveryResult]:
    """Return raw recent Steam storefront candidates with filters, without ranking them against the user's library. Use when the agent should gather a broad option set and make the final selection itself."""
    try:
        client = _get_client()
        resolved_steam_id = _default_steam_id(steam_id) if exclude_owned else (steam_id or os.getenv("STEAM_ID"))
        normalized_country_code = _default_country_code(country_code)
        normalized_language = _default_language(language)

        candidate_ids = await client.get_featured_candidates(
            country_code=normalized_country_code,
            language=normalized_language,
            include_coming_soon=include_coming_soon,
        )
        candidate_details = await client.get_app_details(
            candidate_ids,
            country_code=normalized_country_code,
            language=normalized_language,
        )
        raw_candidates = _recent_candidates(list(candidate_details.values()), days=recent_days)

        owned_ids: set[int] | None = None
        if exclude_owned and resolved_steam_id:
            owned_games = await client.get_owned_games(resolved_steam_id)
            owned_ids = {game.appid for game in owned_games}

        filtered_candidates = filter_candidates(
            candidates=raw_candidates,
            owned_ids=owned_ids,
            exclude_free_to_play=exclude_free_to_play,
            exclude_nsfw=exclude_nsfw,
            min_reviews=min_reviews,
            max_price=max_price,
            must_have_genres=must_have_genres,
            must_have_categories=must_have_categories,
            text_query=text_query,
        )
        limited_candidates = filtered_candidates[:max_results]

        payload = DiscoveryResult(
            steam_id=resolved_steam_id,
            candidate_count=len(raw_candidates),
            returned_count=len(limited_candidates),
            generated_at=date.today().isoformat(),
            filters={
                "include_coming_soon": include_coming_soon,
                "recent_days": recent_days,
                "exclude_owned": exclude_owned,
                "exclude_free_to_play": exclude_free_to_play,
                "exclude_nsfw": exclude_nsfw,
                "min_reviews": min_reviews,
                "max_price": max_price,
                "must_have_genres": must_have_genres,
                "must_have_categories": must_have_categories,
                "text_query": text_query,
            },
            candidates=[_discovery_item(candidate) for candidate in limited_candidates],
            notes=[
                "This tool returns raw filtered candidates from Steam featured categories and does not rank by library fit.",
                "Use get_library_profile plus your own reasoning or a skill to curate the final shortlist.",
            ],
        )
        return _success_result(
            f"Discovered {payload.returned_count} recent Steam candidates from a raw pool of {payload.candidate_count}.",
            payload,
        )
    except (SteamApiError, ValueError) as exc:
        return _error_result(str(exc))
    except Exception as exc:  # pragma: no cover - defensive path
        return _error_result(f"Unexpected error while discovering Steam candidates: {exc}")


def main() -> None:
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
