from datetime import date, timedelta
import unittest

from steam_library_mcp.recommender import build_profile, filter_candidates, recommend_games
from steam_library_mcp.steam_api import SteamGame


class RecommenderTests(unittest.TestCase):
    def test_recommendation_prefers_library_overlap(self) -> None:
        profile_games = [
            SteamGame(
                appid=1,
                name="Rogue Deckbuilder",
                type="game",
                playtime_minutes=1200,
                genres=["Strategy", "RPG"],
                categories=["Single-player", "Steam Achievements"],
                developers=["Card Forge"],
                publishers=["Card Forge"],
            ),
            SteamGame(
                appid=2,
                name="Action Roguelite",
                type="game",
                playtime_minutes=900,
                genres=["Action", "RPG"],
                categories=["Single-player", "Controller"],
                developers=["Dash Labs"],
                publishers=["Dash Labs"],
            ),
        ]
        profile, _ = build_profile(profile_games, steam_id="123")

        matching_candidate = SteamGame(
            appid=10,
            name="Fresh Deck Tactics",
            type="game",
            genres=["Strategy", "RPG"],
            categories=["Single-player"],
            developers=["Card Forge"],
            publishers=["Indie Pub"],
            recommendation_total=5000,
            release_date=date.today() - timedelta(days=10),
            steam_url="https://store.steampowered.com/app/10/",
            screenshots=["https://example.com/shot1.jpg"],
            short_description="Tactical deckbuilding roguelite.",
            review_summary={
                "review_score_desc": "Very Positive",
                "review_score": 8,
                "total_reviews": 1500,
                "total_positive": 1300,
                "total_negative": 200,
                "positive_ratio": 0.8667,
            },
        )
        weak_candidate = SteamGame(
            appid=11,
            name="Sports Party 2026",
            type="game",
            genres=["Sports"],
            categories=["Multi-player"],
            developers=["Field House"],
            publishers=["Field House"],
            recommendation_total=8000,
            release_date=date.today() - timedelta(days=5),
            steam_url="https://store.steampowered.com/app/11/",
        )

        result = recommend_games(
            steam_id="123",
            profile=profile,
            candidates=[weak_candidate, matching_candidate],
            max_results=2,
            exclude_free_to_play=True,
        )

        self.assertEqual(result.recommendations[0].appid, 10)
        self.assertGreater(
            result.recommendations[0].score,
            result.recommendations[1].score,
        )
        self.assertEqual(
            result.recommendations[0].review_summary.review_score_desc,
            "Very Positive",
        )
        self.assertEqual(
            result.recommendations[0].screenshots,
            ["https://example.com/shot1.jpg"],
        )

    def test_profile_rejects_non_games(self) -> None:
        with self.assertRaises(ValueError):
            build_profile(
                [
                    SteamGame(
                        appid=77,
                        name="Soundtrack",
                        type="music",
                        playtime_minutes=60,
                        genres=[],
                        categories=[],
                    )
                ],
                steam_id="123",
            )

    def test_recommendation_filters_drop_nsfw_low_review_and_overpriced_games(self) -> None:
        profile_games = [
            SteamGame(
                appid=1,
                name="Action RPG Mainstay",
                type="game",
                playtime_minutes=1200,
                genres=["Action", "RPG"],
                categories=["Single-player", "Steam Achievements"],
            ),
        ]
        profile, _ = build_profile(profile_games, steam_id="123")

        good_candidate = SteamGame(
            appid=10,
            name="Clean Hit",
            type="game",
            genres=["Action", "RPG"],
            categories=["Single-player"],
            recommendation_total=8000,
            release_date=date.today() - timedelta(days=14),
            price_final=99900,
            review_summary={
                "review_score_desc": "Very Positive",
                "total_reviews": 5000,
            },
        )
        nsfw_candidate = SteamGame(
            appid=11,
            name="Adult Only Mystery",
            type="game",
            genres=["Action", "RPG"],
            categories=["Single-player"],
            recommendation_total=9000,
            release_date=date.today() - timedelta(days=14),
            price_final=49900,
            content_descriptor_notes="Contains explicit adult sexual content and nudity.",
            review_summary={
                "review_score_desc": "Positive",
                "total_reviews": 5000,
            },
        )
        low_review_candidate = SteamGame(
            appid=12,
            name="Tiny Launch",
            type="game",
            genres=["Action", "RPG"],
            categories=["Single-player"],
            recommendation_total=100,
            release_date=date.today() - timedelta(days=14),
            price_final=49900,
            review_summary={
                "review_score_desc": "Positive",
                "total_reviews": 5,
            },
        )
        overpriced_candidate = SteamGame(
            appid=13,
            name="Too Expensive",
            type="game",
            genres=["Action", "RPG"],
            categories=["Single-player"],
            recommendation_total=9000,
            release_date=date.today() - timedelta(days=14),
            price_final=199900,
            review_summary={
                "review_score_desc": "Very Positive",
                "total_reviews": 9000,
            },
        )
        wrong_genre_candidate = SteamGame(
            appid=14,
            name="City Builder",
            type="game",
            genres=["Simulation"],
            categories=["Single-player"],
            recommendation_total=9000,
            release_date=date.today() - timedelta(days=14),
            price_final=49900,
            review_summary={
                "review_score_desc": "Very Positive",
                "total_reviews": 9000,
            },
        )

        result = recommend_games(
            steam_id="123",
            profile=profile,
            candidates=[
                nsfw_candidate,
                low_review_candidate,
                overpriced_candidate,
                wrong_genre_candidate,
                good_candidate,
            ],
            max_results=5,
            exclude_free_to_play=True,
            exclude_nsfw=True,
            min_reviews=1000,
            max_price=1000,
            must_have_genres=["Action", "RPG"],
        )

        self.assertEqual([item.appid for item in result.recommendations], [10])

    def test_filter_candidates_supports_categories_and_text_query(self) -> None:
        candidates = [
            SteamGame(
                appid=21,
                name="Story Machine",
                type="game",
                genres=["Adventure"],
                categories=["Single-player", "Steam Achievements"],
                short_description="A narrative mystery about memories and loss.",
            ),
            SteamGame(
                appid=22,
                name="Arcade Arena",
                type="game",
                genres=["Action"],
                categories=["Multi-player"],
                short_description="Fast rounds and score chasing.",
            ),
        ]

        result = filter_candidates(
            candidates=candidates,
            owned_ids=None,
            exclude_free_to_play=True,
            exclude_nsfw=True,
            must_have_categories=["Single-player"],
            text_query="narrative mystery",
        )

        self.assertEqual([candidate.appid for candidate in result], [21])


if __name__ == "__main__":
    unittest.main()
