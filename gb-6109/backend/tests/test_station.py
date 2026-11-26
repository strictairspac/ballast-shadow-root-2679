import unittest

from src.domain.station import RecipeStation
from src.domain.sync_scenario import run_station


BASE = [
    {"recipe": "BR-051", "fine_bp": 2500, "coarse_bp": 7500},
    {"recipe": "BR-052", "fine_bp": 3000, "coarse_bp": 7000},
]


def station():
    return RecipeStation.from_rows(BASE, version=1, work_section="K7", station_code="B1")


class RecipeStationTests(unittest.TestCase):
    def test_offline_delivery_keeps_local_full_version(self):
        s = station()
        s.online = False
        outcome = s.receive({
            "op": "delta", "delivery_id": "d2-offline", "version": 2, "base_version": 1,
            "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}],
        })
        self.assertEqual("not_delivered", outcome["disposition"])
        self.assertEqual(1, s.active_version)
        self.assertEqual(2500, s.recipes["BR-051"].fine)
        self.assertNotIn("d2-offline", s.receipts)

    def test_out_of_order_delta_waits_then_enables_complete_chain(self):
        s = station()
        v3 = {
            "op": "delta", "delivery_id": "d3", "version": 3, "base_version": 2,
            "changes": [{"recipe": "BR-052", "fine_bp": 3200, "coarse_bp": 6800}],
        }
        first = s.receive(v3)
        self.assertEqual("buffered_wait_gap", first["disposition"])
        self.assertEqual(1, s.active_version)
        self.assertEqual(2, s.waiting_for)
        self.assertEqual([3], s.buffered_versions)
        # Missing V2 means V3 must not be half-applied to V1.
        self.assertEqual(3000, s.recipes["BR-052"].fine)

        second = s.receive({
            "op": "delta", "delivery_id": "d2", "version": 2, "base_version": 1,
            "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}],
        })
        self.assertEqual("applied_full_version", second["disposition"])
        self.assertEqual(3, s.active_version)
        self.assertIsNone(s.waiting_for)
        self.assertEqual(2700, s.recipes["BR-051"].fine)
        self.assertEqual(3200, s.recipes["BR-052"].fine)
        self.assertEqual(2, s.switch_count)

    def test_lost_ack_retry_uses_receipt_without_second_switch(self):
        s = station()
        event = {
            "op": "delta", "delivery_id": "d2", "version": 2, "base_version": 1,
            "ack_lost": True,
            "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}],
        }
        s.receive(event)
        self.assertEqual(1, s.switch_count)
        retry = s.receive({"op": "retry", "delivery_id": "d2"})
        self.assertEqual("idempotent_replay", retry["disposition"])
        self.assertEqual(1, s.switch_count)
        self.assertEqual(1, s.duplicate_count)

        # Same version with a new delivery id is also fenced.
        again = s.receive({
            "op": "delta", "delivery_id": "d2-other-attempt", "version": 2,
            "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}],
        })
        self.assertEqual("duplicate_version", again["disposition"])
        self.assertEqual(1, s.switch_count)

    def test_snapshot_catches_cleaned_gap_and_stale_delta_cannot_roll_back(self):
        s = station()
        s.active_version = 4
        s.switch_count = 3
        s.receive({
            "op": "delta", "delivery_id": "d6-early", "version": 6, "base_version": 5,
            "changes": [{"recipe": "BR-052", "fine_bp": 3300, "coarse_bp": 6700}],
        })
        self.assertEqual(5, s.waiting_for)
        s.receive({"op": "purge", "version": 5})

        snapshot = s.receive({
            "op": "snapshot", "delivery_id": "s6", "version": 6,
            "recipes": [
                {"recipe": "BR-051", "fine_bp": 2800, "coarse_bp": 7200},
                {"recipe": "BR-052", "fine_bp": 3300, "coarse_bp": 6700},
            ],
        })
        self.assertEqual("snapshot_catchup", snapshot["disposition"])
        self.assertEqual(6, s.active_version)
        self.assertIsNone(s.waiting_for)
        self.assertEqual(2800, s.recipes["BR-051"].fine)

        stale = s.receive({
            "op": "delta", "delivery_id": "d5-late", "version": 5, "base_version": 4,
            "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}],
        })
        self.assertEqual("stale_rejected", stale["disposition"])
        self.assertEqual(6, s.active_version)
        self.assertEqual(2800, s.recipes["BR-051"].fine)

    def test_handover_reports_active_and_waiting_versions(self):
        s = station()
        s.receive({
            "op": "delta", "version": 3, "base_version": 2,
            "changes": [{"recipe": "BR-052", "fine_bp": 3200, "coarse_bp": 6800}],
        })
        handover = s.handover()
        self.assertEqual(1, handover["active_version"])
        self.assertEqual("V1", handover["active_version_label"])
        self.assertEqual(2, handover["waiting_for"])
        self.assertEqual("V2", handover["waiting_version_label"])


class ScenarioTests(unittest.TestCase):
    def test_seed_style_payload_produces_all_evidence_and_handover(self):
        result = run_station({
            "work_section": "K7",
            "station_code": "B1",
            "initial_version": 1,
            "recipes": BASE,
            "messages": [
                {"op": "network", "online": False},
                {"op": "network", "online": True},
                {"op": "delta", "delivery_id": "d3", "version": 3, "base_version": 2,
                 "changes": [{"recipe": "BR-052", "fine_bp": 3200, "coarse_bp": 6800}]},
                {"op": "delta", "delivery_id": "d2", "version": 2, "base_version": 1,
                 "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}]},
            ],
        })
        self.assertEqual(3, result["handover"]["active_version"])
        self.assertIsNone(result["handover"]["waiting_for"])
        self.assertIn("交接", result["summary"])
        self.assertTrue(result["rows"])
        self.assertIn("handover", result)


if __name__ == "__main__":
    unittest.main()
