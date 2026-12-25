"""First-party operational documentation consistency; no native approval is asserted."""
import json,re,sys,subprocess,unittest,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def docs():
    for p in sorted(ROOT.rglob('*.md')):
        parts=p.relative_to(ROOT).parts
        if parts[0] in ('vendor','assets','LICENSES') or set(parts)&{'licenses','provenance','viewer'} or p.name=='THIRD_PARTY_NOTICES.md':continue
        yield p

class DocumentationTests(unittest.TestCase):
    def test_local_links(self):
        for p in docs():
            for dest in re.findall(r'\]\(([^)]+)\)',p.read_text()):
                dest=dest.split('#')[0]
                if dest and not dest.startswith(('http:','https:','mailto:')):
                    with self.subTest(document=str(p.relative_to(ROOT)),link=dest):self.assertTrue((p.parent/dest).exists())
    def test_retired_production_instructions_absent(self):
        rx=re.compile(r'(?i)\bworkshop\.py\b|\bprotocol_state/|\bG(?:0|[6-9]|1[0-4])\b|\btools direct[^`\n]*--apply\b|\bproduction_studio\.py\s+(?:progressive|coordinate|kernel|approve|render|run)\b')
        for p in docs():
            with self.subTest(document=str(p.relative_to(ROOT))):self.assertIsNone(rx.search(p.read_text()))
    def test_root_agent_instructions(self):
        self.assertEqual((ROOT/'AGENTS.md').read_bytes(),(ROOT/'CLAUDE.md').read_bytes())
        text=(ROOT/'AGENTS.md').read_text();positions=[text.index('**'+x+'**') for x in ('Understand','Previsualize','Engineer','Manufacture','Integrate','Realize','Elevate','Accept')];self.assertEqual(positions,sorted(positions))
    def test_distributed_skills_identical(self):
        groups=[{p.parent.name:p.read_bytes() for p in (ROOT/d/'skills').glob('*/SKILL.md')} for d in ('.agent','.agents','.claude')];self.assertEqual(groups[0],groups[1]);self.assertEqual(groups[0],groups[2]);self.assertEqual(len(groups[0]),10)
        for name,raw in groups[0].items():
            with self.subTest(skill=name):self.assertIn(b'STUDIO_PROGRESSIVE_WORKFLOW.md',raw);self.assertIn(b'AGENTS.md',raw)
    def test_showrunner_resident_craft_discipline(self):
        protocol=(ROOT/'Showrunner_Protocol.md').read_text()
        self.assertEqual([int(n) for n in re.findall(r'^- \*\*K(\d+) ',protocol,re.M)],list(range(1,18)))
        for tag in ('`[S]`','`[C]`','`[V]`','Decision Record','Mandatory reading and attention schedule','Mandatory rereading triggers','Heartbeat','context compaction','read receipt','Readiness checkpoint (not a ninth gate)'):
            self.assertIn(tag,protocol)
        for i,name in enumerate(('Understand','Previsualize','Engineer','Manufacture','Integrate','Realize','Elevate','Accept'),1):
            self.assertIn(f'### 6.{i} · {name}',protocol)
        schedule=protocol.split('### 0.4 ·',1)[1].split('### 0.5 ·',1)[0]
        for name in re.findall(r'`([^`]+\.md)`',schedule):
            with self.subTest(manual=name): self.assertTrue((ROOT/name).is_file())
        self.assertIn('360×640',protocol.split('## 14 ·',1)[1].split('## 15 ·',1)[0])
        terminal=protocol.split('## 17 ·',1)[1]
        self.assertEqual([int(n) for n in re.findall(r'^(\d+)\. ',terminal,re.M)],list(range(1,21)))
        for term in ('capability plan','capabilities report','M0–M5','M6/M7','review-final','release PROJECT --generation N','all eight gates'):
            self.assertIn(term,terminal)
        for name in ('AGENTS.md','CLAUDE.md','STUDIO_PROGRESSIVE_WORKFLOW.md'):
            text=(ROOT/name).read_text()
            self.assertIn('reading' if name=='STUDIO_PROGRESSIVE_WORKFLOW.md' else 'loading schedule',text)
            self.assertIn('§17',text)
    def test_showrunner_boot_command_reachability(self):
        def help_for(*args):
            result=subprocess.run([sys.executable,*args,'--help'],cwd=ROOT,capture_output=True,text=True,check=True)
            self.assertIn('usage:',result.stdout)
            return result.stdout
        for args in (('setup_check.py',),('production_studio.py','doctor'),('production_studio.py','smoke'),('production_studio.py','inventory'),('production_studio.py','tools','tool-catalog'),('production_studio.py','tools','starter-catalog'),('production_studio.py','capabilities','catalog'),('production_studio.py','visual','external-sources'),('production_studio.py','blender-source'),('cinematic.py','doctor'),('cinematic.py','smoke'),('character_studio.py','face-list'),('character_studio.py','smoke'),('motion_studio.py','list'),('motion_studio.py','smoke'),('physics_studio.py','smoke'),('production_studio.py','visual','smoke'),('dependency_lock.py',),('setup_studio_drive.py',)):
            with self.subTest(command=args): help_for(*args)
    def test_complete_atlas(self):
        from visual_asset_engine.construction.techniques import CATALOG
        t=(ROOT/'visual_asset_engine/construction/knowledge/handbook/TECHNIQUE_ATLAS.md').read_text();ids=re.findall(r'^### `([^`]+)`',t,re.M);self.assertEqual(len(ids),104);self.assertEqual(set(ids),set(CATALOG))
    def test_example_design(self):
        from production_engine import progressive_design as D
        from director_engine.creative.requirements import revision
        p=ROOT/'examples/production_design';design=json.loads((p/'design.json').read_text());source=json.loads((p/'source_contract_example.json').read_text());D.validate_design(design,source)
        for s in design['subjects']:self.assertEqual(s['revision'],revision(s['kind'],s['asset'])['revision'])
    def test_current_controller_help(self):
        r=subprocess.run([sys.executable,str(ROOT/'production_studio.py'),'--help'],cwd=ROOT,capture_output=True,text=True,check=True)
        names=set(re.search(r'\{([^}]+)\}',r.stdout).group(1).split(','));self.assertTrue({'capabilities','source','init','previsualize','enroll-craft','advance','publish','preview','candidate','critique','final','review-final','release'}<=names);self.assertFalse({'approve','coordinate','progressive','kernel','render'}&names)
    def test_handbook_authority_and_specs(self):
        from visual_asset_engine.construction import specification
        for d in ('assembly','gallery'):
            p=ROOT/'examples/construction'/d;s=json.loads((p/'specification.json').read_text());self.assertEqual(s['schema'],'studio-construction-spec/v1');specification.validate(p,s)
        for p in (ROOT/'visual_asset_engine/construction/knowledge/handbook').glob('*.md'):
            with self.subTest(handbook=p.name):self.assertIn('Production Workflow',p.read_text())
