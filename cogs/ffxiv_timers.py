"""Refresh the Gathering, Ocean Fishing, and Reset boards."""

import asyncio
import time

import aiohttp
from fluxer import Cog
from sqlalchemy import text

from config import FFXIV_TIMER_RELAY_SECRET, db_session_scope, logger

# ---------------------------------------------------------------------------
GATHERING_POLL_SECONDS = 15
REAL_TIME_POLL_SECONDS = 30
TIMER_RELAY_URL = "http://questlog.casual-heroes.com/api/internal/ffxiv/timer-relay/"
TIMER_RELAY_SOCKET = "/run/casualheroes/casualheroes.sock"
MAX_RELAY_PENDING = 24

class FFXIVTimersCog(Cog):
    """Posts FFXIV gathering, ocean fishing, and reset alerts to configured channels."""

    def __init__(self, bot):
        super().__init__(bot)
        self._task_gathering = None
        self._task_ocean     = None
        self._task_resets    = None
        self._warned_unavailable_relay = False
        self._relay_tasks = {}
        self._relay_slots = asyncio.Semaphore(2)

    @Cog.listener()
    async def on_ready(self):
        if self._task_gathering is None or self._task_gathering.done():
            self._task_gathering = asyncio.ensure_future(self._loop_gathering())
        if self._task_ocean is None or self._task_ocean.done():
            self._task_ocean = asyncio.ensure_future(self._loop_ocean())
        if self._task_resets is None or self._task_resets.done():
            self._task_resets = asyncio.ensure_future(self._loop_resets())
        logger.info("FFXIVTimers: all timer loops started")

    async def cog_unload(self):
        tasks = [task for task in (self._task_gathering, self._task_ocean, self._task_resets,
                                   *self._relay_tasks.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------------
    # DB helpers
    # ------------------------------------------------------------------

    def _get_config(self, event_type):
        """Return the webhook config row for a given event_type, or None."""
        try:
            with db_session_scope() as db:
                row = db.execute(text(
                    "SELECT c.event_type, c.guild_id, c.channel_id, c.is_enabled, "
                    "(c.discord_webhook_url IS NOT NULL AND c.discord_webhook_url != '') "
                    "AS has_discord_destination FROM web_fluxer_webhook_configs c "
                    "LEFT JOIN web_fluxer_guild_channels ch ON c.guild_id=ch.guild_id AND c.channel_id=ch.channel_id "
                    "WHERE c.event_type=:e AND (ch.channel_id IS NOT NULL OR ("
                    "NULLIF(c.guild_id, '') IS NULL AND NULLIF(c.channel_id, '') IS NULL "
                    "AND NULLIF(c.discord_webhook_url, '') IS NOT NULL)) LIMIT 1"
                ), {'e': event_type}).fetchone()
                if row:
                    return dict(row._mapping)
                return None
        except Exception as e:
            logger.error(f"FFXIVTimers: error loading config for {event_type}: {e}")
            return None

    async def _send_timer_relay(self, cfg, slot, occurrence):
        try:
            connector = aiohttp.UnixConnector(path=TIMER_RELAY_SOCKET)
            timeout = aiohttp.ClientTimeout(total=12)
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.post(
                    TIMER_RELAY_URL,
                    headers={'X-FFXIV-Timer-Secret': FFXIV_TIMER_RELAY_SECRET, 'X-Forwarded-Proto': 'https'},
                    json={'event': cfg['event_type'], 'guild_id': str(cfg['guild_id'] or ''),
                          'channel_id': str(cfg['channel_id'] or ''), 'slot': slot,
                          'occurrence': occurrence, 'embed': None},
                    allow_redirects=False,
                ) as response:
                    if response.status == 200:
                        return (await response.json()).get('ok') is True
                    if response.status not in (409, 429):
                        logger.warning("FFXIVTimers: QuestLog timer relay returned HTTP %s", response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError) as error:
            logger.warning("FFXIVTimers: QuestLog timer relay failed (%s)", type(error).__name__)
        return False

    def _schedule_boards(self, cfg, checked_at, now):
        if not FFXIV_TIMER_RELAY_SECRET:
            if not self._warned_unavailable_relay:
                self._warned_unavailable_relay = True
                logger.warning("FFXIVTimers: QuestLog timer relay is not configured")
            return

        guild, channel = cfg.get("guild_id"), cfg.get("channel_id")
        if bool(guild) != bool(channel):
            return
        destination = (cfg["event_type"], guild, channel)
        slots = []
        if cfg.get("has_discord_destination"):
            slots.append("board")
        if guild and channel:
            slots.append("fluxer-board")
        for slot in slots:
            key = (*destination, slot)
            if key in self._relay_tasks or len(self._relay_tasks) >= MAX_RELAY_PENDING:
                continue
            task = asyncio.create_task(self._deliver_relay(cfg, slot, checked_at, now))
            self._relay_tasks[key] = task
            task.add_done_callback(lambda _, job=key: self._relay_tasks.pop(job, None))

    async def _deliver_relay(self, cfg, slot, checked_at, now):
        async with self._relay_slots:
            if (time.time() if now is None else now) < checked_at + 75:
                await self._send_timer_relay(cfg, slot, int(checked_at))

    async def _loop_gathering(self):
        await self._poll("gathering", self._check_gathering, interval=GATHERING_POLL_SECONDS)

    async def _check_gathering(self, *, now=None):
        await self._refresh_boards("ffxiv_gathering", now)

    async def _refresh_boards(self, event_type, now):
        cfg = await asyncio.to_thread(self._get_config, event_type)
        if cfg and cfg.get("is_enabled"):
            self._schedule_boards(cfg, time.time() if now is None else now, now)

    async def _loop_ocean(self):
        await self._poll("ocean fishing", self._check_ocean)

    async def _poll(self, name, check, *, interval=REAL_TIME_POLL_SECONDS):
        logger.info("FFXIVTimers: %s loop started", name)
        while True:
            try:
                await check()
            except Exception:
                logger.exception("FFXIVTimers: %s loop error", name)
            await asyncio.sleep(interval)

    async def _check_ocean(self, *, now=None):
        await self._refresh_boards("ffxiv_ocean", now)

    async def _loop_resets(self):
        await self._poll("resets", self._check_resets)

    async def _check_resets(self, *, now=None):
        await self._refresh_boards("ffxiv_resets", now)
