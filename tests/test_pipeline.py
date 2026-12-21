import csv
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from apps.collector_wegame.source import normalize_match
from apps.leaderboard.database import connect, counts
from apps.leaderboard.importer import import_batches
from apps.leaderboard.ranking import rebuild_ratings
from apps.leaderboard.report import generate_report
from contracts.areas import AREAS, parse_area_selection
from contracts.batch import read_batch, write_batch
from tools.mock_collector.generator import generate_matches

try:
    from apps.collector_wegame.wegame import WegameApiClient
except ModuleNotFoundError:
    WegameApiClient = None


class AreaTests(unittest.TestCase):
    def test_area_list_and_multi_selection(self):
        self.assertEqual(len(AREAS), 29)
        self.assertEqual(parse_area_selection("艾欧尼亚,黑色玫瑰,30"), [1, 14, 30])
        self.assertEqual(len(parse_area_selection("all")), 29)
        with self.assertRaises(ValueError):
            parse_area_selection("不存在的大区")


class ContractTests(unittest.TestCase):
    def test_batch_round_trip_checksum_and_no_overwrite(self):
        matches = generate_matches([1], matches_per_area=2)
        with tempfile.TemporaryDirectory() as tmp:
            ready, manifest_path, manifest = write_batch(
                matches, tmp, source="test", batch_id="round-trip"
            )
            loaded_manifest, loaded = read_batch(manifest_path)
            self.assertEqual(loaded_manifest.batch_id, manifest.batch_id)
            self.assertEqual(
                [match.to_dict() for match in loaded],
                [match.to_dict() for match in matches],
            )
            with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
                write_batch(matches, tmp, source="test", batch_id="round-trip")
            with self.assertRaises(ValueError):
                write_batch(matches, tmp, source="test", batch_id="../escape")
            ready.write_text(ready.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                read_batch(manifest_path)


class AdapterTests(unittest.TestCase):
    @unittest.skipIf(WegameApiClient is None, "collector 可选依赖 requests 未安装")
    def test_discovered_player_uses_openid(self):
        client = WegameApiClient({"puin": "seed"})
        captured = {}

        def fake_post(path, body, extra_headers=None):
            captured.update(body)
            return {"battles": []}

        client._post = fake_post
        try:
            client.get_battle_list(area=14, player_id="player-openid", account_type=2)
        finally:
            client.close()
        self.assertEqual(captured["account_type"], 2)
        self.assertEqual(captured["id"], "player-openid")
        self.assertEqual(captured["area"], 14)

    def test_wegame_payload_normalization(self):
        players = []
        for index, team_id in enumerate((100, 200), 1):
            players.append({
                "openid": f"p-{index}",
                "name": "%E6%B5%8B%E8%AF%95%E7%8E%A9%E5%AE%B6" + str(index),
                "teamId": team_id,
                "championId": index,
                "position": "MIDDLE",
                "win": "Win" if team_id == 100 else "Fail",
                "championsKilled": 8,
                "numDeaths": 2,
                "assists": 9,
                "totalDamageDealtToChampions": 22000,
            })
        match = normalize_match(1, {"battle_detail": {
            "game_id": "g-1", "game_queue_id": 9999, "game_mode": "UNKNOWN",
            "game_type": "MATCHED_GAME", "map_id": 11,
            "game_server_version": "26.23", "game_start_time": "1700000000000",
            "game_time_played": 1200, "player_details": players,
        }})
        self.assertEqual(match.match_id, "g-1")
        self.assertEqual(match.started_at, 1700000000)
        self.assertEqual(match.participants[0].display_name, "测试玩家1")
        self.assertTrue(match.participants[0].win)
        self.assertEqual(match.participants[0].damage_to_champions, 22000)


class PipelineTests(unittest.TestCase):
    def _build_database(self, root: Path) -> Path:
        inbox = root / "inbox"
        matches = generate_matches([1, 14], matches_per_area=18)
        write_batch(matches, inbox, source="mock", batch_id="pipeline")
        db_path = root / "leaderboard.db"
        db = connect(db_path)
        try:
            first = import_batches(db, inbox)
            self.assertEqual(first.batches, 1)
            self.assertEqual(first.new_matches, 36)
            second = import_batches(db, inbox)
            self.assertEqual(second.skipped_batches, 1)
            self.assertEqual(second.new_matches, 0)
            self.assertEqual(rebuild_ratings(db), 24)
            self.assertEqual(counts(db), {
                "import_batches": 1, "players": 24, "matches": 36,
                "participants": 360, "ratings": 24,
            })
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM rating_history").fetchone()[0], 360
            )
        finally:
            db.close()
        return db_path

    def test_mock_import_and_trueskill_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._build_database(Path(tmp))
            db = connect(db_path)
            try:
                ranks = db.execute(
                    """
                    SELECT rank_no, skill_score, damage_gold_efficiency,
                           gold_share, cs_share, damage_taken_share, vision_share,
                           kda_cv, dpm_cv, mvp_rate, svp_rate, top_damage_games
                    FROM ratings WHERE area_id=1 ORDER BY rank_no
                    """
                ).fetchall()
                self.assertEqual([row["rank_no"] for row in ranks], list(range(1, 13)))
                self.assertGreaterEqual(ranks[0]["skill_score"], ranks[-1]["skill_score"])
                self.assertGreater(ranks[0]["damage_gold_efficiency"], 0)
                for key in ("gold_share", "cs_share", "damage_taken_share", "vision_share"):
                    self.assertGreaterEqual(ranks[0][key], 0)
                    self.assertLessEqual(ranks[0][key], 1)
                for key in ("kda_cv", "dpm_cv", "mvp_rate", "svp_rate"):
                    self.assertGreaterEqual(ranks[0][key], 0)
                self.assertGreaterEqual(ranks[0]["top_damage_games"], 0)
            finally:
                db.close()

    def test_offline_report_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = self._build_database(root)
            db = connect(db_path)
            try:
                bundle = generate_report(
                    db, root / "reports", 1, min_games=10, top_n=10,
                    generated_at=datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc),
                )
            finally:
                db.close()

            self.assertTrue(bundle.html.is_file())
            self.assertTrue(bundle.leaderboard_csv.is_file())
            self.assertTrue(bundle.matches_csv.is_file())
            self.assertTrue(bundle.manifest.is_file())
            page = bundle.html.read_text(encoding="utf-8")
            self.assertIn("艾欧尼亚", page)
            self.assertIn("综合排行", page)
            self.assertIn("专项榜单", page)
            self.assertIn("战斗表现", page)
            self.assertIn("输出能力", page)
            self.assertIn("发育能力", page)
            self.assertIn("团队贡献", page)
            self.assertIn("状态与稳定性", page)
            self.assertIn("伤害经济转化", page)
            self.assertIn("队内输出第一率", page)
            self.assertIn("五维能力热力图", page)
            self.assertEqual(page.count('data-chart="specialty-ranking"'), 5)
            self.assertEqual(page.count('data-chart="specialty-heatmap"'), 1)
            self.assertGreaterEqual(page.count('class="cat-fill"'), 250)
            self.assertIn("数据质量", page)
            self.assertNotIn("fetch(", page)
            self.assertNotIn("/api/", page)

            with bundle.leaderboard_csv.open(encoding="utf-8-sig", newline="") as stream:
                leaderboard = list(csv.reader(stream))
            self.assertEqual(leaderboard[0][0], "报告名次")
            self.assertIn("DPM变异系数", leaderboard[0])
            self.assertIn("稳定输出指数", leaderboard[0])
            self.assertIn("当前连胜负", leaderboard[0])
            self.assertEqual(len(leaderboard), 13)
            with bundle.matches_csv.open(encoding="utf-8-sig", newline="") as stream:
                match_rows = list(csv.reader(stream))
            self.assertEqual(len(match_rows), 181)

            manifest = json.loads(bundle.manifest.read_text(encoding="utf-8"))
            self.assertEqual(manifest["report_version"], "1.2")
            self.assertEqual(manifest["area"]["id"], 1)
            self.assertEqual(manifest["players"]["qualified"], 12)
            self.assertEqual(len(manifest["files"]), 3)


if __name__ == "__main__":
    unittest.main()
