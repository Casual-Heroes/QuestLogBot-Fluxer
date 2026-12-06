"""Read official North American Lodestone maintenance notices."""
import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

import aiohttp

ORIGIN = "https://na.finalfantasyxiv.com"
INDEX = ORIGIN + "/lodestone/news/category/2/"
DETAIL = re.compile(r"/lodestone/news/detail/[0-9a-f]{40}/?")
MAX_HTML = 1_500_000
_PACIFIC = {"PST": -8, "PDT": -7}
_MONTHS = {name.lower(): number for number, name in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1
)}
_DATE = r"(?P<{prefix}month>[A-Za-z]{{3}})\.?\s+(?P<{prefix}day>\d{{1,2}}),\s+(?P<{prefix}year>\d{{4}})"
_HOUR = r"(?P<{prefix}hour>\d{{1,2}}):(?P<{prefix}minute>\d{{2}})\s*(?P<{prefix}period>[ap])\.?m\.?"
_WINDOW = re.compile(
    "^" + _DATE.format(prefix="s") + r"\s+" + _HOUR.format(prefix="s")
    + r"\s+to\s+(?:" + _DATE.format(prefix="e") + r"\s+)?"
    + _HOUR.format(prefix="e") + r"\s*\((?P<tz>PST|PDT)\)$",
    re.I,
)
_TAGS = ("[Maintenance]", "[Follow-up]")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _NoticeHTML(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.title = []
        self.body = []
        self.in_article = False
        self.in_title = False
        self.body_depth = 0
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "a" and "ic__maintenance--list" in classes:
            href = attrs.get("href") or ""
            if DETAIL.fullmatch(href):
                self.links.append(href.rstrip("/"))
        if self.body_depth:
            if tag in {"br", "p", "li"}:
                self.body.append("\n")
            if tag not in _VOID:
                self.body_depth += 1
        elif tag == "div" and "news__detail__wrapper" in classes and self.in_article:
            self.body_depth = 1
        elif tag == "article" and "news__detail" in classes:
            self.in_article = True
        elif tag == "h1" and self.in_article:
            self.in_title = True

    def handle_endtag(self, tag):
        if self.body_depth and tag not in _VOID:
            self.body_depth -= 1
        if tag == "h1":
            self.in_title = False
        if tag == "article":
            self.in_article = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.body_depth:
            self.body.append(data)


def _epoch(parts, prefix, zone):
    def get(field):
        return parts[prefix + field] or parts["s" + field]

    hour = int(get("hour"))
    if not 1 <= hour <= 12:
        raise ValueError("Invalid clock hour")
    hour = hour % 12 + (12 if get("period").lower() == "p" else 0)
    return int(datetime(int(get("year")), _MONTHS[get("month").lower()], int(get("day")),
                        hour, int(get("minute")), tzinfo=zone).timestamp())


def _schedule(lines):
    region = ""
    reading_dates = False
    for line in lines:
        if line.startswith("■"):
            region = line.lstrip("■ ").strip()
        if line == "[Date & Time]":
            reading_dates = True
            continue
        if line.startswith("[") or line.startswith("■"):
            reading_dates = False
        if not reading_dates:
            continue
        match = _WINDOW.fullmatch(line)
        if not match:
            continue
        parts = match.groupdict()
        zone = timezone(timedelta(hours=_PACIFIC[parts["tz"].upper()]))
        try:
            start, end = _epoch(parts, "s", zone), _epoch(parts, "e", zone)
        except (ValueError, KeyError, OverflowError):
            continue
        if start < end:
            yield (region, start, end)


def _parse_notice(path, html):
    page = _NoticeHTML(html)
    heading = " ".join("".join(page.title).split())
    tag = next((tag for tag in _TAGS if heading.startswith(tag)), None)
    if not tag:
        return None
    title = heading[len(tag):].strip()
    lines = [" ".join(line.split()) for line in "".join(page.body).splitlines() if line.strip()]
    services = set()
    affected = False
    for line in lines:
        if line.startswith("["):
            affected = line in {"[Affected Service]", "[Affected Services]"}
        elif affected and line.startswith(("-", "・")):
            services.add(line.lstrip("-・ ").casefold())
    if "final fantasy xiv" in services:
        service = "Game servers"
    elif "the lodestone" in services:
        service = "The Lodestone"
    else:
        return None
    windows = list(dict.fromkeys(_schedule(lines)))[:10]
    if not windows:
        return None
    return path, tag, title, service, windows


def _notice_key(notice):
    _, tag, title, service, _ = notice
    # A separately published follow-up can revise the same dated notice.
    if tag == "[Follow-up]":
        title = re.split(r"(?<=\))\s*[:：]", title, maxsplit=1)[0]
    return service, " ".join(title.casefold().replace("(", " (").split())


def _embed(original, revision, now):
    path, _, title, service, _ = original
    source, tag, _, _, windows = revision
    end = max(w[2] for w in windows)
    status = ("Complete" if now >= end else "In progress" if any(
        start_at <= now < end_at for _, start_at, end_at in windows
    ) else "Upcoming")
    fields = [{"name": "Status", "value": status, "inline": False}]
    for region, start_at, end_at in windows:
        fields.append({
            "name": region[:160] or service,
            "value": f"Starts <t:{start_at}:F>\nEnds <t:{end_at}:F>",
            "inline": False,
        })
    return {
        "message_key": "ffxiv-maintenance:" + path.rsplit("/", 1)[1],
        "title": title[:256],
        "description": f"{service} maintenance" + (" · Lodestone follow-up" if tag == "[Follow-up]" else ""),
        "url": ORIGIN + source,
        "color": 0xAB8BFF,
        "fields": fields,
        "footer": "Final Fantasy XIV · The Lodestone",
        "maintenance_ended": now >= end,
    }


async def _fetch(session, url):
    async with session.get(url, allow_redirects=False, headers={"User-Agent": "QuestLog-FFXIV-Maintenance/1.0"}) as response:
        if response.status != 200 or response.content_type != "text/html":
            raise ValueError("Unexpected Lodestone response")
        payload = bytearray()
        async for chunk in response.content.iter_chunked(32768):
            payload.extend(chunk)
            if len(payload) > MAX_HTML:
                raise ValueError("Lodestone response exceeds size limit")
    return payload.decode("utf-8", errors="replace")


async def iter_maintenance_embeds(session):
    now = int(time.time())
    index = _NoticeHTML(await _fetch(session, INDEX))
    notices = []
    for path in list(dict.fromkeys(index.links))[:16]:
        try:
            notice = _parse_notice(path, await _fetch(session, ORIGIN + path))
        except (aiohttp.ClientError, TimeoutError, ValueError):
            continue
        if notice:
            notices.append(notice)

    originals = [notice for notice in notices if notice[1] == "[Maintenance]"]
    for original in originals:
        matching = [other for other in notices if _notice_key(other) == _notice_key(original)]
        revisions = [other for other in matching if other[1] == "[Follow-up]"]
        unique_original = sum(other[1] == "[Maintenance]" for other in matching) == 1
        revision = revisions[0] if revisions and unique_original else original
        if max(window[2] for window in revision[-1]) >= now - 172800:
            yield _embed(original, revision, now)
