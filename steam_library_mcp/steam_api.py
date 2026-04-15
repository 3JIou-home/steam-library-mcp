from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any

import httpx


class SteamApiError(RuntimeError):
    """Raised when Steam data cannot be fetched cleanly."""


@dataclass(slots=True)
class SteamGame:
    appid: int
    name: str
    type: str | None = None
    is_free: bool = False
    required_age: int | None = None
    playtime_minutes: int = 0
    genres: list[str] | None = None
    categories: list[str] | None = None
    developers: list[str] | None = None
    publishers: list[str] | None = None
    recommendation_total: int | None = None
    release_date: date | None = None
    price_text: str | None = None
    price_final: int | None = None
    price_currency: str | None = None
    steam_url: str | None = None
    review_url: str | None = None
    header_image: str | None = None
    screenshots: list[str] | None = None
    short_description: str | None = None
    metacritic_score: int | None = None
    content_descriptor_ids: list[int] | None = None
    content_descriptor_notes: str | None = None
    review_summary: dict[str, int | float | str | None] | None = None

    def normalized_genres(self) -> list[str]:
        return [value.lower() for value in (self.genres or [])]

    def normalized_categories(self) -> list[str]:
        return [value.lower() for value in (self.categories or [])]

    def normalized_developers(self) -> list[str]:
        return [value.lower() for value in (self.developers or [])]

    def normalized_publishers(self) -> list[str]:
        return [value.lower() for value in (self.publishers or [])]


class SteamApiClient:
    def __init__(self, api_key: str, timeout_seconds: float = 20.0) -> None:
        self.api_key = api_key
        self.timeout = httpx.Timeout(timeout_seconds)
        self._details_cache: dict[tuple[int, str, str], SteamGame] = {}
        self._review_cache: dict[int, dict[str, int | float | str | None]] = {}

    async def get_owned_games(self, steam_id: str) -> list[SteamGame]:
        params = {
            "key": self.api_key,
            "steamid": steam_id,
            "include_appinfo": 1,
            "include_played_free_games": 1,
            "format": "json",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/",
                params=params,
            )
        response.raise_for_status()
        payload = response.json()
        games = payload.get("response", {}).get("games")
        if games is None:
            raise SteamApiError(
                "Steam returned no library data. The profile may be private or the Steam API key may be invalid."
            )
        return [
            SteamGame(
                appid=int(item["appid"]),
                name=item.get("name", f"App {item['appid']}"),
                playtime_minutes=int(item.get("playtime_forever", 0)),
            )
            for item in games
        ]

    async def get_featured_candidates(
        self,
        country_code: str,
        language: str,
        include_coming_soon: bool = False,
    ) -> list[int]:
        params = {"cc": country_code, "l": language}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                "https://store.steampowered.com/api/featuredcategories",
                params=params,
            )
        response.raise_for_status()
        payload = response.json()

        appids: list[int] = []
        seen: set[int] = set()
        sections = ["new_releases", "top_sellers"]
        if include_coming_soon:
            sections.append("coming_soon")

        for section in sections:
            items = payload.get(section, {}).get("items", [])
            for item in items:
                appid = int(item.get("id", 0))
                if appid and appid not in seen:
                    seen.add(appid)
                    appids.append(appid)
        return appids

    async def get_app_details(
        self,
        appids: list[int],
        country_code: str,
        language: str,
    ) -> dict[int, SteamGame]:
        results: dict[int, SteamGame] = {}
        missing = [
            appid
            for appid in appids
            if (appid, country_code, language) not in self._details_cache
        ]
        for appid in appids:
            cached = self._details_cache.get((appid, country_code, language))
            if cached is not None:
                results[appid] = cached

        if not missing:
            return results

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            semaphore = asyncio.Semaphore(8)

            async def fetch_one(appid: int) -> tuple[int, SteamGame | None]:
                async with semaphore:
                    response = await client.get(
                        "https://store.steampowered.com/api/appdetails",
                        params={
                            "appids": str(appid),
                            "cc": country_code,
                            "l": language,
                        },
                    )
                    response.raise_for_status()
                    payload = response.json()
                    wrapper = payload.get(str(appid), {})
                    if not wrapper.get("success"):
                        return appid, None
                    return appid, self._parse_app_details(appid, wrapper.get("data", {}))

            fetched = await asyncio.gather(*(fetch_one(appid) for appid in missing))
            for appid, game in fetched:
                if game is None:
                    continue
                self._details_cache[(appid, country_code, language)] = game
                results[appid] = game

        review_summaries = await self.get_review_summaries(list(results.keys()))
        for appid, game in list(results.items()):
            summary = review_summaries.get(appid)
            if summary is None:
                continue
            results[appid] = replace(game, review_summary=summary)

        return results

    async def get_review_summaries(
        self,
        appids: list[int],
    ) -> dict[int, dict[str, int | float | str | None]]:
        results: dict[int, dict[str, int | float | str | None]] = {}
        missing = [appid for appid in appids if appid not in self._review_cache]

        for appid in appids:
            cached = self._review_cache.get(appid)
            if cached is not None:
                results[appid] = cached

        if not missing:
            return results

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            semaphore = asyncio.Semaphore(8)

            async def fetch_one(appid: int) -> tuple[int, dict[str, int | float | str | None] | None]:
                async with semaphore:
                    response = await client.get(
                        f"https://store.steampowered.com/appreviews/{appid}",
                        params={
                            "json": 1,
                            "language": "all",
                            "purchase_type": "all",
                            "num_per_page": 0,
                        },
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("success") != 1:
                        return appid, None
                    query_summary = payload.get("query_summary") or {}
                    total_reviews = query_summary.get("total_reviews")
                    total_positive = query_summary.get("total_positive")
                    positive_ratio = None
                    if total_reviews and total_positive is not None:
                        positive_ratio = round(float(total_positive) / float(total_reviews), 4)
                    return appid, {
                        "review_score_desc": query_summary.get("review_score_desc"),
                        "review_score": query_summary.get("review_score"),
                        "total_reviews": total_reviews,
                        "total_positive": total_positive,
                        "total_negative": query_summary.get("total_negative"),
                        "positive_ratio": positive_ratio,
                    }

            fetched = await asyncio.gather(*(fetch_one(appid) for appid in missing))
            for appid, summary in fetched:
                if summary is None:
                    continue
                self._review_cache[appid] = summary
                results[appid] = summary

        return results

    async def enrich_owned_games(
        self,
        owned_games: list[SteamGame],
        country_code: str,
        language: str,
        max_games: int,
    ) -> list[SteamGame]:
        ranked_owned = sorted(
            owned_games,
            key=lambda game: game.playtime_minutes,
            reverse=True,
        )[:max_games]
        details = await self.get_app_details(
            [game.appid for game in ranked_owned],
            country_code=country_code,
            language=language,
        )
        enriched: list[SteamGame] = []
        for owned in ranked_owned:
            detail = details.get(owned.appid)
            if detail is None:
                continue
            enriched.append(
                replace(
                    detail,
                    playtime_minutes=owned.playtime_minutes,
                    name=detail.name or owned.name,
                )
            )
        return enriched

    def _parse_app_details(self, appid: int, data: dict[str, Any]) -> SteamGame:
        price_text = None
        price_final = None
        price_currency = None
        price_overview = data.get("price_overview") or {}
        if isinstance(price_overview, dict):
            price_text = price_overview.get("final_formatted")
            price_final = _safe_int(price_overview.get("final"))
            price_currency = price_overview.get("currency")

        release_date = _parse_release_date(data.get("release_date"))
        content_descriptors = data.get("content_descriptors") or {}
        return SteamGame(
            appid=appid,
            name=data.get("name", f"App {appid}"),
            type=data.get("type"),
            is_free=bool(data.get("is_free", False)),
            required_age=_safe_int(data.get("required_age")),
            genres=[item["description"] for item in data.get("genres", []) if item.get("description")],
            categories=[
                item["description"] for item in data.get("categories", []) if item.get("description")
            ],
            developers=list(data.get("developers", [])),
            publishers=list(data.get("publishers", [])),
            recommendation_total=(data.get("recommendations") or {}).get("total"),
            release_date=release_date,
            price_text=price_text,
            price_final=price_final,
            price_currency=price_currency,
            steam_url=f"https://store.steampowered.com/app/{appid}/",
            review_url=f"https://store.steampowered.com/app/{appid}/#app_reviews_hash",
            header_image=data.get("header_image"),
            screenshots=[
                item["path_full"]
                for item in data.get("screenshots", [])
                if item.get("path_full")
            ][:4],
            short_description=data.get("short_description"),
            metacritic_score=(data.get("metacritic") or {}).get("score"),
            content_descriptor_ids=[
                value
                for value in (_safe_int(raw_id) for raw_id in content_descriptors.get("ids", []))
                if value is not None
            ],
            content_descriptor_notes=content_descriptors.get("notes"),
        )


def _parse_release_date(raw_release: Any) -> date | None:
    if not isinstance(raw_release, dict):
        return None
    date_text = raw_release.get("date")
    if not date_text:
        return None
    for fmt in ("%d %b, %Y", "%b %d, %Y", "%d %b. %Y", "%d %B, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(date_text, fmt).date()
        except ValueError:
            continue
    return None


def _safe_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
