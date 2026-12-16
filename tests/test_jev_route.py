"""optim-jev router port: Jev may move a Claude dispatch down the ladder, never up, and fails open."""
import unittest
from unittest import mock

from agents_inc import jev_route


def answer(model_probs, effort_probs=None):
    answers = {"model": {"probabilities": model_probs}}
    if effort_probs is not None:
        answers["effort"] = {"probabilities": effort_probs}
    return lambda state, questions: {"answers": answers, "usage": {"input_tokens": 1000, "output_tokens": 0}}


SLOTS = {"TASK": "Rename foo to bar in utils.py", "FILES_IN_SCOPE": "utils.py"}


class Route(unittest.TestCase):
    def test_off_by_default(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(jev_route.mode(), "off")
            pick = jev_route.route("opus", SLOTS, effort_set=False, asker=answer({"haiku": 1}))
        self.assertEqual((pick.model, pick.source), ("opus", "off"))

    def test_unknown_mode_is_off(self):
        with mock.patch.dict("os.environ", {"AGENTS_INC_JEV_ROUTE": "yes"}):
            self.assertEqual(jev_route.mode(), "off")

    def test_apply_moves_down(self):
        pick = jev_route.route("opus", SLOTS, effort_set=False, route_mode="apply",
                               asker=answer({"haiku": .7, "sonnet": .2, "opus": .1}, {"low": .8, "medium": .2}))
        self.assertEqual((pick.model, pick.jev_model, pick.source, pick.effort), ("haiku", "haiku", "jev", "low"))
        self.assertEqual(pick.jev_usage["input_tokens"], 1000)

    def test_advise_records_but_keeps_requested(self):
        pick = jev_route.route("opus", SLOTS, effort_set=False, route_mode="advise", asker=answer({"haiku": 1}))
        self.assertEqual((pick.model, pick.jev_model, pick.effort), ("opus", "haiku", None))

    def test_never_above_requested(self):
        seen = {}

        def asker(state, questions):
            seen["options"] = list(questions["model"]["criteria"])
            return {"answers": {"model": {"probabilities": {"opus": 1.0, "sonnet": 0.0, "haiku": 0.0}}}}
        pick = jev_route.route("sonnet", SLOTS, effort_set=True, route_mode="apply", asker=asker)
        self.assertEqual(seen["options"], ["haiku", "sonnet"])
        self.assertEqual(pick.model, "sonnet")

    def test_haiku_fable_and_codex_are_not_routed(self):
        for model in ("haiku", "fable", "terra"):
            pick = jev_route.route(model, SLOTS, effort_set=True, route_mode="apply", asker=answer({"haiku": 1}))
            self.assertEqual((pick.model, pick.source), (model, "not-routable"), model)

    def test_pinned_slots_are_not_routed(self):
        for key in jev_route.PINNED_SLOTS:
            pick = jev_route.route("opus", {**SLOTS, key: "orchestrator"}, effort_set=True, route_mode="apply",
                                   asker=answer({"haiku": 1}))
            self.assertEqual((pick.model, pick.source), ("opus", "pinned"), key)

    def test_fails_open(self):
        def boom(state, questions):
            raise jev_route.JevError("down")
        for asker in (boom, lambda s, q: {"answers": {}}, lambda s, q: {"answers": {"model": {"probabilities": {"x": 1}}}}):
            pick = jev_route.route("opus", SLOTS, effort_set=True, route_mode="apply", asker=asker)
            self.assertEqual((pick.model, pick.source), ("opus", "fallback"))
            self.assertTrue(pick.failed)

    def test_no_key_fails_open(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            pick = jev_route.route("opus", SLOTS, effort_set=True, route_mode="apply")
        self.assertEqual((pick.source, pick.failed), ("fallback", "TYPESAFE_API_KEY is not set"))

    def test_effort_not_asked_when_set_and_clamped_when_disallowed(self):
        seen = {}

        def asker(state, questions):
            seen["q"] = set(questions)
            return {"answers": {"model": {"probabilities": {"haiku": 1}}}}
        jev_route.route("opus", SLOTS, effort_set=True, route_mode="apply", asker=asker)
        self.assertEqual(seen["q"], {"model"})
        pick = jev_route.route("opus", SLOTS, effort_set=False, route_mode="apply",
                               asker=answer({"haiku": 1}, {"high": 1}), allowed_efforts=lambda m: ("low",))
        self.assertIsNone(pick.effort)

    def test_state_is_clipped(self):
        state = jev_route.state_for({"TASK": "x" * 50_000}, ("haiku", "opus"))
        self.assertLess(len(state["subagent_task"]["task"]), jev_route.MAX_FIELD_CHARS + 40)

    def test_price(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read": 1_000_000, "cache_write": 0}
        self.assertEqual(jev_route.price("haiku", u), 1.0 + 5.0 + 0.1)
        self.assertIsNone(jev_route.price("luna", u))


if __name__ == "__main__":
    unittest.main()
