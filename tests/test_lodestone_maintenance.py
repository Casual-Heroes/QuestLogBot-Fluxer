import unittest

from utils.lodestone_maintenance import _NoticeHTML, _embed, _notice_key, _parse_notice

PATH = "/lodestone/news/detail/" + "a" * 40


def _article(title, service, dates):
    return f"""<article class="news__detail"><header><h1>{title}</h1></header>
    <div class="news__detail__wrapper">{dates}<br>[Affected Service]<br>- {service}</div></article>"""


class MaintenanceTests(unittest.TestCase):
    def test_index_rejects_non_lodestone_paths_and_unclassified_links(self):
        parser = _NoticeHTML(f'''
            <a class="ic__maintenance--list" href="{PATH}">good</a>
            <a class="ic__maintenance--list" href="//elsewhere.test{PATH}">external</a>
            <a class="ic__maintenance--list" href="{PATH}?redirect=true">query</a>
            <a href="{PATH}">unclassified</a>
        ''')
        self.assertEqual(parser.links, [PATH])

    def test_game_and_lodestone_only(self):
        dates = "[Date &amp; Time]<br>Dec. 7, 2026 3:00 a.m. to 8:00 p.m. (PST)"
        for service in ("FINAL FANTASY XIV", "The Lodestone"):
            self.assertIsNotNone(_parse_notice(PATH, _article("[Maintenance]Maintenance", service, dates)))
            self.assertIsNone(_parse_notice(PATH, _article("[Notice]News", service, dates)))
        self.assertIsNone(_parse_notice(PATH, _article("[Maintenance]Maintenance", "COMPANION App", dates)))

    def test_separate_windows_and_stable_follow_up(self):
        dates = ("■Oceania<br>[Date &amp; Time]<br>Dec. 7, 2026 2:00 a.m. to Dec. 8, 2026 2:00 a.m. (PST)<br>"
                 "■Other Data Centers<br>[Date &amp; Time]<br>Dec. 7, 2026 8:00 p.m. to Dec. 8, 2026 2:00 a.m. (PST)")
        primary = _parse_notice(PATH, _article("[Maintenance]All Worlds Maintenance (Dec. 7-8)", "FINAL FANTASY XIV", dates))
        revised_path = PATH[:-40] + "b" * 40
        revision = _parse_notice(revised_path, _article("[Follow-up]All Worlds Maintenance (Dec. 7-8): Follow-up", "FINAL FANTASY XIV", dates))
        self.assertEqual(len(primary[-1]), 2)
        self.assertEqual(_notice_key(primary), _notice_key(revision))
        initial = _embed(primary, primary, 1796637599)
        changed = _embed(primary, revision, 1796637600)
        self.assertEqual(initial["message_key"], changed["message_key"])
        self.assertTrue(changed["url"].endswith(revised_path))
        self.assertEqual(changed["fields"][0]["value"], "In progress")
        self.assertEqual(changed["fields"][1]["value"], "Starts <t:1796637600:F>\nEnds <t:1796724000:F>")
        self.assertTrue(_embed(primary, revision, 1796724000)["maintenance_ended"])

    def test_daylight_time(self):
        dates = "[Date &amp; Time]<br>Jul. 4, 2026 1:00 a.m. to 2:00 a.m. (PDT)"
        parsed = _parse_notice(PATH, _article("[Maintenance]Game", "FINAL FANTASY XIV", dates))
        self.assertEqual(parsed[-1], [("", 1783152000, 1783155600)])
