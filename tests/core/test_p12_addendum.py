"""P12 addendum tests for mode='series', --handoff intake, CraftLab Studio rebrand, and companion telemetry."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from director_engine.creative import binding
from director_engine.creative.series_bible import CastWardrobeManifest, SeriesBible, WorldBible
from production_engine import editions, handoff_intake
from production_engine.verify import refinement_loop, smart_verify
from studio_core import STUDIO_BRAND_NAME, STUDIO_SLUG
from studio_core.io import GateFailureError, IntegrityError, PathSafetyError, sha256_file, studio_root
from visual_asset_engine import external_library

ROOT = studio_root()
CLI = [sys.executable, str(ROOT / "production_studio.py")]


def _make_sample_bible() -> SeriesBible:
    return SeriesBible(
        series_id="demo_series",
        cast={
            "lead": CastWardrobeManifest(
                actor_id="lead",
                identity_bible_sha256="a" * 64,
                outfit_variants={"default": "trench"},
                voice_id="v_lead",
                cast_tier="core_main",
                voice_persona="deadpan_anchor",
            ),
            "rival": CastWardrobeManifest(
                actor_id="rival",
                identity_bible_sha256="b" * 64,
                cast_tier="arc_antagonist",
                voice_persona="theatrical_foil",
            ),
        },
        world_bible=WorldBible(sites={"study": {"room_id": "study_v1"}}),
        arcs=(
            {
                "arc_id": "arc_1",
                "arc_kind": "seasonal",
                "chronology_order": 1,
                "open_threads": ["missing_key"],
            },
        ),
        relationships=(
            {
                "actor_a": "lead",
                "actor_b": "rival",
                "dynamic_role": "reluctant_rivals",
                "status_balance": "lead_high",
                "shared_gags": ["desk_lamp_click"],
            },
        ),
        incoming_state={"lamp_lit": False},
        outgoing_state={"lamp_lit": True},
    )


def _write_bundle(bundle_dir: Path, *, bible: SeriesBible | None = None, extra_manifest: dict | None = None) -> tuple[Path, str | None]:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    intent_p = bundle_dir / "intent.json"
    intent_p.write_text(
        json.dumps({"mode": "series", "title": "Ep01", "allow_face_likeness_from_parent": False}),
        encoding="utf-8",
    )
    ms_p = bundle_dir / "DIRECTORS_MASTER_SCRIPT.md"
    ms_p.write_text("# Episode 1\n\nFG desk, MG lamp, BG corridor gag.\n", encoding="utf-8")
    anchor_p = bundle_dir / "anchor_pack.json"
    anchor_p.write_text(json.dumps({"schema": "studio-anchor-pack/v1", "slots": []}), encoding="utf-8")
    files = {
        "intent": {"path": "intent.json", "sha256": sha256_file(intent_p)},
        "master_script": {"path": "DIRECTORS_MASTER_SCRIPT.md", "sha256": sha256_file(ms_p)},
        "anchor_pack": {"path": "anchor_pack.json", "sha256": sha256_file(anchor_p)},
    }
    sb_sha = None
    if bible is not None:
        sb_p = bundle_dir / "series_bible.json"
        sb_p.write_text(json.dumps(bible.to_dict(), indent=2), encoding="utf-8")
        files["series_bible"] = {"path": "series_bible.json", "sha256": sha256_file(sb_p)}
        sb_sha = bible.sha256()
    manifest = {
        "schema": handoff_intake.HANDOFF_SCHEMA,
        "staging_planes_active": ["fg", "mg", "bg"],
        "files": files,
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    man_p = bundle_dir / "handoff_manifest.json"
    man_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return man_p, sb_sha


class P12AddendumTests(unittest.TestCase):
    def test_brand_constants_bucket_alias_and_external_cache(self) -> None:
        self.assertEqual(STUDIO_BRAND_NAME, "CraftLab Studio")
        self.assertEqual(STUDIO_SLUG, "craftlab_studio")
        self.assertEqual(editions.normalize_bucket("public"), "rrs")
        self.assertEqual(editions.normalize_bucket("rrs"), "rrs")
        self.assertEqual(editions.normalize_bucket("latest"), "latest")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            out = Path(td) / "out"
            (src / "LICENSES").mkdir(parents=True)
            (src / "LICENSES" / "creative.md").write_text("ok\n", encoding="utf-8")
            (src / "LICENSES" / "SculptGL-MIT.txt").write_text("ok\n", encoding="utf-8")
            rep = editions.package_edition(src, "public", output_dir=out, write_archive=True)
            self.assertEqual(rep["bucket"], "rrs")
            self.assertTrue(Path(rep["archive_path"]).name.startswith(f"{STUDIO_SLUG}_"))
            self.assertTrue(external_library.root().as_posix().endswith("external_assets"))

    def test_series_bible_extended_fields_and_sha_stability(self) -> None:
        bible = _make_sample_bible()
        rt = SeriesBible.from_dict(bible.to_dict())
        self.assertEqual(bible.sha256(), rt.sha256())
        self.assertEqual(rt.arcs[0]["arc_id"], "arc_1")
        self.assertEqual(rt.relationships[0]["dynamic_role"], "reluctant_rivals")
        self.assertEqual(rt.cast["lead"].cast_tier, "core_main")
        self.assertEqual(rt.incoming_state["lamp_lit"], False)
        self.assertEqual(rt.outgoing_state["lamp_lit"], True)
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            (pdir / binding.SERIES_BIBLE_NAME).write_text(json.dumps(rt.to_dict()), encoding="utf-8")
            self.assertEqual(binding.series_bible_sha256(pdir), bible.sha256())
            intent = binding.project_intent(pdir, "series", {"fps": "24/1", "total_frames": 144})
            self.assertEqual(intent.mode, "series")

    def test_handoff_bundle_cli_and_fail_closed_guards(self) -> None:
        from reference_engine.common import project as ref_project

        bible = _make_sample_bible()
        proj_name = "zz_tmp_p12_handoff_test"
        proj_path = ref_project(proj_name)
        cache_path = ROOT / "assets" / "cache" / "handoff_refs" / proj_name
        shutil.rmtree(proj_path, ignore_errors=True)
        shutil.rmtree(cache_path, ignore_errors=True)
        try:
            with tempfile.TemporaryDirectory() as td:
                bdir = Path(td) / "bundle"
                man_p, sb_sha = _write_bundle(bdir, bible=bible)
                proc = subprocess.run(
                    [*CLI, "project", "new", proj_name, "--mode", "series", "--handoff", str(bdir), "--json"],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
                out_doc = json.loads(proc.stdout)
                actual_proj = Path(out_doc["data"]["project"])
                receipt = json.loads((actual_proj / "handoff_receipt.json").read_text(encoding="utf-8"))
                prod = json.loads((actual_proj / "production.json").read_text(encoding="utf-8"))
                self.assertEqual(receipt["gate_stop"], "G1_SCOPE_LOCK")
                self.assertEqual(receipt["series_bible_sha256"], sb_sha)
                self.assertEqual(prod["mode"], "series")
                self.assertTrue((cache_path / "anchor_pack.json").is_file())

                # guide_reference_usage binds handoff_manifest cleanly
                guid = smart_verify.guide_reference_usage("stage_3", "animation_3d", handoff_manifest=man_p)
                self.assertIn("handoff_bindings", guid)
                self.assertEqual(guid["handoff_bindings"]["master_script_ref"], "DIRECTORS_MASTER_SCRIPT.md")
                self.assertEqual(guid["handoff_bindings"]["staging_planes_active"], ["fg", "mg", "bg"])

                # Tampered SHA-256 fails closed
                bad_sha = Path(td) / "bad_sha"
                _write_bundle(bad_sha, bible=bible)
                (bad_sha / "intent.json").write_text('{"tampered": true}', encoding="utf-8")
                with self.assertRaises(IntegrityError):
                    handoff_intake.validate_handoff_bundle(bad_sha)

                # Path traversal fails closed
                bad_path = Path(td) / "bad_path"
                _write_bundle(bad_path)
                m = json.loads((bad_path / "handoff_manifest.json").read_text(encoding="utf-8"))
                m["files"]["evil"] = {"path": "../secret.txt", "sha256": "0" * 64}
                (bad_path / "handoff_manifest.json").write_text(json.dumps(m), encoding="utf-8")
                with self.assertRaises(PathSafetyError):
                    handoff_intake.validate_handoff_bundle(bad_path)

                # craftlab import fails closed
                bad_imp = Path(td) / "bad_imp"
                _write_bundle(bad_imp)
                (bad_imp / "sneaky.py").write_text("import craftlab.secret\n", encoding="utf-8")
                with self.assertRaises(GateFailureError):
                    handoff_intake.validate_handoff_bundle(bad_imp)

                # identity/voice firewall fails closed
                bad_id = Path(td) / "bad_id"
                _write_bundle(bad_id, extra_manifest={"allow_face_likeness_from_parent": True})
                with self.assertRaises(GateFailureError):
                    handoff_intake.validate_handoff_bundle(bad_id)
        finally:
            shutil.rmtree(proj_path, ignore_errors=True)
            shutil.rmtree(cache_path, ignore_errors=True)

    def test_zero_craftlab_imports_across_studio(self) -> None:
        offenders: list[str] = []
        skip_dirs = {".git", "__pycache__", "tests", "corpora", "dist", "node_modules", ".venv"}
        for py in ROOT.rglob("*.py"):
            rel_parts = py.relative_to(ROOT).parts
            if any(p in skip_dirs for p in rel_parts):
                continue
            tree = ast.parse(py.read_text(encoding="utf-8", errors="ignore"), str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0].lower() == "craftlab":
                            offenders.append(str(py.relative_to(ROOT)))
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    if (node.module or "").split(".")[0].lower() == "craftlab":
                        offenders.append(str(py.relative_to(ROOT)))
        self.assertEqual(offenders, [], msg=f"Forbidden craftlab imports: {offenders}")

    def test_companion_telemetry_exports_and_domain_classification(self) -> None:
        self.assertEqual(
            refinement_loop.classify_root_cause("obscured_bg_gag_plane")["root_cause"],
            "Pose / Blocking",
        )
        self.assertEqual(
            refinement_loop.classify_root_cause("sfx_restraint_breach")["root_cause"],
            "Audio Mix / Expressive Sound",
        )
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            bt_path = refinement_loop.export_beat_timing_report(
                pdir,
                shots=[{"shot_id": "sh010", "start_frame": 0, "end_frame": 72}],
                fps_rational="24/1",
                cut_offsets_frames=(0,),
                visual_refresh_median_s=3.0,
                lufs=-14.1,
                sfx_per_min=8.0,
            )
            pm_path = refinement_loop.export_studio_postmortem(
                pdir,
                review_record={
                    "playable_sha256": "c" * 64,
                    "verdict": "pass",
                    "axis_scores": {"Q1": {"score": 3, "citations": ["frame_0001"]}},
                    "defects": [],
                    "reference_citations": [],
                },
                failed_attempts=[],
                capability_gaps_hit=["none"],
                peak_resources={"rss_mb": 200, "vram_mb": 0, "wall_sec": 1.2, "disk_mb": 4.0},
            )
            bt = json.loads(bt_path.read_text(encoding="utf-8"))
            pm = json.loads(pm_path.read_text(encoding="utf-8"))
            self.assertEqual(bt["schema"], refinement_loop.BEAT_TIMING_REPORT_SCHEMA)
            self.assertEqual(bt["total_frames"], 72)
            self.assertEqual(pm["schema"], refinement_loop.STUDIO_POSTMORTEM_SCHEMA)
            self.assertEqual(pm["q_scores"]["Q1"], 3)


if __name__ == "__main__":
    unittest.main()
