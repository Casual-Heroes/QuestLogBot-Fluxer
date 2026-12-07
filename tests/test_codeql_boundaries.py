import unittest
from unittest.mock import Mock, patch

import config
from cogs import bridge
from utils import igdb


class CodeQLBoundaryTests(unittest.TestCase):
    def test_bridge_places_standalone_links_below_the_sender(self):
        self.assertEqual(
            bridge._format_bridged("D", "Player", "https://example.com/a https://example.com/b"),
            "**[D] Player:**\nhttps://example.com/a https://example.com/b",
        )
        self.assertEqual(
            bridge._format_bridged("D", "Player", "Watch https://example.com/a"),
            "**[D] Player:** Watch https://example.com/a",
        )
        self.assertFalse(bridge._has_only_urls("https://"))

    def test_steam_url_uses_a_canonical_store_link(self):
        self.assertEqual(
            igdb._game_website({"url": "https://store.steampowered.com/app/123/Game/?l=english"}),
            {"url": "https://store.steampowered.com/app/123/", "category": 13},
        )
        self.assertIsNone(igdb._game_website({"category": 13, "url": "https://example.com/app/123/"}))

    def test_website_provider_must_match_its_hostname(self):
        for url, category in (
            ("https://store.epicgames.com/example", 16),
            ("https://www.gog.com/game/example", 17),
            ("https://discord.gg/example", 18),
        ):
            with self.subTest(category=category):
                self.assertEqual(igdb._game_website({"url": url}), {"url": url, "category": category})
                self.assertIsNone(igdb._game_website({"url": "https://example.com", "category": category}))

    def test_db_parameter_logging_is_disabled(self):
        with patch.object(config, "_engine", None), patch.object(config, "create_engine") as create_engine:
            with patch.object(config, "get_database_url", return_value="sqlite://"):
                config.get_engine()
        self.assertTrue(create_engine.call_args.kwargs["hide_parameters"])

    def test_db_failure_logs_only_the_exception_type(self):
        session = Mock()
        with patch.object(config, "get_session_factory", return_value=lambda: session):
            with self.assertLogs(config.logger, level="ERROR") as records:
                with self.assertRaises(RuntimeError):
                    with config.db_session_scope():
                        raise RuntimeError("synthetic transaction details")
        self.assertIn("RuntimeError", records.output[0])
        self.assertNotIn("synthetic transaction details", records.output[0])
        session.rollback.assert_called_once()
        session.close.assert_called_once()
