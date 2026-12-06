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
        self.cog._send_discord_relay = AsyncMock(return_value=True)
        self.delivered = {}

        def record(key, occurrence=None):
            if occurrence is None:
                return self.delivered.get(key)
            self.delivered[key] = occurrence

        self.cog._delivery_record = record
        self.node = {
            'id': 21, 'name': 'Gathering Fixture', 'times': [0], 'uptime': 180,
        }

    async def test_gathering_handles_midnight_warning_late_spawn_and_duplicate(self):
        midnight = timers.EORZEA_DAY_SECONDS * 100
        await self.cog._check_gathering([self.node], self.cfg, now=midnight - 7)
        await self.cog._check_gathering([self.node], self.cfg, now=midnight - 2)
        await self.cog._check_gathering([self.node], self.cfg, now=midnight + 23)
        await self.cog._check_gathering([self.node], self.cfg, now=midnight + 29)
        titles = [call.args[1]['title'] for call in self.cog._send.await_args_list]
        self.assertEqual(len(titles), 2)
        self.assertIn('Spawning Soon', titles[0])
        self.assertIn('Now Active', titles[1])

    async def test_gathering_does_not_replay_stale_spawns(self):
        midnight = timers.EORZEA_DAY_SECONDS * 100
        await self.cog._check_gathering([self.node], self.cfg, now=midnight + 61)
        self.cog._send.assert_not_awaited()

    async def test_ocean_alert_can_recover_throughout_registration(self):
        departure = timers._of_window_start(88)
        for checked in [departure - 901, departure - 850, departure - 20, departure + 1]:
            await self.cog._check_ocean(now=checked)
        self.cog._send.assert_awaited_once()
        self.assertIn(f'<t:{departure}:F>', self.cog._send.await_args.args[1]['description'])

    async def test_reset_recovers_after_missed_minute_and_stays_deduped_on_restart(self):
        tuesday = int(datetime(2026, 12, 8, 8, tzinfo=timezone.utc).timestamp())
        await self.cog._check_resets(now=tuesday + 4 * 60)
        replacement = timers.FFXIVTimersCog(SimpleNamespace())
        replacement._get_config = self.cog._get_config
        replacement._delivery_record = self.cog._delivery_record
        replacement._send = self.cog._send
        await replacement._check_resets(now=tuesday + 6 * 60)
        await replacement._check_resets(now=tuesday + 7 * 3600 + 5 * 60)
        titles = [call.args[1]['title'] for call in self.cog._send.await_args_list]
        self.assertEqual(titles, ['📅 Weekly Reset', '🔄 Daily Reset'])

    async def test_stale_reset_and_disabled_config_do_not_post(self):
        daily = int(datetime(2026, 12, 6, 15, tzinfo=timezone.utc).timestamp())
        await self.cog._check_resets(now=daily + timers.RESET_GRACE_SECONDS)
        self.cfg['is_enabled'] = False
        await self.cog._check_resets(now=daily + 90)
        self.cog._send.assert_not_awaited()

    async def _wait_for_discord(self):
        await asyncio.gather(*self.cog._discord_tasks.values())

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_failed_fluxer_delivery_retries_without_repeating_discord(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        self.cog._send.side_effect = [False, True]
        departure = timers._of_window_start(88)
        for now in (departure - 600, departure - 500, departure - 400):
            await self.cog._check_ocean(now=now)
            await self._wait_for_discord()
        self.assertEqual(self.cog._send.await_count, 2)
        self.cog._send_discord_relay.assert_awaited_once()
        self.assertEqual(self.cog._send_discord_relay.await_args.args[1:3], ('ocean', departure))

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', '')
    async def test_unconfigured_relay_does_not_block_fluxer(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        await self.cog._check_ocean(now=timers._of_window_start(88) - 300)
        self.cog._send.assert_awaited_once()
        self.cog._send_discord_relay.assert_not_awaited()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_blocked_discord_does_not_block_fluxer(self):
        self.cfg.update(event_type='ffxiv_ocean', has_discord_destination=True)
        started, release = asyncio.Event(), asyncio.Event()

        async def blocked(*args):
            started.set()
            await release.wait()
            return True

        self.cog._send_discord_relay.side_effect = blocked
        try:
            await self.cog._check_ocean(now=timers._of_window_start(88) - 300)
            await asyncio.wait_for(started.wait(), 1)
            self.cog._send.assert_awaited_once()
        finally:
            release.set()
            await self._wait_for_discord()

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_gathering_requests_one_board_for_simultaneous_spawns(self):
        self.cfg.update(event_type='ffxiv_gathering', has_discord_destination=True)
        midnight = timers.EORZEA_DAY_SECONDS * 100
        nodes = [self.node, {**self.node, 'id': 22}]
        await self.cog._check_gathering(nodes, self.cfg, now=midnight + 2)
        await self._wait_for_discord()
        await self.cog._check_gathering(nodes, self.cfg, now=midnight + 7)
        await self._wait_for_discord()
        self.assertEqual(self.cog._send.await_count, 2)
        self.cog._send_discord_relay.assert_awaited_once_with(self.cfg, 'board', midnight + 2, None)

    @patch.object(timers, 'FFXIV_TIMER_RELAY_SECRET', 'fixture')
    async def test_resets_refresh_board_outside_fluxer_reset_window(self):
        self.cfg.update(event_type='ffxiv_resets', has_discord_destination=True)
        tuesday = int(datetime(2026, 12, 8, 9, tzinfo=timezone.utc).timestamp())
        await self.cog._check_resets(now=tuesday)
        await self._wait_for_discord()
        self.cog._send.assert_not_awaited()
        self.cog._send_discord_relay.assert_awaited_once_with(self.cfg, 'board', tuesday, None)
