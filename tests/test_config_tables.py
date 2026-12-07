import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from config import SHARED0, SHARED3
from i2parse import load_i2_terms
from rawparse import ParseError
from extract_config import _check_end, _num, extract_config_data

GAME_AVAILABLE = SHARED0.exists() and SHARED3.exists()


class TestHelpers(unittest.TestCase):
    def test_num_converts_digit_strings(self):
        self.assertEqual(_num("5"), 5)
        self.assertEqual(_num(""), "")
        self.assertEqual(_num("abc"), "abc")

    def test_check_end_detects_layout_drift(self):
        from rawparse import RawReader
        r = RawReader(b"\x01\x02\x03\x04", 0)
        r.i32()
        _check_end(r, b"\x01\x02\x03\x04", "ok")
        with self.assertRaises(ParseError):
            _check_end(RawReader(b"\x01\x02\x03\x04\x05\x06\x07\x08", 4),
                       b"\x01\x02\x03\x04\x05\x06\x07\x08", "drift")


@unittest.skipUnless(GAME_AVAILABLE, "游戏资源不可用")
class TestConfigTables(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = extract_config_data(
            load_i2_terms(), {"base": SHARED0, "characters": SHARED3})

    def test_sections(self):
        self.assertEqual(
            set(self.result),
            {"talents", "banQuota", "gameConfig", "difficulties", "battleRewards",
             "rarityWeights", "mapPools", "recommendedBans", "itemPools"},
        )

    def test_talents_and_ban_quota(self):
        talents = self.result["talents"]
        self.assertEqual(len(talents), 24)
        self.assertEqual(len({e["id"] for e in talents}), 24)
        bq = self.result["banQuota"]
        self.assertEqual(bq["普通"]["talentId"], 400)
        self.assertEqual(bq["普通"]["quotaByLevel"][1], 5)
        self.assertEqual(bq["普通"]["quotaByLevel"][-1], 30)
        self.assertEqual(bq["传说"]["quotaByLevel"][1], 2)
        self.assertEqual(bq["传说"]["quotaByLevel"][-1], 9)
        self.assertEqual(bq["普通"]["name"], "鬼卒禁咒")

    def test_game_config(self):
        cfg = self.result["gameConfig"]
        self.assertEqual(cfg["hp"], 2)
        self.assertEqual(cfg["hpMax"], 2)
        self.assertEqual(cfg["coin"], 40)
        self.assertEqual(cfg["lingYongUnlockLevelPrice"], [500, 1000, 2000, 3000])

    def test_difficulties_and_rewards(self):
        diffs = self.result["difficulties"]
        self.assertEqual([e["id"] for e in diffs], list(range(10)))
        self.assertAlmostEqual(diffs[0]["rewardParam"], 1.0)
        self.assertAlmostEqual(diffs[-1]["rewardParam"], 2.0)
        rewards = self.result["battleRewards"]
        self.assertEqual([e["levelId"] for e in rewards], list(range(1, 13)))
        self.assertEqual(rewards[0]["coins"], 50)

    def test_rarity_weights(self):
        weights = self.result["rarityWeights"]
        self.assertEqual(set(weights), {"lingYong", "relic", "offering"})
        self.assertEqual(weights["lingYong"]["weights"], [100, 50, 25, 10])
        self.assertEqual(weights["relic"]["weights"], [80, 60, 40, 10])
        self.assertEqual(weights["offering"]["weights"], [100, 50])
        self.assertEqual(weights["offering"]["rarityIds"], [1, 2])

    def test_map_pools_and_recommendations(self):
        pools = self.result["mapPools"]
        self.assertEqual(len(pools), 3)
        self.assertEqual(sum(len(p["items"]) for p in pools), 42)
        self.assertTrue(any(i["name"] == "地府商人" for p in pools for i in p["items"]))
        self.assertEqual(len(self.result["recommendedBans"]), 37)
        self.assertIn("lingyongBlack", self.result["itemPools"])
        self.assertGreater(len(self.result["itemPools"]["lingyongBlack"]), 0)


if __name__ == "__main__":
    unittest.main()
