"""Production resolution, animated decal evidence and native dog facial controls."""
import copy
import tempfile
import unittest
from pathlib import Path
from character_engine import faces, facial_animation as fa
from cinematic_engine.config import production_resolution
from roblox_adapter.creature_motion import face_pose
from roblox_adapter.adapter import story_module as town


class FacialAnimation(unittest.TestCase):
    def test_hd_policy(self):
        self.assertEqual(production_resolution({},'preview'),'1280x720')
        self.assertEqual(production_resolution({},'final'),'1920x1080')
        self.assertEqual(production_resolution({'preview_resolution':'288x512'},'preview'),'288x512')
        self.assertEqual(production_resolution({'preview_resolution':'1080x1920'},'preview'),'1080x1920')
        self.assertEqual(production_resolution({'final_resolution':'3840x2160'},'final'),'3840x2160')
        self.assertEqual(production_resolution({'preview_resolution':'720x720'},'preview'),'720x720')
        with self.assertRaises(ValueError):production_resolution({'preview_resolution':'541x960'},'preview')

    def test_silent_and_speech_motion(self):
        silent=[faces.state_at([],i/30,'neutral',seed='actor',performance=True) for i in range(120)]
        self.assertEqual({s['viseme'] for s in silent},{'rest'})
        self.assertGreater(len({fa.mouth_motion(i/30,'actor',s) for i,s in enumerate(silent)}),2)
        self.assertGreater(len({s['gaze'] for s in silent}),1)
        speech=[faces.state_at([],i/30,'talk',performance=True) for i in range(30)]
        self.assertGreater(len({s['viseme'] for s in speech}),2)
        self.assertEqual(faces.state_at([{'at':0,'viseme':'o'}],.2,'talk',performance=True)['viseme'],'o')

    def test_real_composed_textures_and_receipts(self):
        town()
        from anim import Scene
        scene=Scene(duration=4);scene.actor('worker','ben');data=scene.bake(30)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'bake.json';rows=fa.prepare_native(data,p);r=rows['worker']
            self.assertGreater(r['mouth_pixel_states'],2);self.assertGreater(r['eye_pixel_states'],2)
            self.assertEqual(len(r['frames']),120)
            self.assertEqual(len(fa.validate_native(data,p)['worker']),len(r['images']))
            receipt={'facial_animation':{'worker':{'frames':[[i,k] for i,k in enumerate(r['frames'])],'loaded':sorted(r['images']),'images':{k:v['sha256'] for k,v in r['images'].items()}}}}
            fa.verify_render(data,receipt)
            broken=copy.deepcopy(receipt);broken['facial_animation']['worker']['frames'].pop()
            with self.assertRaises(ValueError):fa.verify_render(data,broken)
            (p.parent/next(iter(r['images'].values()))['file']).write_bytes(b'corrupt')
            with self.assertRaises(ValueError):fa.validate_native(data,p)

    def test_dog_face_clock_and_bark(self):
        samples=[face_pose(i/30,'dog') for i in range(150)]
        self.assertGreater(max(s['jaw'] for s in samples)-min(s['jaw'] for s in samples),10)
        self.assertLess(min(s['openness'] for s in samples),.5)
        self.assertGreater(len({s['tongue'] for s in samples}),10)
        track={'action':'bark','at':0,'until':1,'fade_in':0,'fade_out':0,'weight':1,'cycles':1}
        self.assertGreater(face_pose(.25,'dog',[track])['jaw'],face_pose(.25,'dog')['jaw'])
        self.assertEqual(samples[60:90],[face_pose(2+i/30,'dog') for i in range(30)])
        town();from anim import Scene
        sc=Scene(duration=2);sc.props=[{'kind':'turkey','style':'dog','name':'dog'}];sc.timeline_offset=2
        self.assertEqual(sc.bake(30)['props'][0]['dog_face'],samples[60:120])

_ADAPTER_SNAP = None


def setUpModule():
    global _ADAPTER_SNAP
    from production_engine.inventory import ADAPTER_REGISTRY
    from roblox_adapter import register_adapter
    _ADAPTER_SNAP = ADAPTER_REGISTRY.snapshot()
    register_adapter(ADAPTER_REGISTRY)


def tearDownModule():
    if _ADAPTER_SNAP is not None:
        from production_engine.inventory import ADAPTER_REGISTRY
        ADAPTER_REGISTRY.restore(_ADAPTER_SNAP)

if __name__=='__main__':unittest.main()
