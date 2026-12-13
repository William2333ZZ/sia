"""The Kernel config's models: the model each Claude Code instance runs, by role and by Station."""
import unittest
from pathlib import Path

from kernel import agents, launcher
from kernel.limits import ConfigError


class ModelsConfig(unittest.TestCase):
    def tearDown(self):
        agents.use_models({})

    def test_nothing_written_keeps_the_built_in_tiers(self):
        agents.use_models(agents.checked_models(None))
        self.assertEqual(agents.model_for("implementer"), agents.MODELS["implementer"])
        self.assertEqual(agents.model_for("reviewer", "review"), agents.MODELS["reviewer"])

    def test_role_then_station(self):
        agents.use_models(agents.checked_models(
            {"implementer": "model-a", "stations": {"review": "model-c"}}))
        self.assertEqual(agents.model_for("implementer"), "model-a")
        self.assertEqual(agents.model_for("implementer", "analysis"), "model-a")
        self.assertEqual(agents.model_for("reviewer", "review"), "model-c")
        self.assertEqual(agents.model_for("reviewer"), agents.MODELS["reviewer"])
        self.assertEqual(agents.model_for(launcher.TRIAGE), agents.MODELS[launcher.TRIAGE])

    def test_codex_has_its_own_table(self):
        agents.use_models(agents.checked_models({"implementer": "model-a", "codex": {"reviewer": "model-x"}}))
        self.assertEqual(agents.codex_model_for("reviewer"), "model-x")
        self.assertEqual(agents.codex_model_for("implementer"), agents.CODEX_MODELS["implementer"])
        self.assertEqual(agents.model_for("implementer"), "model-a")
        root = Path("/nonexistent")
        inst = launcher.Instance("reviewer", root / "a", root / "s", "codex", root / "login")
        argv = agents.codex_argv(inst, "x")
        self.assertEqual(argv[argv.index("-m") + 1], "model-x")
        for bad in ({"codex": "model-x"}, {"codex": {"nobody": "model-x"}}, {"codex": {"reviewer": "a b"}}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                agents.checked_models(bad)

    def test_bad_shapes_are_refused(self):
        for bad in ("model-a", ["model-a"], {"nobody": "model-a"}, {"implementer": ""}, {"implementer": 3},
                    {"implementer": "a b"}, {"implementer": "--flag"}, {"stations": ["x"]}, {"stations": {"s": "; rm"}}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                agents.checked_models(bad)

    def test_the_command_carries_the_chosen_model(self):
        agents.use_models(agents.checked_models({"reviewer": "model-b", "stations": {"deep": "model-d"}}))
        seen = {}
        for station in ("", "deep"):
            inst = launcher.Instance("reviewer", Path("/nonexistent/a"), Path("/nonexistent/s"), station=station)
            seen[station] = agents.model_for(inst.role, inst.station)
        self.assertEqual(seen, {"": "model-b", "deep": "model-d"})


if __name__ == "__main__":
    unittest.main()
