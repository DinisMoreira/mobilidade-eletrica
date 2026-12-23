#!/usr/bin/env python3
"""Testes offline do tracker de transições. Correr: python3 test_tracker.py"""
import copy
import unittest

from tracker import build_output, flatten_status_json, update_state

T0 = 1797260000  # epoch arbitrário


def snap(**statuses):
    return {pid: {"s": s, "f": [0.3, None, None]} for pid, s in statuses.items()}


class TestTransitions(unittest.TestCase):
    def run_seq(self, seq):
        """seq: [(offset_s, snapshot)] -> (estado final, outputs)"""
        state = {"last_poll": None, "points": {}}
        outputs = []
        for offset, points in seq:
            state, _ = update_state(state, points, T0 + offset)
            outputs.append(build_output(state, points, T0 + offset, None))
        return state, outputs

    def test_first_seen_has_no_since(self):
        state, _ = self.run_seq([(0, snap(A="available", B="charging"))])
        self.assertIsNone(state["points"]["A"]["since"])
        self.assertIsNone(state["points"]["B"]["since"])  # já estava a carregar
        self.assertIsNone(state["points"]["B"]["last"])

    def test_session_start_and_end(self):
        state, _ = self.run_seq([
            (0, snap(A="available")),
            (300, snap(A="charging")),     # início observado em T0+300
            (900, snap(A="charging")),     # continua: since não muda
            (1500, snap(A="available")),   # fim observado em T0+1500
        ])
        rec = state["points"]["A"]
        self.assertEqual(rec["since"], T0 + 1500)   # available desde
        self.assertEqual(rec["last"], T0 + 1500)    # última utilização
        self.assertNotIn("u", rec)

    def test_charging_since_kept_while_charging(self):
        state, _ = self.run_seq([
            (0, snap(A="available")),
            (300, snap(A="charging")),
            (3600, snap(A="charging")),
        ])
        self.assertEqual(state["points"]["A"]["since"], T0 + 300)

    def test_end_to_unknown_is_uncertain(self):
        state, _ = self.run_seq([
            (0, snap(A="charging")),
            (300, snap(A="unknown")),
        ])
        rec = state["points"]["A"]
        self.assertEqual(rec["last"], T0 + 300)
        self.assertEqual(rec["u"], 1)

    def test_outage_gap_fabricates_nothing(self):
        # 1 hora sem sondar: transição nesse intervalo = instante desconhecido
        state, _ = self.run_seq([
            (0, snap(A="charging", B="available")),
            (3600, snap(A="available", B="charging")),
        ])
        a, b = state["points"]["A"], state["points"]["B"]
        self.assertIsNone(a["since"])
        self.assertIsNone(a["last"])       # não inventa fim de sessão
        self.assertEqual(a["u"], 1)
        self.assertIsNone(b["since"])      # início desconhecido

    def test_gap_while_charging_flags_possible_new_session(self):
        state, _ = self.run_seq([
            (0, snap(A="available")),
            (300, snap(A="charging")),
            (3900, snap(A="charging")),    # gap de 1h a carregar
        ])
        rec = state["points"]["A"]
        self.assertEqual(rec["since"], T0 + 300)
        self.assertEqual(rec["g"], 1)

    def test_disappearing_point_leaves_output_but_stays_in_state(self):
        state, outputs = self.run_seq([
            (0, snap(A="available", B="available")),
            (300, snap(A="available")),
        ])
        self.assertNotIn("B", outputs[-1]["points"])
        self.assertIn("B", state["points"])

    def test_reappearing_point_keeps_history(self):
        state, _ = self.run_seq([
            (0, snap(A="charging")),
            (300, snap(A="available")),    # last = T0+300
            (600, snap()),                 # desaparece
            (900, snap(A="available")),    # volta, mesmo estado
        ])
        self.assertEqual(state["points"]["A"]["last"], T0 + 300)

    def test_output_schema(self):
        _, outputs = self.run_seq([
            (0, snap(A="available")),
            (300, snap(A="charging")),
        ])
        out = outputs[-1]
        self.assertEqual(out["meta"]["points"], 1)
        entry = out["points"]["A"]
        self.assertEqual(entry["s"], "charging")
        self.assertEqual(entry["since"], T0 + 300)
        self.assertIsNone(entry["last"])

    def test_flatten_status_json(self):
        data = {"EZC-AMD-00051": {"points": {
            "AMD-00051-1": {"s": "available", "f": [0.1, None, 0.26]}}}}
        points = flatten_status_json(data)
        self.assertEqual(points["AMD-00051-1"]["s"], "available")
        self.assertEqual(points["AMD-00051-1"]["site"], "EZC-AMD-00051")

    def test_update_state_does_not_mutate_input(self):
        state = {"last_poll": T0, "points": {
            "A": {"s": "available", "since": None, "last": None, "seen": T0}}}
        before = copy.deepcopy(state)
        update_state(state, snap(A="charging"), T0 + 300)
        self.assertEqual(state, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
