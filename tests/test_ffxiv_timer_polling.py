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
        self.cog._send = AsyncMock(return_value=True)
        self.cog._send_timer_relay = AsyncMock(return_value=True)
        self.delivered = {}

        def record(key, occurrence=None):
            if occurrence is None:
                return self.delivered.get(key)
            self.delivered[key] = occurrence

        self.cog._delivery_record = record

    async def test_ocean_alert_can_recover_throughout_registration(self):
        departure = timers._of_window_start(88)
        for checked in [departure - 901, departure - 850, departure - 20, departure + 1]:
            await self.cog._check_ocean(now=checked)
        self.cog._send.assert_awaited_once()
        self.assertIn(f'<t:{departure}:F>', self.cog._send.await_args.args[1]['description'])

    async def _wait_for_relays(self):
        await asyncio.gather(*self.cog._relay_tasks.values())

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_failed_fluxer_delivery_retries_without_repeating_discord(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        self.cog._send.side_effect = [False, True]
        departure = timers._of_window_start(88)
        for now in (departure - 600, departure - 500, departure - 400):
            await self.cog._check_ocean(now=now)
            await self._wait_for_relays()
        self.assertEqual(self.cog._send.await_count, 2)
        self.cog._send_timer_relay.assert_awaited_once()
        self.assertEqual(self.cog._send_timer_relay.await_args.args[1:3], ('ocean', departure))

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', '')
    async def test_unconfigured_relay_does_not_block_fluxer(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        await self.cog._check_ocean(now=timers._of_window_start(88) - 300)
        self.cog._send.assert_awaited_once()
        self.cog._send_timer_relay.assert_not_awaited()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_blocked_discord_does_not_block_fluxer(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        started, release = asyncio.Event(), asyncio.Event()

        async def blocked(*args):
            started.set()
            await release.wait()
            return True

        self.cog._send_timer_relay.side_effect = blocked
        try:
            await self.cog._check_ocean(now=timers._of_window_start(88) - 300)
            await asyncio.wait_for(started.wait(), 1)
            self.cog._send.assert_awaited_once()
        finally:
            release.set()
            await self._wait_for_relays()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_gathering_requests_one_board_per_platform_and_no_individual_posts(self):
        self.cfg.update(event_type='ffxiv_gathering', has_discord_destination=True)
        now = 420_002
        await self.cog._check_gathering(now=now)
        await self._wait_for_relays()
        self.cog._send.assert_not_awaited()
        self.assertEqual(
            [call.args[1:] for call in self.cog._send_timer_relay.await_args_list],
            [('board', now, None), ('fluxer-board', now, None)],
        )

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_fluxer_board_does_not_need_a_discord_webhook(self):
        self.cfg.update(event_type='ffxiv_resets', has_discord_destination=False)
        tuesday = int(datetime(2026, 12, 8, 9, tzinfo=timezone.utc).timestamp())
        await self.cog._check_resets(now=tuesday)
        await self._wait_for_relays()
        self.cog._send.assert_not_awaited()
        self.cog._send_timer_relay.assert_awaited_once_with(self.cfg, 'fluxer-board', tuesday, None)

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_disabled_board_configuration_does_not_post(self):
        self.cfg.update(event_type='ffxiv_gathering', is_enabled=False)
        await self.cog._check_gathering(now=420_002)
        await self._wait_for_relays()
        self.cog._send.assert_not_awaited()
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
