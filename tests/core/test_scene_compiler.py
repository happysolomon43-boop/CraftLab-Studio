"""Unit tests for SceneRevision compiler, Blender workers, progressive_previs v2, foundation worker, and publication MAX_FRAMES."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import blender_runtime
from blender import studio_scene_render_worker, studio_scene_worker
from production_engine import time_contracts, workflow
from production_engine.runtime import native_scene_blender, progressive_previs, scene_compiler
from studio_core.io import EGLUnavailableError, PathSafetyError, read_json_strict, sha256_file, write_json_atomic
from visual_asset_engine.construction import publication


class _FakeCollection:
    def __init__(self, name: str, library: object | None = None) -> None:
        self.name = name
        self.library = library
        self.objects = _FakeObjectContainer()

    def override_hierarchy_create(self, scene: object, view_layer: object) -> None:
        return None


class _FakeObjectContainer(dict):
    def link(self, obj: object) -> None:
        self[getattr(obj, "name")] = obj

    def new(self, name: str, data: object) -> object:
        return types.SimpleNamespace(
            name=name,
            data=data,
            users=1,
            instance_type=None,
            instance_collection=None,
            matrix_world=[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            animation_data=None,
        )

    def __iter__(self):
        return iter(self.values())


class _FakeCollectionContainer(dict):
    def __iter__(self):
        return iter(self.values())


class _FakeLibrary:
    def __init__(self, filepath: str, available_collections: list[str]) -> None:
        self.filepath = filepath
        self._available = available_collections

    def reload(self) -> None:
        if self.filepath.endswith("broken.blend"):
            self._available = []


def _make_fake_bpy(
    collections_by_file: dict[str, list[str]],
    *,
    fail_datapath: bool = False,
    swap_move_cam: bool = False,
) -> types.ModuleType:
    bpy = types.ModuleType("bpy")
    bpy.app = types.SimpleNamespace(version=(5, 2, 5), version_string="5.2.5")
    # Mirror the binary's RNA engine enum (queried dynamically by the render worker).
    _engines = [types.SimpleNamespace(identifier=e) for e in ("BLENDER_EEVEE", "BLENDER_WORKBENCH", "CYCLES")]
    bpy.types = types.SimpleNamespace(
        RenderSettings=types.SimpleNamespace(
            bl_rna=types.SimpleNamespace(properties={"engine": types.SimpleNamespace(enum_items=_engines)})
        )
    )

    scene = types.SimpleNamespace(
        render=types.SimpleNamespace(
            fps=24,
            fps_base=1.0,
            resolution_x=1920,
            resolution_y=1080,
            resolution_percentage=100,
            engine="BLENDER_EEVEE_NEXT",
            filepath="",
            image_settings=types.SimpleNamespace(file_format="PNG"),
        ),
        view_settings=types.SimpleNamespace(view_transform="AgX", look="None", exposure=0.0),
        frame_start=0,
        frame_end=0,
        frame_current=0,
        camera=None,
        collection=types.SimpleNamespace(objects=_FakeObjectContainer()),
        eevee=types.SimpleNamespace(taa_render_samples=16),
        cycles=types.SimpleNamespace(device="CPU", samples=32, use_denoising=False, denoiser="OPENIMAGEDENOISE"),
    )
    scene.frame_set = lambda f: setattr(scene, "frame_current", f)

    class _LibList(list):
        pass

    libraries = _LibList()
    collections = _FakeCollectionContainer()
    objects = scene.collection.objects
    actions: list[object] = []

    class _LoadCtx:
        def __init__(self, filepath: str, link: bool = True, relative: bool = True) -> None:
            self.filepath = str(Path(filepath).resolve())
            self.data_from = types.SimpleNamespace(collections=list(collections_by_file.get(self.filepath, [])))
            self.data_to = types.SimpleNamespace(collections=[])

        def __enter__(self):
            return self.data_from, self.data_to

        def __exit__(self, *args):
            lib = _FakeLibrary(self.filepath, list(self.data_from.collections))
            libraries.append(lib)
            for cname in self.data_to.collections:
                collections[cname] = _FakeCollection(cname, library=lib)

    libraries.load = _LoadCtx

    def _save_as_mainfile(filepath: str, compress: bool = False, relative_remap: bool = True) -> None:
        Path(filepath).write_bytes(b"FAKE_BLEND_V5")

    def _open_mainfile(filepath: str, load_ui: bool = False, use_scripts: bool = False) -> None:
        if fail_datapath:
            strip = types.SimpleNamespace(name="Walk", frame_start=0.0, frame_end=24.0)
            track = types.SimpleNamespace(name="Main", strips=[strip])
            fc = types.SimpleNamespace(data_path="pose.bones['Missing'].location")
            act = types.SimpleNamespace(name="Act", fcurves=[fc])
            obj = types.SimpleNamespace(
                name="Hero",
                users=1,
                matrix_world=[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                animation_data=types.SimpleNamespace(nla_tracks=[track], action=act),
                path_resolve=lambda dp: (_ for _ in ()).throw(ValueError("missing")),
            )
            objects["Hero"] = obj
            actions.append(act)
        if swap_move_cam and scene.camera is not None:
            orig_reload = libraries[0].reload

            def _bad_reload() -> None:
                orig_reload()
                scene.camera.matrix_world = [[2, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]

            libraries[0].reload = _bad_reload

    def _render(write_still: bool = True) -> None:
        Image.new("RGB", (scene.render.resolution_x, scene.render.resolution_y), (40, 80, 120)).save(scene.render.filepath)

    bpy.data = types.SimpleNamespace(
        libraries=libraries,
        collections=collections,
        objects=objects,
        actions=actions,
        cameras=types.SimpleNamespace(new=lambda name: types.SimpleNamespace(name=name)),
    )
    bpy.context = types.SimpleNamespace(
        scene=scene,
        view_layer=types.SimpleNamespace(),
        preferences=types.SimpleNamespace(addons={}),
    )
    bpy.ops = types.SimpleNamespace(
        wm=types.SimpleNamespace(
            read_factory_settings=lambda use_empty=True: None,
            save_as_mainfile=_save_as_mainfile,
            open_mainfile=_open_mainfile,
        ),
        file=types.SimpleNamespace(make_paths_relative=lambda: None, pack_all=lambda: None),
        render=types.SimpleNamespace(render=_render),
    )
    return bpy


class SceneCompilerTests(unittest.TestCase):
    def test_compile_720_frame_ntsc_multiformat_and_chunking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            for fmt in ("16:9", "9:16", "3840x2160", "7680x4320"):
                rev = scene_compiler.compile_scene_revision(
                    proj,
                    "sh010",
                    tier="proxy",
                    fps="24000/1001",
                    format_spec=fmt,
                    frame_range=(0, 720),
                )
                self.assertEqual(rev.fps, "24000/1001")
                self.assertEqual(rev.frame_count, 720)
                chunks = rev.chunk_ranges()
                self.assertEqual(len(chunks), 6)
                self.assertEqual(chunks[0], (0, 120))
                self.assertEqual(chunks[-1], (600, 720))
                p = proj / "rev.json"
                rev.write_atomic(p)
                loaded = scene_compiler.read_revision(p)
                self.assertEqual(loaded.revision_sha256, rev.revision_sha256)

    def test_scene_worker_build_swap_and_missing_collection_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            m_proxy = root / "assets" / "hero_s0.blend"
            m_prod = root / "assets" / "hero_s5.blend"
            m_proxy.parent.mkdir(parents=True)
            m_proxy.write_bytes(b"HERO_PROXY")
            m_prod.write_bytes(b"HERO_PROD")
            out_blend = root / "shots" / "sh010" / "sh010.blend"
            rev = scene_compiler.compile_scene_revision(
                root,
                "sh010",
                tier="proxy",
                fps="24000/1001",
                format_spec="16:9",
                frame_range=(0, 720),
                masters=[
                    {
                        "subject_id": "hero",
                        "collection": "MASTER_hero",
                        "blend_path": str(m_proxy),
                        "sha256": sha256_file(m_proxy),
                        "tier_paths": {"proxy": str(m_proxy), "production_native": str(m_prod)},
                    }
                ],
            )
            rev_path = root / "rev.json"
            rev.write_atomic(rev_path)
            job = scene_compiler.build_scene_job(
                rev,
                revision_path=rev_path,
                out_blend_path=out_blend,
                rel_base_dir=out_blend.parent,
                mode="build",
            )
            bpy = _make_fake_bpy({str(m_proxy.resolve()): ["MASTER_hero"], str(m_prod.resolve()): ["MASTER_hero"]})
            receipt = studio_scene_worker.assemble_scene_with_bpy(bpy, job, rev.to_dict())
            scene_compiler.validate_build_receipt(receipt, expected_masters=["hero"])
            self.assertTrue(receipt["linked_masters"][0].startswith("//"))
            self.assertEqual(receipt["frame_range"], [0, 720])
            self.assertEqual(bpy.context.scene.frame_end, 719)
            self.assertEqual(bpy.context.scene.render.fps, 24)
            self.assertAlmostEqual(bpy.context.scene.render.fps_base, 1.001, places=6)

            # Successful tier swap
            prod_rev = rev.resolve_tier_revision("production_native")
            swap_job = scene_compiler.build_scene_job(
                prod_rev,
                revision_path=rev_path,
                out_blend_path=out_blend,
                rel_base_dir=out_blend.parent,
                mode="swap_tier",
                target_tier="production_native",
            )
            swap_rec = studio_scene_worker.swap_tier_with_bpy(bpy, swap_job, prod_rev.to_dict())
            scene_compiler.validate_build_receipt(swap_rec, expected_masters=["hero"])
            self.assertEqual(swap_rec["unresolved_datapaths"], [])
            self.assertEqual(swap_rec["frame_range"], receipt["frame_range"])
            self.assertEqual(swap_rec["camera_matrix"], receipt["camera_matrix"])
            self.assertEqual(swap_rec["nla_strips"], receipt["nla_strips"])

            # Aborted swap preserves existing .blend bytes
            out_blend.write_bytes(b"ORIGINAL_GOOD_BLEND")
            bad_bpy = _make_fake_bpy({str(m_prod.resolve()): ["MASTER_hero"]}, fail_datapath=True)
            with self.assertRaisesRegex(ValueError, "without overwriting"):
                studio_scene_worker.swap_tier_with_bpy(bad_bpy, swap_job, prod_rev.to_dict())
            self.assertEqual(out_blend.read_bytes(), b"ORIGINAL_GOOD_BLEND")

            # Missing collection fails closed
            empty_bpy = _make_fake_bpy({str(m_proxy.resolve()): ["WRONG_NAME"]})
            with self.assertRaisesRegex(ValueError, "Missing required collection"):
                studio_scene_worker.assemble_scene_with_bpy(empty_bpy, job, rev.to_dict())

            # Receipt validator rejects absolute paths
            with self.assertRaises(PathSafetyError):
                scene_compiler.validate_build_receipt(
                    {
                        "schema": "scene-build-receipt/v1",
                        "out_blend_sha256": sha256_file(out_blend),
                        "linked_masters": ["/abs/path/hero.blend"],
                        "unresolved_datapaths": [],
                        "override_rebind_errors": [],
                    }
                )

    def test_render_worker_atomic_png_and_progressive_previs_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "demo"
            proj.mkdir()
            cache = root / "cache"
            # Fake managed blender executable executing stub build/render jobs
            fake_exe = root / "fake_blender"
            fake_exe.write_text(
                f"#!{sys.executable}\n"
                "import hashlib, json, os, sys\n"
                "from pathlib import Path\n"
                "from PIL import Image\n"
                "argv = sys.argv[sys.argv.index('--') + 1:]\n"
                "job = json.loads(Path(argv[0]).read_text())\n"
                "out = Path(argv[1])\n"
                "if job['schema'] == 'scene-build-job/v1':\n"
                "    bp = Path(job['out_blend_path'])\n"
                "    bp.parent.mkdir(parents=True, exist_ok=True)\n"
                "    bp.write_bytes(b'STUB_BLEND')\n"
                "    sha = hashlib.sha256(bp.read_bytes()).hexdigest()\n"
                "    rec = {'schema': 'scene-build-receipt/v1', 'blender_version': '5.2.5', 'out_blend_sha256': sha, 'linked_masters': [], 'unresolved_datapaths': [], 'override_rebind_errors': [], 'warnings': [], 'elapsed_s': 0.01}\n"
                "    out.write_text(json.dumps(rec))\n"
                "elif job['schema'] == 'scene-render-job/v1':\n"
                "    od = Path(job['out_dir']); od.mkdir(parents=True, exist_ok=True)\n"
                "    w, h = job['format']['width'], job['format']['height']\n"
                "    written, man = [], {}\n"
                "    for f in range(job['frames'][0], job['frames'][1]):\n"
                "        fin = od / (job['file_pattern'] % f)\n"
                "        tmp = fin.with_name(fin.stem + '.tmp' + fin.suffix)\n"
                "        Image.new('RGB', (w, h), (30, 60, 90)).save(tmp)\n"
                "        os.replace(tmp, fin)\n"
                "        written.append(fin.name)\n"
                "        man[fin.name] = hashlib.sha256(fin.read_bytes()).hexdigest()\n"
                "    rec = {'schema': 'scene-render-receipt/v1', 'actual_engine': job['engine'], 'actual_device': 'GPU_EGL', 'frames_written': written, 'sha256_manifest': man, 'peak_rss_bytes': 1024, 'elapsed_s': 0.01}\n"
                "    out.write_text(json.dumps(rec))\n",
                encoding="utf-8",
            )
            fake_exe.chmod(fake_exe.stat().st_mode | stat.S_IXUSR)

            profile = {"schema": "host-profile/v1", "devices": ["OPTIX", "CPU"], "egl_available": True, "egl_error": None}
            # Silent animatic pass at 24000/1001, 16:9 (draft custom 160x90 for speed)
            res = progressive_previs.render(
                proj,
                root / "out_silent",
                fps="24000/1001",
                format_spec="160x90",
                silent=True,
                frame_range=(0, 12),
                executable=fake_exe,
                host_profile=profile,
                cache_dir=cache,
            )
            self.assertFalse(res["audio_present"])
            self.assertEqual(res["video"]["frames"], 12)
            verified = progressive_previs.verify(proj, root / "out_silent", decode=True)
            self.assertEqual(verified["schema"], "studio-progressive-previs/v2")

            gate = workflow.gate_render(
                proj,
                clock=time_contracts.FrameClock(fps="24000/1001", start=0, end=12, audio=None),
                media_path=res["animatic_path"],
            )
            self.assertEqual(gate["status"], "passed")
            self.assertFalse(gate["audio_present"])

            # Dialogue negative control: dropping audio fails gate_render
            bad_gate = workflow.gate_render(
                proj,
                clock=time_contracts.FrameClock(fps="24000/1001", start=0, end=12, audio={"path": "audio/vo.wav", "start_frame": 0}),
                media_path=res["animatic_path"],
            )
            self.assertEqual(bad_gate["status"], "failed")

            # Real audio WAV 0-sample PCM drift check via encode_movie + verify_decoded_pcm
            wav = proj / "audio" / "vo.wav"
            wav.parent.mkdir(parents=True)
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.5", "-ac", "2", "-c:a", "pcm_s16le", str(wav)],
                check=True,
            )
            pcm_wav = time_contracts.verify_decoded_pcm(wav, expected_rate=48000, expected_channels=2, expected_samples=24000, tolerance_samples=0)
            self.assertTrue(pcm_wav["passed"])
            self.assertEqual(pcm_wav["drift_samples"], 0)

            # Direct studio_scene_render_worker unit check with mock bpy (AgX + atomic write)
            bfile = root / "scene.blend"
            bfile.write_bytes(b"SCENE_BYTES")
            bpy = _make_fake_bpy({})
            bpy.context.scene.camera = types.SimpleNamespace(name="CAM_PROD_sh010")
            bpy.context.scene.collection.objects["CAM_PROD_sh010"] = bpy.context.scene.camera
            rev = scene_compiler.compile_scene_revision(proj, "sh010", fps=24, format_spec="160x90", frame_range=(0, 3), render_settings={"engine": "CYCLES", "samples": 4, "allow_cpu_fallback": True})
            rjob = scene_compiler.build_render_job(rev, blend_path=bfile, blend_sha256=sha256_file(bfile), out_dir=root / "direct_frames")
            rrec = studio_scene_render_worker.render_job_with_bpy(bpy, rjob)
            self.assertEqual(rrec["view_transform"], "AgX")
            self.assertEqual(rrec["actual_device"], "CPU")
            self.assertEqual(len(rrec["frames_written"]), 3)

    def test_egl_and_cycles_device_negotiation(self) -> None:
        no_egl = {"devices": ["CPU"], "egl_available": False, "egl_error": "no display"}
        with self.assertRaises(EGLUnavailableError):
            blender_runtime.negotiate_render_backend("BLENDER_EEVEE_NEXT", host_profile=no_egl)
        with self.assertRaisesRegex(RuntimeError, "allow_cpu_fallback"):
            blender_runtime.negotiate_render_backend("CYCLES", host_profile=no_egl, allow_cpu_fallback=False)
        cpu = blender_runtime.negotiate_render_backend("CYCLES", host_profile=no_egl, allow_cpu_fallback=True)
        self.assertEqual(cpu["actual_device"], "CPU")
        self.assertTrue(cpu["warnings"])
        gpu = blender_runtime.negotiate_render_backend("CYCLES", host_profile={"devices": ["CUDA", "OPTIX", "CPU"], "egl_available": False})
        self.assertEqual(gpu["actual_device"], "OPTIX")

    def test_foundation_worker_relative_paths_and_publication_max_frames(self) -> None:
        src = (Path(__file__).resolve().parents[2] / "blender" / "studio_foundation_worker.py").read_text(encoding="utf-8")
        self.assertNotIn("make_paths_absolute", src)
        self.assertIn("make_paths_relative", src)
        self.assertIn("relative_remap=True", src)
        self.assertIn("require_version", src)
        self.assertNotIn("director_engine", src)

        self.assertGreaterEqual(publication.MAX_FRAMES, 108000)
        info = publication.clock_info(
            {"mode": "production", "local": {"start": 0, "end": 720, "fps": "24000/1001"}, "production_interval": [0, 720], "frame_offset": 0},
            animated=True,
        )
        self.assertEqual(info["fps"], "24000/1001")
        self.assertEqual(info["interval"], [0, 720])

    def test_live_blender_720f_link_swap_abort_and_render(self) -> None:
        import json
        import settings
        from studio_core.io import SubprocessFailureError

        exe = settings.blender_exe(required=False)
        if not exe:
            self.skipTest("Blender 5.x+ unavailable")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj"
            assets_dir = proj / "assets"
            worlds_dir = proj / "worlds"
            assets_dir.mkdir(parents=True)
            worlds_dir.mkdir(parents=True)
            cache = root / "cache"

            hero_s0 = assets_dir / "hero_S0.blend"
            hero_s5 = assets_dir / "hero_S5.blend"
            hero_bad = assets_dir / "hero_bad.blend"
            world_w0 = worlds_dir / "world_W0.blend"
            world_w4 = worlds_dir / "world_W4.blend"

            make_script = root / "make_fixtures.py"
            make_script.write_text(
                "import bpy, sys\n"
                "from pathlib import Path\n"
                "args = sys.argv[sys.argv.index('--') + 1:]\n"
                "hero_s0, hero_s5, hero_bad, world_w0, world_w4 = [Path(a) for a in args]\n"
                "def save_coll(path, cname, oname, verts, faces):\n"
                "    bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                "    c = bpy.data.collections.new(cname)\n"
                "    bpy.context.scene.collection.children.link(c)\n"
                "    me = bpy.data.meshes.new(oname + 'Mesh')\n"
                "    me.from_pydata(verts, [], faces)\n"
                "    me.update()\n"
                "    ob = bpy.data.objects.new(oname, me)\n"
                "    c.objects.link(ob)\n"
                "    bpy.ops.wm.save_as_mainfile(filepath=str(path))\n"
                "save_coll(hero_s0, 'MASTER_hero', 'HeroObj', [(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)], [(0,1,2,3)])\n"
                "save_coll(hero_s5, 'MASTER_hero', 'HeroObj', [(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0),(-1,-1,2),(1,-1,2),(1,1,2),(-1,1,2)], [(0,1,2,3),(4,5,6,7)])\n"
                "save_coll(hero_bad, 'WRONG_hero', 'HeroObj', [(0,0,0)], [])\n"
                "save_coll(world_w0, 'WORLD_main', 'FloorObj', [(-4,-4,-1),(4,-4,-1),(4,4,-1),(-4,4,-1)], [(0,1,2,3)])\n"
                "save_coll(world_w4, 'WORLD_main', 'FloorObj', [(-8,-8,-1),(8,-8,-1),(8,8,-1),(-8,8,-1)], [(0,1,2,3)])\n",
                encoding="utf-8",
            )
            blender_runtime.run_managed(
                make_script,
                [hero_s0, hero_s5, hero_bad, world_w0, world_w4],
                project_dir=proj,
                job_id="make_scene_fixtures",
                executable=exe,
                cache_dir=cache,
            )

            rev = scene_compiler.compile_scene_revision(
                proj,
                "sh010",
                tier="proxy",
                fps="24000/1001",
                format_spec="16:9",
                frame_range=(0, 720),
                masters=[
                    {
                        "subject_id": "hero",
                        "collection": "MASTER_hero",
                        "blend_path": str(hero_s0),
                        "sha256": sha256_file(hero_s0),
                        "tier_paths": {"proxy": str(hero_s0), "production_native": str(hero_s5)},
                    }
                ],
                world={
                    "collection": "WORLD_main",
                    "blend_path": str(world_w0),
                    "sha256": sha256_file(world_w0),
                    "tier_paths": {"proxy": str(world_w0), "production_native": str(world_w4)},
                },
                render_settings={"engine": "CYCLES", "samples": 2, "allow_cpu_fallback": True},
            )
            build_res = native_scene_blender.build_scene(proj, rev, executable=exe, cache_dir=cache)
            b_rec = build_res["receipt"]
            self.assertEqual(b_rec["frame_range"], [0, 720])
            self.assertEqual(b_rec["unresolved_datapaths"], [])
            self.assertEqual(b_rec["override_rebind_errors"], [])
            self.assertTrue(b_rec["linked_masters"] and all(p.startswith("//") for p in b_rec["linked_masters"]))
            blend_path = Path(build_res["blend_path"])

            # Insert camera keyframes + NLA strip (exercises Blender 5.x slotted Actions)
            nla_script = root / "add_nla.py"
            nla_script.write_text(
                "import bpy, sys\n"
                "bp = sys.argv[sys.argv.index('--') + 1]\n"
                "bpy.ops.wm.open_mainfile(filepath=bp, load_ui=False, use_scripts=False)\n"
                "cam = bpy.context.scene.camera\n"
                "cam.location = (0, -6, 2)\n"
                "cam.keyframe_insert('location', frame=0)\n"
                "cam.location = (2, -6, 2)\n"
                "cam.keyframe_insert('location', frame=24)\n"
                "act = cam.animation_data.action\n"
                "tr = cam.animation_data.nla_tracks.new()\n"
                "tr.name = 'CamTrack'\n"
                "tr.strips.new('CamStrip', 1, act)\n"
                "bpy.ops.wm.save_as_mainfile(filepath=bp, compress=False, relative_remap=True)\n",
                encoding="utf-8",
            )
            blender_runtime.run_managed(
                nla_script,
                [blend_path],
                project_dir=proj,
                job_id="add_nla",
                executable=exe,
                cache_dir=cache,
            )

            # Live swap proxy -> production_native
            swap_res = native_scene_blender.swap_scene_tier(
                proj,
                rev,
                blend_path,
                "production_native",
                executable=exe,
                cache_dir=cache,
            )
            s_rec = swap_res["receipt"]
            self.assertEqual(s_rec["unresolved_datapaths"], [])
            self.assertEqual(s_rec["override_rebind_errors"], [])
            self.assertEqual(s_rec["frame_range"], [0, 720])
            self.assertEqual(len(s_rec["nla_strips"]), 1)
            self.assertTrue(s_rec["linked_masters"] and all(p.startswith("//") for p in s_rec["linked_masters"]))

            inspect_out = root / "inspect.json"
            inspect_script = root / "inspect_blend.py"
            inspect_script.write_text(
                "import bpy, json, sys\n"
                "bp, outp = sys.argv[sys.argv.index('--') + 1:sys.argv.index('--') + 3]\n"
                "bpy.ops.wm.open_mainfile(filepath=bp, load_ui=False, use_scripts=False)\n"
                "heroes = [len(o.data.vertices) for o in bpy.context.scene.objects if o.name.startswith('HeroObj') and o.type == 'MESH']\n"
                "links = [o.name for o in bpy.context.scene.objects if o.name.startswith('LINK_')]\n"
                "libs = [l.filepath for l in bpy.data.libraries]\n"
                "open(outp, 'w').write(json.dumps({'heroes': heroes, 'links': links, 'libs': libs}))\n",
                encoding="utf-8",
            )
            blender_runtime.run_managed(
                inspect_script,
                [blend_path, inspect_out],
                project_dir=proj,
                job_id="inspect_swapped",
                executable=exe,
                cache_dir=cache,
            )
            insp = json.loads(inspect_out.read_text(encoding="utf-8"))
            self.assertEqual(insp["heroes"], [8])
            self.assertEqual(insp["links"], [])
            self.assertTrue(insp["libs"] and all(p.startswith("//") for p in insp["libs"]))

            # Negative control: broken master aborts swap without overwriting .blend
            before_sha = sha256_file(blend_path)
            with self.assertRaises(SubprocessFailureError):
                native_scene_blender.swap_scene_tier(
                    proj,
                    rev,
                    blend_path,
                    "production_native",
                    tier_assets={"hero": {"production_native": str(hero_bad)}},
                    executable=exe,
                    cache_dir=cache,
                )
            self.assertEqual(sha256_file(blend_path), before_sha)

            # Render frames past old MAX_FRAMES=600 ceiling (718..720) at 160x90 Cycles CPU
            render_rev = scene_compiler.compile_scene_revision(
                proj,
                "sh010",
                tier="production_native",
                fps="24000/1001",
                format_spec="160x90",
                frame_range=(0, 720),
                render_settings={"engine": "CYCLES", "samples": 2, "allow_cpu_fallback": True},
            )
            r_res = native_scene_blender.render_scene(
                proj,
                render_rev,
                blend_path,
                frame_range=(718, 720),
                allow_cpu_fallback=True,
                executable=exe,
                cache_dir=cache,
            )
            r_rec = r_res["receipt"]
            self.assertEqual(r_rec["actual_device"], "CPU")
            self.assertTrue(r_rec["warnings"])
            self.assertEqual(r_rec["frames_written"], ["frame_000718.png", "frame_000719.png"])
            fdir = Path(r_res["frames_dir"])
            for fname in r_rec["frames_written"]:
                fpath = fdir / fname
                self.assertEqual(sha256_file(fpath), r_rec["sha256_manifest"][fname])
                with Image.open(fpath) as im:
                    self.assertEqual(im.size, (160, 90))


if __name__ == "__main__":
    unittest.main()
