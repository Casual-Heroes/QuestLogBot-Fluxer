# cogs/ffxiv_timers.py - FFXIV Timer Alerts for QuestLogFluxer
#
# Posts three types of time-based alerts to configured Fluxer channels:
#   1. Gathering nodes  - warning X minutes before unspoiled/legendary nodes spawn in Eorzea time
#   2. Ocean Fishing    - registration-open alert 15 min before each 2-hour departure window
#   3. Daily/Weekly resets - reminder when daily (15:00 UTC) and weekly (Tue 08:00 UTC) resets hit
#
# Destinations are configured in QuestLog Admin Broadcasts.
# Node data loaded from ffxiv_gathering_nodes.json (same file the website uses).

import asyncio
import hashlib
import json
import math
import time
import os
from datetime import datetime, timezone

import aiohttp
from fluxer import Cog
from sqlalchemy import text

from config import FFXIV_TIMER_RELAY_SECRET, db_session_scope, logger

# ---------------------------------------------------------------------------
# Eorzea time constants
# ---------------------------------------------------------------------------
EORZEA_DAY_SECONDS = 4200
EORZEA_HOUR_SECONDS = EORZEA_DAY_SECONDS // 24
EORZEA_MINUTE_SECONDS = EORZEA_HOUR_SECONDS / 60
GATHERING_ACTIVE_GRACE = 60
RESET_GRACE_SECONDS = 30 * 60
GATHERING_POLL_SECONDS = 5
REAL_TIME_POLL_SECONDS = 30
DISCORD_RELAY_URL = "http://questlog.casual-heroes.com/api/internal/ffxiv/timer-relay/"
DISCORD_RELAY_SOCKET = "/run/casualheroes/casualheroes.sock"
MAX_DISCORD_PENDING = 24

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

# ---------------------------------------------------------------------------
# Gathering node data
# ---------------------------------------------------------------------------
_NODES_PATH_CURRENT = '/srv/ch-webserver/app/ffxiv/static/data/ffxiv_gathering_nodes.json'
_NODES_PATH = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'ch-webserver', 'app', 'static', 'data', 'ffxiv_gathering_nodes.json')
_NODES_PATH_ALT = '/srv/ch-webserver/app/static/data/ffxiv_gathering_nodes.json'

def _load_nodes():
    for path in (_NODES_PATH_CURRENT, _NODES_PATH, _NODES_PATH_ALT):
        try:
            with open(os.path.abspath(path)) as f:
                return json.load(f)
        except Exception:
            pass
    logger.warning("FFXIVTimers: could not load ffxiv_gathering_nodes.json")
    return []

# Only include timed nodes (Unspoiled, Legendary, Ephemeral have spawn times)
TIMED_TYPES = {'Unspoiled', 'Legendary', 'Ephemeral'}

def _timed_nodes():
    return [n for n in _load_nodes() if n.get('limitType') in TIMED_TYPES and n.get('times')]

# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------
COLOR_GATHERING = 0x57C75E   # green
COLOR_OCEAN     = 0x5865F2   # indigo/blue
COLOR_RESETS    = 0xAB8BFF   # purple

JOB_COLORS = {'BTN': 0x57C75E, 'MIN': 0xA8A8A8, 'FSH': 0x5B9BD5}
JOB_ICONS  = {'BTN': '🌿', 'MIN': '⛏️', 'FSH': '🎣'}

# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

class FFXIVTimersCog(Cog):
    """Posts FFXIV gathering, ocean fishing, and reset alerts to configured channels."""

    def __init__(self, bot):
        super().__init__(bot)
        self._task_gathering = None
        self._task_ocean     = None
        self._task_resets    = None
        self._warned_unavailable_relay = False
        self._discord_tasks = {}
        self._board_poll_at = {}
        self._discord_slots = asyncio.Semaphore(2)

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
                                   *self._discord_tasks.values()) if task is not None]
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
                    "SELECT c.event_type, c.guild_id, c.channel_id, c.is_enabled, c.embed_footer, "
                    "c.embed_title, (c.discord_webhook_url IS NOT NULL AND c.discord_webhook_url != '') "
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

    async def _send_discord_relay(self, cfg, slot, occurrence, embed):
        try:
            connector = aiohttp.UnixConnector(path=DISCORD_RELAY_SOCKET)
            timeout = aiohttp.ClientTimeout(total=12)
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.post(
                    DISCORD_RELAY_URL,
                    headers={'X-FFXIV-Timer-Secret': FFXIV_TIMER_RELAY_SECRET, 'X-Forwarded-Proto': 'https'},
                    json={'event': cfg['event_type'], 'guild_id': str(cfg['guild_id']),
                          'channel_id': str(cfg['channel_id']), 'slot': slot,
                          'occurrence': occurrence, 'embed': embed},
                    allow_redirects=False,
                ) as response:
                    if response.status == 200:
                        return (await response.json()).get('ok') is True
                    if response.status not in (409, 429):
                        logger.warning("FFXIVTimers: QuestLog Discord relay returned HTTP %s", response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError) as error:
            logger.warning("FFXIVTimers: QuestLog Discord relay failed (%s)", type(error).__name__)
        return False

    def _schedule_discord(self, cfg, key, slot, occurrence, deadline, make_embed, now):
        if not cfg.get('has_discord_destination'):
            return
        if not FFXIV_TIMER_RELAY_SECRET:
            if not self._warned_unavailable_relay:
                self._warned_unavailable_relay = True
                logger.warning("FFXIVTimers: QuestLog Discord timer relay is not configured")
            return
        job = (key, None if slot == 'board' else occurrence)
        if job in self._discord_tasks or len(self._discord_tasks) >= MAX_DISCORD_PENDING:
            return
        self._discord_tasks[job] = asyncio.create_task(
            self._deliver_discord(cfg, key, slot, occurrence, deadline, make_embed, now)
        )
        self._discord_tasks[job].add_done_callback(lambda _: self._discord_tasks.pop(job, None))

    def _schedule_board(self, event, cfg, checked_at, now):
        destination = (event, str(cfg["guild_id"]), str(cfg["channel_id"]))
        if checked_at < self._board_poll_at.get(event, 0):
            return
        self._board_poll_at[event] = checked_at + 15
        self._schedule_discord(cfg, destination, "board", int(checked_at),
                               checked_at + 75, lambda: None, now)

    async def _deliver_discord(self, cfg, key, slot, occurrence, deadline, make_embed, now):
        try:
            async with self._discord_slots:
                if (time.time() if now is None else now) >= deadline:
                    return
                if slot == "board":
                    await self._send_discord_relay(cfg, slot, occurrence, None)
                    return
                last = await asyncio.to_thread(self._delivery_record, key)
                if last is not None and last >= occurrence:
                    return
                if (time.time() if now is None else now) >= deadline:
                    return
                if await self._send_discord_relay(cfg, slot, occurrence, make_embed()):
                    await asyncio.to_thread(self._delivery_record, key, occurrence)
        except Exception as error:
            logger.warning("FFXIVTimers: could not record a Discord timer delivery (%s)", type(error).__name__)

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
                if slot == 'ocean':
                    self._schedule_discord(cfg, key, slot, occurrence, deadline, make_embed, now)
                continue
            last = await asyncio.to_thread(self._delivery_record, key)
            if last is not None and last >= occurrence:
                continue
            if (time.time() if now is None else now) >= deadline:
                continue
            if await self._send(cfg['channel_id'], make_embed()):
                await asyncio.to_thread(self._delivery_record, key, occurrence)

    async def _loop_gathering(self):
        nodes = _timed_nodes()
        logger.info("FFXIVTimers: gathering loop started with %s timed nodes", len(nodes))
        cfg = None
        next_config_check = 0
        while True:
            try:
                if time.monotonic() >= next_config_check:
                    cfg = await asyncio.to_thread(self._get_config, 'ffxiv_gathering')
                    next_config_check = time.monotonic() + REAL_TIME_POLL_SECONDS
                await self._check_gathering(nodes, cfg)
            except Exception:
                logger.exception("FFXIVTimers: gathering loop error")
            await asyncio.sleep(GATHERING_POLL_SECONDS)

    async def _check_gathering(self, nodes, cfg, *, now=None):
        if not cfg or not cfg.get('is_enabled') or not cfg.get('channel_id'):
            return

        warn_min = max(0, min(60, int(cfg.get('embed_footer') or 5)))
        checked_at = time.time() if now is None else now
        self._schedule_board('ffxiv_gathering', cfg, checked_at, now)
        day = int(checked_at // EORZEA_DAY_SECONDS)
        due = []
        for node in nodes:
            for hour in node['times']:
                # Check the preceding day for active midnight spawns and the
                # upcoming day for warnings shortly before midnight.
                today_spawn = day * EORZEA_DAY_SECONDS + hour * EORZEA_HOUR_SECONDS
                last_spawn = today_spawn if today_spawn <= checked_at else today_spawn - EORZEA_DAY_SECONDS
                next_spawn = last_spawn + EORZEA_DAY_SECONDS
                uptime = node.get('uptime', 180)
                active_deadline = last_spawn + min(GATHERING_ACTIVE_GRACE, uptime * EORZEA_MINUTE_SECONDS)
                slot = f"gather:{node.get('id') or (node['name'], node.get('zone'), node.get('job'))}:{hour}"
                if checked_at < active_deadline:
                    due.append((active_deadline, slot + ':active', last_spawn, node, hour, uptime))
                if next_spawn - warn_min * EORZEA_MINUTE_SECONDS <= checked_at < next_spawn:
                    due.append((next_spawn, slot + ':warning', next_spawn, node, hour, uptime))

        for deadline, slot, occurrence, node, hour, uptime in sorted(due, key=lambda event: event[0]):
            if slot.endswith(':active'):
                def make_embed(node=node, hour=hour, uptime=uptime, occurrence=occurrence):
                    current = time.time() if now is None else now
                    remaining = max(1, math.ceil((occurrence + uptime * EORZEA_MINUTE_SECONDS - current) / 60))
                    return self._gathering_active_embed(node, hour, uptime, remaining)
            else:
                def make_embed(node=node, hour=hour, occurrence=occurrence):
                    current = time.time() if now is None else now
                    remaining = max(1, math.ceil((occurrence - current) / EORZEA_MINUTE_SECONDS))
                    return self._gathering_warning_embed(node, hour, remaining)
            await self._deliver(cfg, slot, occurrence, deadline, make_embed, now=now)

    def _gathering_warning_embed(self, node, spawn_et_hour, warn_min):
        job = node.get('job', '')
        color = JOB_COLORS.get(job, COLOR_GATHERING)
        icon = JOB_ICONS.get(job, '⏰')
        items = node.get('items', [])
        items_str = '\n'.join(f'- {i}' for i in items) if items else 'Unknown'
        coords = node.get('coords', [])
        coords_str = f"({coords[0]}, {coords[1]})" if len(coords) == 2 else ''
        return {
            'title': f'{icon} Node Spawning Soon - {node["name"]}',
            'url': 'https://questlog.casual-heroes.com/ffxiv/tools/gathering/',
            'description': f'**{warn_min} minutes** until this node spawns in Eorzea time.\n\nSpawns at **ET {spawn_et_hour:02d}:00**',
            'color': color,
            'fields': [
                {'name': 'Zone', 'value': node.get('zone', 'Unknown'), 'inline': True},
                {'name': 'Job / Level', 'value': f'{job} Lv{node.get("lvl", "?")}', 'inline': True},
                {'name': 'Coordinates', 'value': coords_str or 'N/A', 'inline': True},
                {'name': 'Items', 'value': items_str, 'inline': False},
            ],
            'footer': {'text': f'{node.get("limitType", "")} Node'},
        }

    def _gathering_active_embed(self, node, spawn_et_hour, uptime_min, remaining_minutes):
        job = node.get('job', '')
        color = JOB_COLORS.get(job, COLOR_GATHERING)
        icon = JOB_ICONS.get(job, '🌿')
        items = node.get('items', [])
        items_str = '\n'.join(f'- {i}' for i in items) if items else 'Unknown'
        coords = node.get('coords', [])
        coords_str = f"({coords[0]}, {coords[1]})" if len(coords) == 2 else ''
        return {
            'title': f'{icon} Node Now Active - {node["name"]}',
            'url': 'https://questlog.casual-heroes.com/ffxiv/tools/gathering/',
            'description': f'This node is **active now!** You have ~{remaining_minutes} real minutes.',
            'color': color,
            'fields': [
                {'name': 'Zone', 'value': node.get('zone', 'Unknown'), 'inline': True},
                {'name': 'Job / Level', 'value': f'{job} Lv{node.get("lvl", "?")}', 'inline': True},
                {'name': 'Coordinates', 'value': coords_str or 'N/A', 'inline': True},
                {'name': 'Items', 'value': items_str, 'inline': False},
            ],
            'footer': {'text': f'{node.get("limitType", "")} Node - ET {spawn_et_hour:02d}:00 for {uptime_min} ET minutes'},
        }

    # ------------------------------------------------------------------
    # Ocean Fishing loop
    # ------------------------------------------------------------------

    async def _loop_ocean(self):
        await self._poll("ocean fishing", self._check_ocean)

    async def _poll(self, name, check):
        logger.info("FFXIVTimers: %s loop started", name)
        while True:
            try:
                await check()
            except Exception:
                logger.exception("FFXIVTimers: %s loop error", name)
            await asyncio.sleep(REAL_TIME_POLL_SECONDS)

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
        cfg = await asyncio.to_thread(self._get_config, 'ffxiv_resets')
        if not cfg or not cfg.get('is_enabled') or not cfg.get('channel_id'):
            return

        checked_at = time.time() if now is None else now
        self._schedule_board('ffxiv_resets', cfg, checked_at, now)
        today = datetime.fromtimestamp(checked_at, tz=timezone.utc)
        flags = (cfg.get('embed_title') or 'daily,weekly').split(',')
        resets = (
            ('daily', today.replace(hour=15, minute=0, second=0, microsecond=0), self._daily_reset_embed),
            ('weekly', today.replace(hour=8, minute=0, second=0, microsecond=0), self._weekly_reset_embed),
        )
        for kind, reset_at, make_embed in resets:
            if kind not in flags or (kind == 'weekly' and today.weekday() != 1):
                continue
            occurrence = int(reset_at.timestamp())
            deadline = occurrence + RESET_GRACE_SECONDS
            if occurrence <= checked_at < deadline:
                await self._deliver(cfg, kind, occurrence, deadline,
                                    lambda make_embed=make_embed, reset_at=reset_at: make_embed(reset_at), now=now)

    def _daily_reset_embed(self, dt):
        date_str = dt.strftime('%A, %B %d')
        return {
            'title': '🔄 Daily Reset',
            'url': 'https://questlog.casual-heroes.com/ffxiv/tools/resets/',
            'description': f'**{date_str}** - Daily tasks have reset.',
            'color': COLOR_RESETS,
            'fields': [
                {'name': 'Resets Now', 'value': (
                    '- Duty Roulettes\n'
                    '- Beast Tribe Quests (allied society)\n'
                    '- Wondrous Tails stamps\n'
                    '- Custom Deliveries\n'
                    '- Cosmic Exploration (09:00 UTC)\n'
                    '- GC Daily Supply & Provisioning (20:00 UTC)'
                ), 'inline': False},
            ],
            'footer': {'text': 'questlog.casual-heroes.com/ffxiv/tools/resets/'},
        }

    def _weekly_reset_embed(self, dt):
        date_str = dt.strftime('%A, %B %d')
        return {
            'title': '📅 Weekly Reset',
            'url': 'https://questlog.casual-heroes.com/ffxiv/tools/resets/',
            'description': f'**{date_str}** - Weekly tasks have reset.',
            'color': COLOR_RESETS,
            'fields': [
                {'name': 'Resets Now', 'value': (
                    '- Normal Raids (4 turns)\n'
                    '- Alliance Raid\n'
                    '- Trials (Extreme)\n'
                    '- Savage Raids\n'
                    '- Ultimate Raids\n'
                    '- Weekly Challenge Log\n'
                    '- Hunt Elite Mark Bills\n'
                    '- Wondrous Tails book exchange\n'
                    '- Tomestone weekly cap reset'
                ), 'inline': False},
            ],
            'footer': {'text': 'questlog.casual-heroes.com/ffxiv/tools/resets/'},
        }
