import json
import os
import secrets
import sys
import unittest
from unittest.mock import patch

from app.bench.http_service import serve_desk
from tests.fixtures import DISCONNECTED, DeskTestCase
from tests.http_client import Request, finish_request, mark_request, receipt_request


class PhaseScenario(DeskTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PHASE_SHARED_KEY": secrets.token_hex(32)}))
        super().setUp()
        self.back = self.start_desk("back")
        holes = [[0, 0], [0, 1], [0, 2]]
        pattern = dict(course_id="phase-lesson", width=3, height=1, required=holes, suggested=holes)
        self.front_release = self.publish(**pattern)["release_id"]
        self.back_release = self.publish(desk=self.back, **pattern)["release_id"]

    def pair(self, pair_id):
        front = self.claim(self.front_release, pair_id)["frame_id"]
        back = self.claim(self.back_release, pair_id, "back", desk=self.back)["frame_id"]
        return dict(pair_id=pair_id, course_id="phase-lesson", front_frame_id=front, back_frame_id=back)

    def register(self, pair):
        request = Request("POST", "/phase-pairs", pair)
        self.expect(request, 200)
        return self.expect(request, 200, desk=self.back)["confirmation"]

    def evidence(self, frame, request_id, *, desk=None):
        request = Request("GET", f"/frames/{frame}/phase-evidence/{request_id}")
        return self.expect(request, 200, desk=desk)["evidence"]

    def back_mark(self, frame, request_id, cell, proof=None):
        request = mark_request(frame, request_id, "back", cell)
        if proof is None:
            return request
        return Request(request.method, request.path, dict(request.body, model_evidence=proof))

    def apply(self, pair, sample_id, confirmation, cut, papers, status):
        return self.expect(Request("POST", "/phase-samples", {
            "pair_id": pair["pair_id"], "sample_id": sample_id, "requested_cut": cut,
            "back_confirmation": confirmation, "back_evidence": papers,
        }), status)

    def test_baseline(self):
        pair = self.pair("ordinary")
        front, back = pair["front_frame_id"], pair["back_frame_id"]
        a = [self.mark(front, f"A{i}", [0, c]) for i, c in enumerate([1, 0, 2], 1)]
        b = [self.expect(self.back_mark(back, f"B{i}", [0, c]), 200, desk=self.back)
             for i, c in enumerate([1, 2, 0], 1)]
        for desk, frame, receipts in [(self.desk, front, a), (self.back, back, b)]:
            piece = self.expect(finish_request(frame, "finish"), 200, desk=desk)
            self.assertEqual([row["receipt"] for row in piece["sources"]], receipts)
            self.assertEqual([row["canonical_cell"] for row in piece["sources"]], [[0, 1], [0, 0], [0, 2]])
        print(json.dumps({"front": a, "back": b}, ensure_ascii=False))

    def test_feature(self):
        pair, other = self.pair("paired"), self.pair("neighbor")
        confirmation = self.register(pair)
        other_confirmation = self.register(other)
        front, back = pair["front_frame_id"], pair["back_frame_id"]
        other_front, other_back = other["front_frame_id"], other["back_frame_id"]
        a1 = self.mark(front, "A1", [0, 1])
        self.mark(other_front, "A1", [0, 1])
        self.mark(other_front, "A2", [0, 0])
        wrong_frame = self.evidence(other_front, "A2")
        wrong_hole = self.evidence(front, "A1")
        self.desk.drop_reply(front, "A2")
        with self.assertRaises(DISCONNECTED):
            self.desk.deliver(mark_request(front, "A2", "front", [0, 0]))
        a2 = self.expect(receipt_request(front, "A2"), 200)
        proof_a2 = self.evidence(front, "A2")
        self.desk.stop()

        b1 = self.expect(self.back_mark(back, "B1", [0, 1]), 200, desk=self.back)
        for invalid in [wrong_frame, wrong_hole]:
            self.expect(self.back_mark(back, "B2", [0, 2], invalid), 409, desk=self.back)
        self.expect(receipt_request(back, "B2"), 404, desk=self.back)
        b2_request = self.back_mark(back, "B2", [0, 2], proof_a2)
        b2 = self.expect(b2_request, 200, desk=self.back)
        self.assertEqual((b2["actual_sequence"], b2["canonical_cell"]), (2, [0, 0]))
        self.assertEqual(b2["model"]["frame_id"], front)
        self.assertEqual(b2["model"]["request_id"], "A2")
        self.back.restart()
        self.assertEqual(self.expect(b2_request, 200, desk=self.back), b2)
        self.assertEqual(self.expect(receipt_request(back, "B2"), 200, desk=self.back), b2)
        self.expect(self.back_mark(back, "B2", [0, 2]), 409, desk=self.back)
        b1_proof, b2_proof = (self.evidence(back, key, desk=self.back) for key in ["B1", "B2"])
        other_b1 = self.expect(self.back_mark(other_back, "B1", [0, 1]), 200, desk=self.back)
        other_proof = self.evidence(other_back, "B1", desk=self.back)
        other_b2 = self.expect(self.back_mark(other_back, "B2", [0, 2], wrong_frame), 200, desk=self.back)
        other_b2_proof = self.evidence(other_back, "B2", desk=self.back)

        self.desk.start()
        lookup = Request("GET", "/phase-samples/example")
        self.expect(lookup, 404)
        self.apply(pair, "example", confirmation, [1, 2], [other_proof], 409)
        pending = self.apply(pair, "example", confirmation, [1, 2], [b2_proof, b2_proof], 202)
        self.assertEqual(pending["missing"], [{"side": "back", "sequence": 1}])
        a3 = self.mark(front, "A3", [0, 2])
        self.desk.restart()
        self.assertEqual(self.expect(lookup, 202), pending)
        signed = self.apply(pair, "example", confirmation, [1, 2], [b1_proof], 200)
        self.assertEqual(signed["requested_cut"], [1, 2])
        examples = {
            "extend_front": ([2, 2], [a1, a2], [b1, b2]),
            "trim_back": ([1, 1], [a1], [b1]),
        }
        self.assertIn(signed["policy"], examples)
        self.assertEqual((signed["actual_cut"], signed["front_receipts"], signed["back_receipts"]),
                         examples[signed["policy"]])

        b3 = self.expect(self.back_mark(back, "B3", [0, 0]), 200, desk=self.back)
        self.apply(pair, "example", confirmation, [2, 2], [], 409)
        self.apply(pair, "another", confirmation, [1, 2], [b1_proof, b2_proof], 409)
        self.desk.restart()
        self.assertEqual(self.expect(lookup, 200), signed)
        self.assertEqual(self.apply(pair, "example", confirmation, [1, 2], [b2_proof], 200), signed)
        for desk, frame, receipts in [(self.desk, front, [a1, a2, a3]), (self.back, back, [b1, b2, b3])]:
            piece = self.expect(finish_request(frame, "finish"), 200, desk=desk)
            self.assertEqual([r["request_id"] for r in receipts],
                             [r["receipt"]["request_id"] for r in piece["sources"]])
        intact = self.apply(other, "intact", other_confirmation, [2, 2], [other_b2_proof, other_proof], 200)
        self.assertEqual(intact["policy"], signed["policy"])
        self.assertEqual(intact["actual_cut"], [2, 2])
        self.assertEqual(intact["back_receipts"], [other_b1, other_b2])
        print(json.dumps({"pending": pending, "signed": signed, "intact": intact}, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "serve":
        if sys.argv[2] != "127.0.0.1":
            raise SystemExit("The desk binds only to 127.0.0.1")
        serve_desk(os.environ.get("POINTWISE_PHASE_DB", "phase-front.sqlite3"), "front", int(sys.argv[3]))
    elif len(sys.argv) == 2 and sys.argv[1] in {"baseline", "feature"}:
        suite = unittest.TestSuite([PhaseScenario("test_" + sys.argv[1])])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(0 if result.wasSuccessful() else 1)
    else:
        raise SystemExit("Usage: phase_scenario.py baseline | feature | serve HOST PORT")
