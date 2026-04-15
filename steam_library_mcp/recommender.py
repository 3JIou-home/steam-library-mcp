from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from .models import (
    LibraryGame,
    LibraryProfileResult,
    RecommendationItem,
    RecommendationResult,
    ReviewSummary,
    ScoreBreakdown,
    WeightedFacet,
)
from .steam_api import SteamGame


@dataclass(slots=True)
class UserTasteProfile:
    owned_ids: set[int]
    top_games: list[SteamGame]
    genre_weights: dict[str, float]
    category_weights: dict[str, float]
    developer_weights: dict[str, float]
    publisher_weights: dict[str, float]


def build_profile(enriched_owned_games: list[SteamGame], steam_id: str) -> tuple[UserTasteProfile, LibraryProfileResult]:
    if not enriched_owned_games:
        raise ValueError("No playable owned games with store metadata were available for profiling.")

    ranked = sorted(
        [game for game in enriched_owned_games if _is_profile_eligible(game)],
        key=lambda game: game.playtime_minutes,
        reverse=True,
    )
    if not ranked:
        raise ValueError("No eligible games remained after filtering tools, DLC, and non-game library entries.")

    played = [game for game in ranked if game.playtime_minutes > 0]
    sample = played[:25]
    if len(sample) < min(5, len(ranked)):
        for game in ranked:
            if game not in sample:
                sample.append(game)
            if len(sample) >= min(25, len(ranked)):
                break

    genre_weights = _normalize_weights(_facet_weights(sample, lambda game: game.genres or []))
    category_weights = _normalize_weights(_facet_weights(sample, lambda game: game.categories or []))
    developer_weights = _normalize_weights(_facet_weights(sample, lambda game: game.developers or []))
    publisher_weights = _normalize_weights(_facet_weights(sample, lambda game: game.publishers or []))

    profile = UserTasteProfile(
        owned_ids={game.appid for game in enriched_owned_games},
        top_games=sample,
        genre_weights=genre_weights,
        category_weights=category_weights,
        developer_weights=developer_weights,
        publisher_weights=publisher_weights,
    )

    result = LibraryProfileResult(
        steam_id=steam_id,
        sample_size=len(sample),
        top_games=[
            LibraryGame(
                appid=game.appid,
                name=game.name,
                playtime_hours=round(game.playtime_minutes / 60.0, 1),
                genres=game.genres or [],
                categories=game.categories or [],
                developers=game.developers or [],
                publishers=game.publishers or [],
            )
            for game in sample[:10]
        ],
        top_genres=_top_facets(genre_weights),
        top_categories=_top_facets(category_weights),
        top_developers=_top_facets(developer_weights),
        top_publishers=_top_facets(publisher_weights),
        inferred_preferences=_build_inferred_preferences(
            genre_weights,
            category_weights,
            developer_weights,
        ),
    )
    return profile, result


def recommend_games(
    steam_id: str,
    profile: UserTasteProfile,
    candidates: list[SteamGame],
    max_results: int,
    exclude_free_to_play: bool,
    exclude_nsfw: bool = False,
    min_reviews: int = 0,
    max_price: float | None = None,
    must_have_genres: list[str] | None = None,
    must_have_categories: list[str] | None = None,
    text_query: str | None = None,
) -> RecommendationResult:
    scored: list[tuple[float, RecommendationItem]] = []

    filtered_candidates = filter_candidates(
        candidates=candidates,
        owned_ids=profile.owned_ids,
        exclude_free_to_play=exclude_free_to_play,
        exclude_nsfw=exclude_nsfw,
        min_reviews=min_reviews,
        max_price=max_price,
        must_have_genres=must_have_genres,
        must_have_categories=must_have_categories,
        text_query=text_query,
    )

    for candidate in filtered_candidates:

        genre_overlap = _overlap_score(candidate.normalized_genres(), profile.genre_weights)
        category_overlap = _overlap_score(candidate.normalized_categories(), profile.category_weights)
        creator_affinity = max(
            _overlap_score(candidate.normalized_developers(), profile.developer_weights),
            _overlap_score(candidate.normalized_publishers(), profile.publisher_weights),
        )
        popularity = _popularity_score(candidate.recommendation_total)
        freshness = _freshness_score(candidate.release_date)
        score = round(
            (0.45 * genre_overlap)
            + (0.20 * category_overlap)
            + (0.15 * creator_affinity)
            + (0.10 * popularity)
            + (0.10 * freshness),
            4,
        )

        if score <= 0:
            continue

        breakdown = ScoreBreakdown(
            genre_overlap=round(genre_overlap, 4),
            category_overlap=round(category_overlap, 4),
            creator_affinity=round(creator_affinity, 4),
            popularity=round(popularity, 4),
            freshness=round(freshness, 4),
        )
        scored.append(
            (
                score,
                RecommendationItem(
                    appid=candidate.appid,
                    name=candidate.name,
                    score=round(score, 4),
                    steam_url=candidate.steam_url or f"https://store.steampowered.com/app/{candidate.appid}/",
                    review_url=candidate.review_url,
                    release_date=candidate.release_date.isoformat() if candidate.release_date else None,
                    price=candidate.price_text,
                    popularity_signal=candidate.recommendation_total,
                    header_image=candidate.header_image,
                    screenshots=candidate.screenshots or [],
                    short_description=candidate.short_description,
                    metacritic_score=candidate.metacritic_score,
                    genres=candidate.genres or [],
                    categories=candidate.categories or [],
                    developers=candidate.developers or [],
                    publishers=candidate.publishers or [],
                    reasons=_build_reasons(candidate, profile, breakdown),
                    review_summary=(
                        ReviewSummary(**candidate.review_summary)
                        if candidate.review_summary
                        else None
                    ),
                    score_breakdown=breakdown,
                ),
            )
        )

    scored.sort(key=lambda pair: pair[0], reverse=True)

    return RecommendationResult(
        steam_id=steam_id,
        candidate_count=len(candidates),
        generated_at=datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        profile_snapshot={
            "top_genres": [facet.name for facet in _top_facets(profile.genre_weights)],
            "top_categories": [facet.name for facet in _top_facets(profile.category_weights)],
            "top_developers": [facet.name for facet in _top_facets(profile.developer_weights)],
        },
        recommendations=[item for _, item in scored[:max_results]],
        notes=[
            "Candidate pool uses Steam featured new releases plus recent top sellers.",
            "Scores are weighted toward library overlap first, then popularity and freshness.",
        ],
    )


def filter_candidates(
    candidates: list[SteamGame],
    owned_ids: set[int] | None = None,
    exclude_free_to_play: bool = True,
    exclude_nsfw: bool = False,
    min_reviews: int = 0,
    max_price: float | None = None,
    must_have_genres: list[str] | None = None,
    must_have_categories: list[str] | None = None,
    text_query: str | None = None,
) -> list[SteamGame]:
    required_genres = {
        genre.strip().lower()
        for genre in (must_have_genres or [])
        if genre and genre.strip()
    }
    required_categories = {
        category.strip().lower()
        for category in (must_have_categories or [])
        if category and category.strip()
    }
    normalized_query = (text_query or "").strip().lower()

    filtered: list[SteamGame] = []
    for candidate in candidates:
        if owned_ids and candidate.appid in owned_ids:
            continue
        if candidate.type != "game":
            continue
        if exclude_free_to_play and candidate.is_free:
            continue
        if exclude_nsfw and _is_nsfw(candidate):
            continue
        if min_reviews > 0 and not _meets_min_reviews(candidate, min_reviews):
            continue
        if max_price is not None and not _matches_max_price(candidate, max_price):
            continue
        if required_genres and not _matches_required_genres(candidate, required_genres):
            continue
        if required_categories and not _matches_required_categories(candidate, required_categories):
            continue
        if normalized_query and not _matches_text_query(candidate, normalized_query):
            continue
        filtered.append(candidate)
    return filtered


def _is_profile_eligible(game: SteamGame) -> bool:
    return game.type == "game" and bool((game.genres or []) or (game.categories or []))


def _facet_weights(games: list[SteamGame], extractor) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for game in games:
        raw_values = extractor(game)
        values = {value.strip().lower() for value in raw_values if value and value.strip()}
        if not values:
            continue
        weight = _game_weight(game.playtime_minutes)
        for normalized in values:
            totals[normalized] += weight
    return dict(totals)


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    total = sum(weights.values())
    if total <= 0:
        return {}
    return {key: value / total for key, value in weights.items()}


def _top_facets(weights: dict[str, float], limit: int = 5) -> list[WeightedFacet]:
    facets = sorted(weights.items(), key=lambda item: item[1], reverse=True)[:limit]
    return [WeightedFacet(name=name.title(), weight=round(weight, 4)) for name, weight in facets]


def _build_inferred_preferences(
    genre_weights: dict[str, float],
    category_weights: dict[str, float],
    developer_weights: dict[str, float],
) -> list[str]:
    messages: list[str] = []
    top_genres = [facet.name for facet in _top_facets(genre_weights, limit=3)]
    top_categories = [facet.name for facet in _top_facets(category_weights, limit=3)]
    top_developers = [facet.name for facet in _top_facets(developer_weights, limit=2)]

    if top_genres:
        messages.append(f"Strongest genre pull: {', '.join(top_genres)}.")
    if top_categories:
        messages.append(f"You repeatedly engage with {', '.join(top_categories)} style features.")
    if top_developers:
        messages.append(f"Developer affinity shows up around {', '.join(top_developers)}.")
    return messages


def _game_weight(playtime_minutes: int) -> float:
    return max(math.log1p(max(playtime_minutes, 15)), 1.0)


def _overlap_score(candidate_values: list[str], profile_weights: dict[str, float]) -> float:
    if not candidate_values or not profile_weights:
        return 0.0
    score = sum(profile_weights.get(value.lower(), 0.0) for value in set(candidate_values))
    return min(score, 1.0)


def _popularity_score(recommendation_total: int | None) -> float:
    if not recommendation_total or recommendation_total <= 0:
        return 0.0
    return min(math.log10(recommendation_total + 1) / 5.0, 1.0)


def _freshness_score(release_date: date | None) -> float:
    if release_date is None:
        return 0.15
    days_old = max((date.today() - release_date).days, 0)
    return max(0.0, 1.0 - min(days_old / 365.0, 1.0))


def _build_reasons(
    candidate: SteamGame,
    profile: UserTasteProfile,
    breakdown: ScoreBreakdown,
) -> list[str]:
    reasons: list[str] = []
    matching_genres = [
        genre
        for genre in (candidate.genres or [])
        if genre.lower() in profile.genre_weights
    ]
    matching_categories = [
        category
        for category in (candidate.categories or [])
        if category.lower() in profile.category_weights
    ]
    matching_developers = [
        developer
        for developer in (candidate.developers or [])
        if developer.lower() in profile.developer_weights
    ]

    if matching_genres:
        reasons.append(f"Genre match with your library: {', '.join(matching_genres[:3])}.")
    if matching_categories:
        reasons.append(f"Feature overlap: {', '.join(matching_categories[:3])}.")
    if matching_developers:
        reasons.append(f"Developer affinity: {', '.join(matching_developers[:2])}.")
    if breakdown.freshness >= 0.75 and candidate.release_date:
        reasons.append(f"Fresh release: {candidate.release_date.isoformat()}.")
    if breakdown.popularity >= 0.65 and candidate.recommendation_total:
        reasons.append(f"Strong recommendation signal on Steam: {candidate.recommendation_total}.")
    if (
        candidate.review_summary
        and candidate.review_summary.get("review_score_desc")
        and candidate.review_summary.get("total_reviews")
    ):
        reasons.append(
            f"User reviews: {candidate.review_summary['review_score_desc']} "
            f"({candidate.review_summary['total_reviews']})."
        )

    if not reasons:
        reasons.append("Broad library overlap across the current featured Steam lineup.")
    return reasons[:4]


def _meets_min_reviews(candidate: SteamGame, min_reviews: int) -> bool:
    total_reviews = (candidate.review_summary or {}).get("total_reviews")
    return isinstance(total_reviews, int) and total_reviews >= min_reviews


def _matches_max_price(candidate: SteamGame, max_price: float) -> bool:
    if candidate.price_final is None:
        return False
    return (candidate.price_final / 100.0) <= max_price


def _matches_required_genres(candidate: SteamGame, required_genres: set[str]) -> bool:
    candidate_genres = set(candidate.normalized_genres())
    return required_genres.issubset(candidate_genres)


def _matches_required_categories(candidate: SteamGame, required_categories: set[str]) -> bool:
    candidate_categories = set(candidate.normalized_categories())
    return required_categories.issubset(candidate_categories)


def _matches_text_query(candidate: SteamGame, text_query: str) -> bool:
    searchable_parts = [
        candidate.name,
        candidate.short_description,
        " ".join(candidate.genres or []),
        " ".join(candidate.categories or []),
        " ".join(candidate.developers or []),
        " ".join(candidate.publishers or []),
    ]
    searchable_text = " ".join(part for part in searchable_parts if part).lower()
    return text_query in searchable_text


def _is_nsfw(candidate: SteamGame) -> bool:
    searchable_parts = [
        candidate.name,
        candidate.short_description,
        candidate.content_descriptor_notes,
        " ".join(candidate.genres or []),
        " ".join(candidate.categories or []),
    ]
    searchable_text = " ".join(part for part in searchable_parts if part).lower()
    keywords = (
        "adult sexual",
        "adult only",
        "explicit adult",
        "sexual content",
        "sexual themes",
        "nudity",
        " erotic ",
        " sex ",
        "erotic",
        "paizuri",
        "titjob",
        "nsfw",
        "18+",
        "сексуаль",
        "эрот",
        "нагота",
        "обнажен",
        "порн",
    )
    return any(keyword in searchable_text for keyword in keywords)
