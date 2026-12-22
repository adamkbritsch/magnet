"""W1 Task 18: the evidence helpers W4 passes to match_detail and rank (made-up names only)."""
import os
import shutil
import tempfile
import unittest

from automatic.nfo.doc import Link, Quality
from automatic.nfo.evidence import (LEARNED_KEY, add_finding, format_states, learned_rules, link_evidence,
                                    parse_states)
from automatic.nfo.match import learned_key
from automatic.store import Store


class Evidence(unittest.TestCase):
    def test_states_format_in_floor_order_and_parse_back(self):
        text = format_states({"atmos": "evidenced", "resolution": "stated", "hdr": "inferred"})
        self.assertEqual(text, "resolution:stated, hdr:inferred, atmos:evidenced")
        self.assertEqual(parse_states(text), {"resolution": "stated", "hdr": "inferred", "atmos": "evidenced"})
        self.assertEqual(parse_states(""), {})
        self.assertEqual(parse_states("atmos:evidenced, junk, codec:stated, hdr:maybe"), {"atmos": "evidenced"},
                         "only floor attributes and known states")

    def test_link_evidence_is_the_evidenced_values(self):
        ln = Link(quality=Quality(resolution="1080p", atmos="true", channels=""),
                  states="resolution:stated, channels:evidenced, atmos:evidenced")
        self.assertEqual(link_evidence(ln), {"atmos": "true"}, "an evidenced attribute with no value gives nothing")

    def test_link_evidence_carries_frame_rate_scan_and_language(self):
        ln = Link(quality=Quality(fps="50.000", scan="interlaced", language="fr,en"),
                  states="fps:evidenced, language:evidenced, edition:unknown")
        self.assertEqual(link_evidence(ln), {"fps": "50.000", "language": "fr,en", "scan": "interlaced"})

    def test_link_evidence_carries_the_releases_year_and_ids(self):
        ln = Link(quality=Quality(), ids="year:2016, tvdb:100001")
        self.assertEqual(link_evidence(ln), {"year": "2016", "tvdb": "100001"})

    def test_link_evidence_carries_the_raw_header(self):
        ln = Link(quality=Quality(), header="transfer:smpte2084, dv_profile:5, dv_compat:0")
        self.assertEqual(link_evidence(ln), {"transfer": "smpte2084", "dv_profile": "5", "dv_compat": "0"})

    def test_learned_rules_reads_the_table(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        store = Store(os.path.join(tmp, "t.db"))
        self.assertEqual(learned_rules(store), {})
        store.put(LEARNED_KEY, {"grp|WEB-DL|atmos": {"true": 3}})
        self.assertEqual(learned_rules(store), {"grp|WEB-DL|atmos": {"true": 3}})

    def test_add_finding_counts_each_value(self):
        table = {}
        add_finding(table, "GRP", "WEB-DL", "atmos", "true")
        add_finding(table, "grp", "WEB-DL", "atmos", "true")
        add_finding(table, "GRP", "WEB-DL", "atmos", "false")
        self.assertEqual(table, {learned_key("GRP", "WEB-DL", "atmos"): {"true": 2, "false": 1}})
        add_finding(table, None, "WEB-DL", "atmos", "true")
        self.assertEqual(len(table), 1, "no group: nothing to learn")


if __name__ == "__main__":
    unittest.main()
