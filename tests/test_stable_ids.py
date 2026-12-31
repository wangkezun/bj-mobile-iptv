"""Regression tests for the 2026-12-31 satellite channel reorder."""

import gzip
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from update_epg import build_epg, channel_identity  # noqa: E402
from update_playlist import attributes, display_name, update_playlist  # noqa: E402


# Actual 19-channel order from the two published M3Us. Numeric IDs 054–072
# correspond to the 30th; on the 31st five streams also switched HD to HDR.
OLD_NAMES = "浙江 江苏 深圳 广东 山东 四川 安徽 天津 重庆 黑龙江 河北 河南 陕西 辽宁 湖北 吉林 贵州 东南 江西".split()
NEW_NAMES = "江苏 浙江 山东 深圳 四川 广东 天津 辽宁 江西 重庆 贵州 安徽 黑龙江 河北 河南 陕西 湖北 吉林 东南".split()
UPGRADED = {"天津", "重庆", "辽宁", "贵州", "江西"}


def entry(name, title):
    return f'#EXTINF:-1 tvg-name="{name}",{title}\nrtp://228.1.1.28:8008\n'


def make_guide(channels):
    """Build a guide with one distinguishing programme per provider channel."""
    root = ET.Element("tv")
    for channel_id, name in channels:
        channel = ET.SubElement(root, "channel", id=channel_id)
        ET.SubElement(channel, "display-name").text = name
        programme = ET.SubElement(root, "programme", channel=channel_id)
        ET.SubElement(programme, "title").text = name
    return ET.tostring(root, encoding="unicode")


class StableIdTest(unittest.TestCase):
    def build(self, entries, guides):
        playlist = "#EXTM3U\n" + "".join(entries)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = []
            for index, contents in enumerate(guides):
                path = root / f"guide-{index}.xml"
                path.write_text(contents, encoding="utf-8")
                sources.append(path)
            output = root / "output.xml.gz"
            mapping = root / "mapping.json"
            counts = build_epg(playlist, sources, output, mapping)
            with gzip.open(output, "rb") as stream:
                xml = ET.parse(stream).getroot()
            result, *_ = update_playlist(
                playlist, "", json.loads(mapping.read_text(encoding="utf-8")),
                "https://example.com/epg.xml.gz",
            )
        ids = {
            display_name(line): attributes(line)["tvg-id"]
            for line in result.splitlines()
            if line.startswith("#EXTINF:") and "tvg-id=" in line
        }
        xml_ids = [ch.get("id") for ch in xml.findall("channel")]
        self.assertEqual(len(xml_ids), len(set(xml_ids)))
        self.assertEqual(set(ids.values()), set(xml_ids))
        self.assertEqual(
            set(p.get("channel") for p in xml.findall("programme")), set(xml_ids)
        )
        self.assertEqual(counts[0], len(ids))
        return ids, xml

    def test_actual_reorder_and_hdr_upgrade(self):
        guide = make_guide([(name, name + "卫视") for name in OLD_NAMES])
        def entries(names, upgraded):
            return [
                entry(name + "卫视", name + "卫视" + (
                    "[超清HDR]" if name in upgraded else "[高清]"
                ))
                for name in names
            ]
        before, _ = self.build(entries(OLD_NAMES, set()), [guide])
        after, tree = self.build(entries(NEW_NAMES, UPGRADED), [guide])
        expected = {
            name + "卫视": f"bj-mobile-{position:03d}"
            for position, name in enumerate(OLD_NAMES, 54)
        }
        self.assertEqual({channel_identity(k): v for k, v in before.items()}, expected)
        self.assertEqual({channel_identity(k): v for k, v in after.items()}, expected)
        for programme in tree.findall("programme"):
            self.assertEqual(programme.get("channel"), expected[programme.findtext("title")])

    def test_insert_remove_and_reintroduce(self):
        guide = make_guide([("a", "浙江卫视"), ("b", "测试频道"), ("c", "新频道")])
        z = entry("浙江卫视", "浙江卫视[高清]")
        b = entry("测试频道", "测试频道[高清]")
        c = entry("新频道", "新频道[高清]")
        before, _ = self.build([z, b], [guide])
        after, _ = self.build([c, b], [guide])
        restored, _ = self.build([b, z, c], [guide])
        self.assertEqual(restored["浙江卫视[高清]"], "bj-mobile-054")
        self.assertEqual(before["测试频道[高清]"], after["测试频道[高清]"])
        self.assertEqual(after["测试频道[高清]"], restored["测试频道[高清]"])
        self.assertEqual(after["新频道[高清]"], restored["新频道[高清]"])
        self.assertNotEqual(after["测试频道[高清]"], after["新频道[高清]"])
        self.assertTrue(after["新频道[高清]"].startswith("bj-mobile-name-"))

    def test_quality_variants_and_provider_switch(self):
        hd = entry("浙江卫视", "浙江卫视[高清]")
        hdr = entry("浙江卫视", "浙江卫视[超清HDR]")
        primary = make_guide([("primary-1", "浙江卫视")])
        fallback = make_guide([("different-id", "浙江卫视")])
        before, _ = self.build([hd, hdr], [primary, fallback])
        after, tree = self.build([hdr, hd], ["<tv/>", fallback])
        self.assertEqual(before, after)
        self.assertEqual(set(after.values()), {"bj-mobile-054"})
        self.assertEqual(len(tree.findall("channel")), 1)
        self.assertEqual(len(tree.findall("programme")), 1)

    def test_distinct_titles_do_not_inherit_shared_provider_id(self):
        guide = make_guide([("shared-id", "CCTV4")])
        entries = [
            entry("CCTV4", "CCTV-4 中文国际[高清]"),
            entry("CCTV4", "CCTV-4 中文国际 欧洲[高清]"),
            entry("CCTV4", "CCTV-4 中文国际 美洲[高清]"),
        ]
        result, tree = self.build(entries, [guide])
        self.assertEqual(set(result.values()), {
            "bj-mobile-014", "bj-mobile-015", "bj-mobile-016",
        })
        self.assertEqual(len(tree.findall("programme")), 3)
        self.assertNotEqual(channel_identity("频道[欧洲]"), channel_identity("频道[美洲]"))


if __name__ == "__main__":
    unittest.main()
