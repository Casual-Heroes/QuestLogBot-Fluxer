"""Refresh gathering/reset boards and send Ocean Fishing registration alerts."""

import asyncio
import hashlib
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

# ---------------------------------------------------------------------------
# Ocean Fishing registration uses the same 15-minute window as QuestLog.
# ---------------------------------------------------------------------------
_OF_EPOCH_ANCHOR     = 1593302400  # 2020-06-28 00:00:00 UTC - known window 0 start
_OF_WINDOW_DURATION  = 7200        # 2 hours per window
_OF_REG_OFFSET       = 900         # 15-minute registration window

_OF_ROUTES = [
    {'name': 'Indigo Route',    'color': 'indigo', 'stops': ['Bloodbrine Sea',  'Rothlyt Sound',       'Northern Strait of Merlthor'], 'times': ['Day',    'Sunset',  'Night'],   'blue_fish': ['Hafgufa', 'Seafaring Toad'], 'achievement_fish': ['Hafgufa', 'Seafaring Toad', 'Coral Manta']},
    {'name': 'Ruby Route',      'color': 'red',    'stops': ['Rhotano Sea',     'Cieldalaes Margin',   'Galadion Bay'],                 'times': ['Night',  'Day',     'Evening'], 'blue_fish': ['Stonescale'],               'achievement_fish': ['Stonescale', 'Gilled Topknot']},
    {'name': 'Indigo Route',    'color': 'indigo', 'stops': ['Bloodbrine Sea',  'Rothlyt Sound',       'Northern Strait of Merlthor'], 'times': ['Night',  'Day',     'Sunset'],  'blue_fish': ['Hafgufa', 'Seafaring Toad'], 'achievement_fish': ['Hafgufa', 'Seafaring Toad', 'Coral Manta']},
    {'name': 'Ruby Route',      'color': 'red',    'stops': ['Rhotano Sea',     'Cieldalaes Margin',   'Galadion Bay'],                 'times': ['Evening','Night',   'Day'],     'blue_fish': ['Stonescale'],               'achievement_fish': ['Stonescale', 'Gilled Topknot']},
    {'name': 'Indigo Route',    'color': 'indigo', 'stops': ['Bloodbrine Sea',  'Rothlyt Sound',       'Northern Strait of Merlthor'], 'times': ['Sunset', 'Night',   'Day'],     'blue_fish': ['Hafgufa', 'Seafaring Toad'], 'achievement_fish': ['Hafgufa', 'Seafaring Toad', 'Coral Manta']},
    {'name': 'Ruby Route',      'color': 'red',    'stops': ['Rhotano Sea',     'Cieldalaes Margin',   'Galadion Bay'],                 'times': ['Day',    'Evening', 'Night'],   'blue_fish': ['Stonescale'],               'achievement_fish': ['Stonescale', 'Gilled Topknot']},
    {'name': 'Indigo Route',    'color': 'indigo', 'stops': ['Bloodbrine Sea',  'Rothlyt Sound',       'Northern Strait of Merlthor'], 'times': ['Day',    'Night',   'Sunset'],  'blue_fish': ['Hafgufa', 'Seafaring Toad'], 'achievement_fish': ['Hafgufa', 'Seafaring Toad', 'Coral Manta']},
    {'name': 'Ruby Route',      'color': 'red',    'stops': ['Rhotano Sea',     'Cieldalaes Margin',   'Galadion Bay'],                 'times': ['Sunset', 'Day',     'Evening'], 'blue_fish': ['Stonescale'],               'achievement_fish': ['Stonescale', 'Gilled Topknot']},
]

def _of_window_start(window_num):
    return _OF_EPOCH_ANCHOR + window_num * _OF_WINDOW_DURATION

def _current_of_window_num(ts=None):
    ts = time.time() if ts is None else ts
    return int((ts - _OF_EPOCH_ANCHOR) // _OF_WINDOW_DURATION)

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
                    "JOIN web_fluxer_guild_channels ch ON c.guild_id=ch.guild_id AND c.channel_id=ch.channel_id "
                    "WHERE c.event_type=:e LIMIT 1"
                ), {'e': event_type}).fetchone()
                if row:
                    return dict(row._mapping)
                return None
        except Exception as e:
            logger.error(f"FFXIVTimers: error loading config for {event_type}: {e}")
            return None

    async def _send_timer_relay(self, cfg, slot, occurrence, embed):
        try:
            connector = aiohttp.UnixConnector(path=TIMER_RELAY_SOCKET)
            timeout = aiohttp.ClientTimeout(total=12)
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.post(
                    TIMER_RELAY_URL,
                    headers={'X-FFXIV-Timer-Secret': FFXIV_TIMER_RELAY_SECRET, 'X-Forwarded-Proto': 'https'},
                    json={'event': cfg['event_type'], 'guild_id': str(cfg['guild_id']),
                          'channel_id': str(cfg['channel_id']), 'slot': slot,
                          'occurrence': occurrence, 'embed': embed},
                    allow_redirects=False,
                ) as response:
                    if response.status == 200:
                        return (await response.json()).get('ok') is True
                    if response.status not in (409, 429):
                        logger.warning("FFXIVTimers: QuestLog timer relay returned HTTP %s", response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError) as error:
            logger.warning("FFXIVTimers: QuestLog timer relay failed (%s)", type(error).__name__)
        return False

    def _schedule_relay(self, cfg, key, slot, occurrence, deadline, make_embed, now):
        if slot != 'fluxer-board' and not cfg.get('has_discord_destination'):
            return
        if not FFXIV_TIMER_RELAY_SECRET:
            if not self._warned_unavailable_relay:
                self._warned_unavailable_relay = True
                logger.warning("FFXIVTimers: QuestLog timer relay is not configured")
            return
        job = (key, None if slot in ('board', 'fluxer-board') else occurrence)
        if job in self._relay_tasks or len(self._relay_tasks) >= MAX_RELAY_PENDING:
            return
        self._relay_tasks[job] = asyncio.create_task(
            self._deliver_relay(cfg, key, slot, occurrence, deadline, make_embed, now)
        )
        self._relay_tasks[job].add_done_callback(lambda _: self._relay_tasks.pop(job, None))

    def _schedule_boards(self, cfg, checked_at, now):
        destination = (cfg["event_type"], str(cfg["guild_id"]), str(cfg["channel_id"]))
        for slot in ("board", "fluxer-board"):
            self._schedule_relay(cfg, (*destination, slot), slot, int(checked_at),
                                 checked_at + 75, lambda: None, now)

    async def _deliver_relay(self, cfg, key, slot, occurrence, deadline, make_embed, now):
        try:
            async with self._relay_slots:
                if (time.time() if now is None else now) >= deadline:
                    return
                if slot in ("board", "fluxer-board"):
                    await self._send_timer_relay(cfg, slot, occurrence, None)
                    return
                last = await asyncio.to_thread(self._delivery_record, key)
                if last is not None and last >= occurrence:
                    return
                if (time.time() if now is None else now) >= deadline:
                    return
                if await self._send_timer_relay(cfg, slot, occurrence, make_embed()):
                    await asyncio.to_thread(self._delivery_record, key, occurrence)
        except Exception as error:
            logger.warning("FFXIVTimers: could not record a timer relay delivery (%s)", type(error).__name__)

    async def _send(self, channel_id, embed):
        try:
            message = await self.bot._http.send_message(str(channel_id), embeds=[embed])
            return bool(message and message.get('id'))
        except Exception as error:
            logger.warning("FFXIVTimers: send to %s failed (%s)", channel_id, type(error).__name__)
            return False

    @staticmethod
    def _delivery_record(key, occurrence=None):
        with db_session_scope() as db:
            if occurrence is None:
                value = db.execute(text(
                    "SELECT value FROM web_site_config WHERE `key`=:key"
                ), {'key': key}).scalar()
                return int(value) if value else None
            db.execute(text(
                "INSERT INTO web_site_config (`key`, value, updated_at) VALUES (:key,:value,:now) "
                "ON DUPLICATE KEY UPDATE value=GREATEST(CAST(value AS UNSIGNED),:value), updated_at=:now"
            ), {'key': key, 'value': occurrence, 'now': int(time.time())})

    async def _deliver(self, cfg, slot, occurrence, deadline, make_embed, *, now=None):
        """Remember confirmed sends per destination and stable timer slot."""
        if (time.time() if now is None else now) >= deadline:
            return
        destination = f"{cfg['guild_id']}:{cfg['channel_id']}"
        for platform in ('discord', 'fluxer'):
            digest = hashlib.sha256(f"{platform}:{destination}:{slot}".encode()).hexdigest()
            key = f"ffxiv_timer:{digest[:40]}"
            if platform == 'discord':
                self._schedule_relay(cfg, key, slot, occurrence, deadline, make_embed, now)
                continue
            last = await asyncio.to_thread(self._delivery_record, key)
            if last is not None and last >= occurrence:
                continue
            if (time.time() if now is None else now) >= deadline:
                continue
            if await self._send(cfg['channel_id'], make_embed()):
                await asyncio.to_thread(self._delivery_record, key, occurrence)

    async def _loop_gathering(self):
        await self._poll("gathering", self._check_gathering, interval=GATHERING_POLL_SECONDS)

    async def _check_gathering(self, *, now=None):
        await self._refresh_boards("ffxiv_gathering", now)

    async def _refresh_boards(self, event_type, now):
        cfg = await asyncio.to_thread(self._get_config, event_type)
        if cfg and cfg.get("is_enabled") and cfg.get("channel_id"):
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
        cfg = await asyncio.to_thread(self._get_config, 'ffxiv_ocean')
        if not cfg or not cfg.get('is_enabled') or not cfg.get('channel_id'):
            return

        checked_at = time.time() if now is None else now
        next_window = _current_of_window_num(checked_at) + 1
        departure = _of_window_start(next_window)
        if departure - _OF_REG_OFFSET <= checked_at < departure:
            route = _OF_ROUTES[next_window % len(_OF_ROUTES)]
            await self._deliver(cfg, 'ocean', departure, departure,
                                lambda: self._ocean_embed(route, departure), now=now)

    def _ocean_embed(self, route, departure_ts):
        dep_str = f'<t:{departure_ts}:F>'
        color = 0x5865F2 if route['color'] == 'indigo' else 0xED4245

        stops_val = '\n'.join(
            f'{stop} ({time_of_day})'
            for stop, time_of_day in zip(route['stops'], route['times'])
        )
        blue_val = ', '.join(route.get('blue_fish', [])) or 'None this run'

        return {
            'title': f'🎣 Ocean Fishing - Registration Now Open!',
            'url': 'https://questlog.casual-heroes.com/ffxiv/tools/ocean-fishing/',
            'description': f'**{route["name"]}** departing {dep_str}\nRegistration closes at departure. Board at the Limsa Lominsa Lower Decks (hawker\'s stall).',
            'color': color,
            'fields': [
                {'name': 'Stops', 'value': stops_val, 'inline': False},
                {'name': 'Blue / Achievement Fish', 'value': blue_val, 'inline': False},
            ],
            'footer': {'text': 'questlog.casual-heroes.com/ffxiv/tools/ocean-fishing/'},
        }

    # ------------------------------------------------------------------
    # Resets loop
    # ------------------------------------------------------------------

    async def _loop_resets(self):
        await self._poll("resets", self._check_resets)

    async def _check_resets(self, *, now=None):
        await self._refresh_boards("ffxiv_resets", now)
