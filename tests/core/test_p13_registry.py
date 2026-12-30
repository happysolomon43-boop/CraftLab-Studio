"""P13.2 (P13-T03): authority classes, action-port physics and three-net intent accounting."""
from __future__ import annotations

import ast
import math
import unittest
from pathlib import Path

from studio_core import wire
from studio_core.io import GateFailureError, SchemaError
from studio_registry import action_ports as A
from studio_registry import executors as E
from studio_registry import params as P

ROOT = Path(__file__).resolve().parents[2]


class Layering(unittest.TestCase):
    def test_registries_import_only_the_foundation(self):
        for name in ("params", "action_ports", "executors"):
            tree = ast.parse((ROOT / "studio_registry" / f"{name}.py").read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                for module in modules:
                    self.assertIn(module.split(".")[0], {"__future__", "copy", "math", "collections", "dataclasses",
                                                         "typing", "studio_core"}, f"{name}: {module}")


class Authority(unittest.TestCase):
    def test_the_chain_decides_and_every_win_is_logged(self):
        resolver = P.Resolver({"bundle": {"feel.gaze_lead_ms": 90}, "channel_b": {"feel.gaze_lead_ms": 200,
                                                                              "feel.settle_damping": 0.4},
                               "studio_release": {"lighting.rim_gain": 1.2}})
        got = resolver.resolve_all(["feel.gaze_lead_ms", "feel.settle_damping", "lighting.rim_gain",
                                    "motion.overshoot"])
        self.assertEqual(list(got.values()), [90, 0.4, 1.2, 1.0])
        self.assertEqual({r["param"]: r["winning_source"] for r in resolver.ledger()},
                         {"feel.gaze_lead_ms": "bundle", "feel.settle_damping": "channel_b",
                          "lighting.rim_gain": "studio_release", "motion.overshoot": "default"})

    def test_a_source_cannot_reach_outside_its_class(self):
        for source, name, value in (("studio_release", "binding.words", "x"), ("channel_b", "style.cadence", 2),
                                    ("studio_release", "identity.height_m.a", 1.7), ("lab_notes", "style.bloom", 0.1)):
            with self.subTest(source=source), self.assertRaisesRegex(GateFailureError, "authority|source"):
                P.Resolver({source: {name: value}})
        with self.assertRaisesRegex(GateFailureError, "closed"):
            P.Resolver({"bundle": {"lighting.sun_power": 3}})

    def test_identity_contradiction_and_missing_binding_fail_closed(self):
        with self.assertRaises(GateFailureError) as caught:
            P.Resolver({"bundle": {"identity.height_m.kit": 1.2}, "show_view": {"identity.height_m.kit": 1.7}})
        self.assertEqual(caught.exception.code, "ERR_SHOW_LOCK_CONFLICT")
        with self.assertRaises(GateFailureError) as caught:
            P.Resolver({}).resolve("binding.cuts")
        self.assertEqual(caught.exception.code, "ERR_BINDING_MISSING")

    def test_values_are_bounded(self):
        for name, bad in (("lighting.rim_gain", 3.0), ("style.shade_bands", 2.5), ("style.cadence", 4),
                          ("feel.settle_damping", math.nan), ("motion.overshoot", True)):
            with self.subTest(name=name), self.assertRaises(SchemaError):
                P.check_value(name, bad)

    def release(self, **change):
        base = {"schema": P.RELEASE_SCHEMA, "release_id": "r1",
                "scope": {"medium": "cel", "show": "s", "department": "lighting", "engine": "BLENDER_EEVEE"},
                "params": {"lighting.rim_gain": 1.1}}
        return {**base, **change}

    def test_releases_only_apply_where_they_were_proven(self):
        scope = {"medium": "cel", "show": "s", "engine": "BLENDER_EEVEE"}
        self.assertEqual(P.release_params(self.release(), **scope), {"lighting.rim_gain": 1.1})
        for change in ({"medium": "realistic_3d"}, {"engine": "CYCLES"}, {"show": "other"}):
            with self.subTest(change=change), self.assertRaises(GateFailureError) as caught:
                P.release_params(self.release(), **{**scope, **change})
            self.assertEqual(caught.exception.code, "ERR_SCOPE_CONTAMINATION")
        for params in ({"feel.gaze_lead_ms": 10}, {"audio.music_duck_db": 1.0}, {"style.bloom": 0.2}):
            with self.subTest(params=params), self.assertRaises(GateFailureError):
                P.validate_release(self.release(params=params))


class ActionPorts(unittest.TestCase):
    door = A.find_port(A.DEFAULT_PORTS, "humanoid", "open")

    def test_t_min_is_the_stated_physics(self):
        self.assertEqual(A.reach_ms(self.door), math.ceil(2000 * math.sqrt(0.6 / 6.0)))
        self.assertEqual(A.base_ms(self.door), 950)
        self.assertEqual(A.t_min_ms(self.door, 2.0), 950 + 633 + 1700)
        self.assertEqual(A.reach_ms({**self.door, "d_max_m": 0.01}), 250, "reach never drops below 250 ms")

    def test_spare_time_splits_twenty_fifty_thirty(self):
        start, extra = 1000, 48_000
        floor = A.plan_contact(self.door, start, start + A.t_min_ms(self.door) * 48, fps=(24, 1))
        roomy = A.plan_contact(self.door, start, start + A.t_min_ms(self.door) * 48 + extra, fps=(24, 1))
        grew = {k: (roomy["phases"][k][1] - roomy["phases"][k][0]) - (floor["phases"][k][1] - floor["phases"][k][0])
                for k in roomy["phases"]}
        self.assertEqual((grew["anticipate"], grew["operate"], grew["settle"]), (9600, 24000, 14400))
        self.assertEqual(sum(grew.values()), extra)
        self.assertEqual(roomy["phases"]["settle"][1], start + A.t_min_ms(self.door) * 48 + extra)

    def test_a_cued_contact_lands_on_the_cue_frame(self):
        cue = 96_096                                             # frame 48 at 24000/1001
        plan = A.plan_contact(self.door, 0, 192_192, fps=(24000, 1001), cue_sample=cue)
        self.assertEqual((plan["contact_sample"], plan["contact_frame"]), (cue, 48))
        phases = list(plan["phases"].values())
        self.assertTrue(all(a[1] == b[0] for a, b in zip(phases, phases[1:])), "phases are contiguous")
        self.assertEqual((phases[0][0], phases[-1][1]), (0, 192_192))

    def test_infeasible_windows_are_reported_together(self):
        short = {"id": "a", "rig": "humanoid", "verb": "open", "start_sample": 0, "end_sample": 4800}
        early = {"id": "b", "rig": "humanoid", "verb": "sit", "start_sample": 0, "end_sample": 480_000,
                 "cue_sample": 100}
        with self.assertRaises(A.ActionInfeasibleError) as caught:
            A.dry_run(A.DEFAULT_PORTS, [short, early], fps=(24, 1))
        self.assertEqual([f["id"] for f in caught.exception.details["failures"]], ["a", "b"])

    def test_table_and_validation(self):
        table = A.t_min_table(A.DEFAULT_PORTS)
        self.assertEqual(table["humanoid"]["open"], {"base_ms": 950, "reach_ms": 633, "walk_ms_per_m": 850})
        wire.validate(wire.ACTION_PORT_SCHEMA, A.DEFAULT_PORTS)
        doubled = {**A.DEFAULT_PORTS, "entries": A.DEFAULT_PORTS["entries"][:1] * 2}
        with self.assertRaises(SchemaError):
            A.validate_ports(doubled)


def intent(i, kind="drop", fate="native", priority="must", target="cues.json#/drops/0/at", fallback=None):
    return {"id": i, "kind": kind, "fate": fate, "priority": priority, "target": target, "fallback": fallback}


class ThreeNets(unittest.TestCase):
    documents = {"cues.json": {"schema": "x", "drops": [{"at": 10, "ms": 5}], "notes": "for the reader"}}

    def registry(self, *, read_all=True, verdict=True):
        built = {}

        def execute(row, contracts, context):
            drop = contracts.read("cues.json#/drops/0")
            built[row["id"]] = drop["at"] + (drop["ms"] if read_all else 0)
            return {"built": built[row["id"]]}

        registry = E.ExecutorRegistry()
        registry.register("drop", execute, lambda row, result, ctx: (verdict, result["built"]),
                          fallback=lambda row, contracts, ctx: {"fallback": True})
        return registry

    def test_every_intent_is_accounted_for_and_measured(self):
        registry = self.registry()
        intents = [intent("a"), intent("b", fate="baked"), intent("c", fate="gap", priority="should", fallback="x")]
        ledger = registry.dispatch(intents, E.Contracts(self.documents))
        self.assertEqual([r["status"] for r in ledger["rows"]], ["executed", "placed", "gap"])
        self.assertEqual(ledger["capability_gaps"], [{"id": "c", "kind": "drop", "fallback_run": True}])
        self.assertEqual([r["verified"] for r in registry.verify(intents, ledger)["rows"]], [True, True, None])

    def test_net_one_refuses_before_any_work(self):
        registry = self.registry()
        for bad, code in ((intent("a", kind="teleport"), "ERR_UNKNOWN_INTENT"),
                          (intent("a", fate="gap"), "ERR_MUST_GAP"),
                          (intent("a", target="cues.json#/drops/9/at"), "ERR_CONTRACT_TARGET")):
            with self.subTest(code=code), self.assertRaises((GateFailureError, SchemaError)) as caught:
                registry.dispatch([bad], E.Contracts(self.documents))
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(SchemaError):
            registry.register("drop", lambda *a: {}, lambda *a: (True, 0))
        same = lambda *a: (True, 0)                                                                   # noqa: E731
        with self.assertRaises(SchemaError):
            registry.register("self", same, same)

    def test_net_two_catches_a_field_nobody_read(self):
        with self.assertRaises(E.CoverageError) as caught:
            self.registry(read_all=False).dispatch([intent("a")], E.Contracts(self.documents))
        self.assertEqual(caught.exception.details["fields"], ["cues.json#/drops/0/ms"])
        self.registry(read_all=False).dispatch(
            [intent("a")], E.Contracts(self.documents, informational=["cues.json#/drops/*/ms"]))

    def test_looking_at_keys_is_not_reading_values(self):
        contracts = E.Contracts({"a.json": {"x": 1, "y": {"z": [1, 2]}}})
        view = contracts.document("a.json")
        self.assertEqual((len(view), "x" in view, list(view), len(view["y"]["z"])), (2, True, ["x", "y"], 2))
        self.assertEqual(len(contracts.unconsumed()), 3)
        with self.assertRaises(TypeError):
            view["x"] = 2
        self.assertEqual(view.get("x"), 1)
        self.assertEqual(sum(view["y"]["z"]), 3)
        self.assertEqual(contracts.unconsumed(), [])

    def test_net_three_is_not_the_executor_vouching_for_itself(self):
        registry = self.registry(verdict=False)
        ledger = registry.dispatch([intent("a")], E.Contracts(self.documents))
        with self.assertRaises(GateFailureError) as caught:
            registry.verify([intent("a")], ledger)
        self.assertEqual(caught.exception.code, "ERR_INTENT_UNVERIFIED")
        with self.assertRaises(GateFailureError) as caught:
            registry.verify([intent("a"), intent("lost")], ledger)
        self.assertEqual(caught.exception.code, "ERR_INTENT_VANISHED")


class Blanks(unittest.TestCase):
    def test_only_the_four_context_names_are_filled(self):
        context = {"source_token": "t", "breakdown_sha256": "a" * 64, "style_profile_id": "s",
                   "timebase_ref": {"fps_num": 24}}
        score = {"source_token": {"$blank": "ctx.source_token"}, "rows": [{"t": {"$blank": "ctx.timebase_ref"}}]}
        self.assertEqual(E.resolve_blanks(score, context),
                         {"source_token": "t", "rows": [{"t": {"fps_num": 24}}]})
        for bad in ({"$blank": "ctx.cast"}, {"$blank": "ctx.source_token", "extra": 1}):
            with self.assertRaisesRegex(SchemaError, "blank"):
                E.resolve_blanks({"x": bad}, context)
        with self.assertRaisesRegex(SchemaError, "no style_profile_id"):
            E.resolve_blanks({"$blank": "ctx.style_profile_id"}, {})


class CapabilityProbes(unittest.TestCase):
    def test_the_cpu_suite_measures_every_feature_it_claims(self):
        import json
        import tempfile

        from studio_pipeline.probe import run_capability_probes

        with tempfile.TemporaryDirectory() as temp:
            result = run_capability_probes(Path(temp) / "cap", probe_cpu=True)
            report = json.loads((Path(temp) / "cap/capability.json").read_text())
        wire.validate(wire.CAPABILITY_SCHEMA, report)
        statuses = {p["id"]: p["status"] for p in report["probes"]}
        self.assertNotIn("rejected", statuses.values(), [p for p in report["probes"] if p["status"] == "rejected"])
        for feature in ("audio.cue_onset", "audio.dropout", "audio.bleep", "audio.ducking", "audio.linked_stems",
                        "audio.loudness", "av.parity", "action.t_min", "intent.coverage"):
            self.assertIn(feature, result["features"])
        self.assertEqual(report["t_min_table"]["humanoid"]["open"]["base_ms"], 950)
        self.assertIn("lighting.rim_gain", report["enums"]["finish_parameters"])

    def test_a_probe_that_cannot_measure_claims_nothing(self):
        from unittest import mock

        from studio_pipeline import cpu_probes

        with mock.patch.object(cpu_probes.shutil, "which", return_value=None):
            rows = {p["feature"]: p for p in cpu_probes.run()}
        self.assertEqual({rows[f]["status"] for f in ("audio.linked_stems", "audio.loudness", "av.parity")},
                         {"ignored"})
        self.assertEqual(rows["av.parity"]["level"], "L0")

    def test_a_broken_implementation_is_rejected_not_hidden(self):
        from unittest import mock

        from audio_tools import linked_master
        from studio_pipeline import cpu_probes

        real = linked_master.build_buses

        def silent_dropout(spec, base):
            return real({k: v for k, v in spec.items() if k != "dropouts"}, base)

        with mock.patch.object(linked_master, "build_buses", silent_dropout):
            rows = {p["feature"]: p["status"] for p in cpu_probes.run()}
        self.assertEqual(rows["audio.dropout"], "rejected")


if __name__ == "__main__":
    unittest.main()
