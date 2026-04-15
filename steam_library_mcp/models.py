from __future__ import annotations

from pydantic import BaseModel, Field


class WeightedFacet(BaseModel):
    name: str
    weight: float = Field(ge=0.0, le=1.0)


class LibraryGame(BaseModel):
    appid: int
    name: str
    playtime_hours: float = Field(ge=0.0)
    genres: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    developers: list[str] = Field(default_factory=list)
    publishers: list[str] = Field(default_factory=list)


class LibraryProfileResult(BaseModel):
    steam_id: str
    sample_size: int = Field(ge=0)
    top_games: list[LibraryGame] = Field(default_factory=list)
    top_genres: list[WeightedFacet] = Field(default_factory=list)
    top_categories: list[WeightedFacet] = Field(default_factory=list)
    top_developers: list[WeightedFacet] = Field(default_factory=list)
    top_publishers: list[WeightedFacet] = Field(default_factory=list)
    inferred_preferences: list[str] = Field(default_factory=list)


class ScoreBreakdown(BaseModel):
    genre_overlap: float = Field(ge=0.0, le=1.0)
    category_overlap: float = Field(ge=0.0, le=1.0)
    creator_affinity: float = Field(ge=0.0, le=1.0)
    popularity: float = Field(ge=0.0, le=1.0)
    freshness: float = Field(ge=0.0, le=1.0)


class ReviewSummary(BaseModel):
    review_score_desc: str | None = None
    review_score: int | None = None
    total_reviews: int | None = None
    total_positive: int | None = None
    total_negative: int | None = None
    positive_ratio: float | None = None


class RecommendationItem(BaseModel):
    appid: int
    name: str
    score: float = Field(ge=0.0, le=1.0)
    steam_url: str
    review_url: str | None = None
    release_date: str | None = None
    price: str | None = None
    popularity_signal: int | None = None
    header_image: str | None = None
    screenshots: list[str] = Field(default_factory=list)
    short_description: str | None = None
    metacritic_score: int | None = None
    genres: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    developers: list[str] = Field(default_factory=list)
    publishers: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    review_summary: ReviewSummary | None = None
    score_breakdown: ScoreBreakdown


class DiscoveryItem(BaseModel):
    appid: int
    name: str
    steam_url: str
    review_url: str | None = None
    release_date: str | None = None
    price: str | None = None
    price_final: int | None = None
    price_currency: str | None = None
    popularity_signal: int | None = None
    header_image: str | None = None
    screenshots: list[str] = Field(default_factory=list)
    short_description: str | None = None
    metacritic_score: int | None = None
    required_age: int | None = None
    genres: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    developers: list[str] = Field(default_factory=list)
    publishers: list[str] = Field(default_factory=list)
    content_descriptor_notes: str | None = None
    review_summary: ReviewSummary | None = None


class RecommendationResult(BaseModel):
    steam_id: str
    candidate_count: int = Field(ge=0)
    generated_at: str
    profile_snapshot: dict[str, list[str]] = Field(default_factory=dict)
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class DiscoveryResult(BaseModel):
    steam_id: str | None = None
    candidate_count: int = Field(ge=0)
    returned_count: int = Field(ge=0)
    generated_at: str
    filters: dict[str, str | int | float | bool | list[str] | None] = Field(default_factory=dict)
    candidates: list[DiscoveryItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
