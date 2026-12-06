import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cogs import ffxiv_timers as timers


class FFXIVTimerPollingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = {
            'guild_id': '1234', 'channel_id': '5678', 'is_enabled': True,
        }
        self.cog = timers.FFXIVTimersCog(SimpleNamespace())
        self.cog._get_config = Mock(return_value=self.cfg)
        self.cog._send_timer_relay = AsyncMock(return_value=True)

    async def _wait_for_relays(self):
        await asyncio.gather(*self.cog._relay_tasks.values())

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_ocean_requests_both_boards_even_outside_registration(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        now = 1593302400 + 3600
        await self.cog._check_ocean(now=now)
        await self._wait_for_relays()
        self.cog._get_config.assert_called_once_with('ffxiv_ocean')
        self.assertCountEqual(
            [call.args[1:] for call in self.cog._send_timer_relay.await_args_list],
            [('board', now), ('fluxer-board', now)],
        )

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', '')
    async def test_unconfigured_relay_has_no_individual_post_fallback(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        await self.cog._check_ocean(now=1593302400 - 300)
        self.assertFalse(self.cog._relay_tasks)
        self.cog._send_timer_relay.assert_not_awaited()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_slow_ocean_discord_request_does_not_block_the_fluxer_board(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        fluxer_sent, release = asyncio.Event(), asyncio.Event()

        async def blocked(cfg, slot, occurrence):
            if slot == 'board':
                await release.wait()
            else:
                fluxer_sent.set()
            return True

        self.cog._send_timer_relay.side_effect = blocked
        try:
            await self.cog._check_ocean(now=1593302400 - 300)
            await asyncio.wait_for(fluxer_sent.wait(), 1)
        finally:
            release.set()
            await self._wait_for_relays()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_gathering_requests_one_board_per_platform_and_no_individual_posts(self):
        self.cfg.update(event_type='ffxiv_gathering', has_discord_destination=True)
        now = 420_002
        await self.cog._check_gathering(now=now)
        await self._wait_for_relays()
        self.assertEqual(
            [call.args[1:] for call in self.cog._send_timer_relay.await_args_list],
            [('board', now), ('fluxer-board', now)],
        )

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_fluxer_board_does_not_need_a_discord_webhook(self):
        self.cfg.update(event_type='ffxiv_resets', has_discord_destination=False)
        tuesday = int(datetime(2026, 12, 8, 9, tzinfo=timezone.utc).timestamp())
        await self.cog._check_resets(now=tuesday)
        await self._wait_for_relays()
        self.cog._send_timer_relay.assert_awaited_once_with(self.cfg, 'fluxer-board', tuesday)

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_disabled_board_configuration_does_not_post(self):
        self.cfg.update(event_type='ffxiv_gathering', is_enabled=False)
        await self.cog._check_gathering(now=420_002)
        await self._wait_for_relays()
        self.cog._send_timer_relay.assert_not_awaited()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_gathering_coalesces_in_flight_board_updates(self):
        self.cfg.update(event_type='ffxiv_gathering', has_discord_destination=True)
        release = asyncio.Event()

        async def blocked(*args):
            await release.wait()
            return True

        self.cog._send_timer_relay.side_effect = blocked
        try:
            await self.cog._check_gathering(now=420_002)
            await self.cog._check_gathering(now=420_017)
            self.assertEqual(len(self.cog._relay_tasks), 2)
        finally:
            release.set()
            await self._wait_for_relays()
        self.assertEqual(self.cog._send_timer_relay.await_count, 2)

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_webhook_only_schedules_only_the_discord_board(self):
        self.cfg.update(event_type='ffxiv_ocean', guild_id=None, channel_id=None, has_discord_destination=True)
        await self.cog._check_ocean(now=1593302400)
        await self._wait_for_relays()
        self.cog._send_timer_relay.assert_awaited_once_with(self.cfg, 'board', 1593302400)

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_partial_fluxer_binding_does_not_schedule(self):
        self.cfg.update(event_type='ffxiv_ocean', guild_id='1234', channel_id=None, has_discord_destination=True)
        await self.cog._check_ocean(now=1593302400)
        self.assertFalse(self.cog._relay_tasks)
        self.cog._send_timer_relay.assert_not_awaited()

    def test_due_configs_accept_webhook_only_and_reject_stale_fluxer_bindings(self):
        from sqlalchemy import create_engine, text

        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.execute(text(
                'CREATE TABLE web_fluxer_webhook_configs (event_type TEXT, guild_id TEXT, channel_id TEXT, '
                'is_enabled INTEGER, discord_webhook_url TEXT)'
            ))
            connection.execute(text('CREATE TABLE web_fluxer_guild_channels (guild_id TEXT, channel_id TEXT)'))
            connection.execute(text(
                'INSERT INTO web_fluxer_webhook_configs VALUES '
                "('ffxiv_ocean', NULL, NULL, 1, 'fixture'), "
                "('ffxiv_gathering', '1234', '5678', 1, 'fixture'), "
                "('ffxiv_resets', '', '', 1, NULL)"
            ))
        with patch.object(timers, 'db_session_scope', side_effect=engine.connect):
            ocean = timers.FFXIVTimersCog._get_config(self.cog, 'ffxiv_ocean')
            stale = timers.FFXIVTimersCog._get_config(self.cog, 'ffxiv_gathering')
            no_destination = timers.FFXIVTimersCog._get_config(self.cog, 'ffxiv_resets')
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO web_fluxer_guild_channels VALUES ('1234', '5678')"))
        with patch.object(timers, 'db_session_scope', side_effect=engine.connect):
            bound = timers.FFXIVTimersCog._get_config(self.cog, 'ffxiv_gathering')

        self.assertTrue(ocean['has_discord_destination'])
        self.assertIsNone(ocean['guild_id'])
        self.assertIsNone(stale)
        self.assertIsNone(no_destination)
        self.assertEqual(bound['channel_id'], '5678')
