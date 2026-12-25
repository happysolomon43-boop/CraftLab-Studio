"""Frozen-archive regression diagnostics; no production approval side effects."""
import argparse,hashlib,json,os,signal,subprocess,sys,tempfile,time,zipfile
from pathlib import Path
from reference_engine.common import digest,write,ROOT

def need(ok,msg):
    if not ok:raise ValueError(msg)

def inspect_archive(path):
    with zipfile.ZipFile(path) as z:
        items=z.infolist();names=[i.filename for i in items]
        need(len(names)==len(set(names)) and z.testzip() is None,'Archive integrity failure')
        for i in items:
            q=Path(i.filename);need(not q.is_absolute() and '..' not in q.parts and '\\' not in i.filename and (i.external_attr>>16)&0o170000!=0o120000,'Unsafe archive member')
        matches=[n[:-len('production_studio.py')] for n in names if n.endswith('/production_studio.py') and n.count('/')==1]
        need(len(matches)==1,'Expected one Studio root')
        prefix=matches[0];need(all(n.startswith(prefix) for n in names),'Mixed archive roots')
        suites=sorted({n[len(prefix):].split('/')[0] for n in names if n.startswith(prefix+'tests_') and Path(n).name.startswith('test') and n.endswith('.py')})
        need(suites,'No regression suites found')
    return prefix,suites

def run(archive,output,suites=None,timeout=1800):
    archive=Path(archive).resolve(strict=True);output=Path(output).resolve()
    before=digest(archive);prefix,all_suites=inspect_archive(archive)
    chosen=all_suites if not suites else list(suites)
    need(len(chosen)==len(set(chosen)) and set(chosen)<=set(all_suites),'Unknown or repeated regression suite')
    need(type(timeout) is int and 1<=timeout<=86400,'Suite timeout outside budget')
    need(not output.exists(),'Choose a fresh regression output directory');output.mkdir(parents=True)
    results=[];runtime={'python':sys.version.split()[0],'executable':str(Path(sys.executable).resolve()),'executable_sha256':digest(Path(sys.executable).resolve())}
    import shutil
    runtime['ffmpeg']=shutil.which('ffmpeg');runtime['ffprobe']=shutil.which('ffprobe')
    try:
        import settings
        from blender_runtime import executable_identity
        exe=settings.blender_exe(required=False)
        runtime['blender']=executable_identity(exe) if exe else None
    except (OSError,ValueError):runtime['blender']=None
    def report():
        passed=all(r['status']=='passed' and not r['skipped'] for r in results) and len(results)==len(all_suites) and set(chosen)==set(all_suites)
        state={'schema':'studio-frozen-regression/v1','archive_sha256':before,'archive_bytes':archive.stat().st_size,'runtime':runtime,
               'discovered_suites':all_suites,'selected_suites':chosen,'results':results,'complete':len(results)==len(chosen),
               'all_suites_passed_without_skips':passed,'production_approved':False}
        write(output/'report.json',state);return state
    for suite in chosen:
        start=time.monotonic();log=output/(suite+'.log')
        with tempfile.TemporaryDirectory(prefix='studio-frozen-suite-') as tmp:
            # Each suite gets its own original asset registries and project files.
            with zipfile.ZipFile(archive) as z:z.extractall(tmp)
            tree=Path(tmp)/prefix
            child_env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'}
            if runtime.get('blender'):child_env['BLENDER']=runtime['blender']['executable']
            with log.open('wb') as f:
                cmd=[sys.executable,'-m','unittest','discover','-s',suite,'-p','test*.py','-v']
                proc=subprocess.Popen(cmd,cwd=tree,env=child_env,stdout=f,stderr=subprocess.STDOUT,start_new_session=os.name=='posix')
                timed=False
                try:rc=proc.wait(timeout=timeout)
                except BaseException as exc:
                    timed=isinstance(exc,subprocess.TimeoutExpired)
                    if os.name=='posix':os.killpg(proc.pid,signal.SIGTERM)
                    else:proc.terminate()
                    try:proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        if os.name=='posix':os.killpg(proc.pid,signal.SIGKILL)
                        else:proc.kill()
                        proc.wait()
                    rc=proc.returncode
                    if not timed:raise
            import re
            text=log.read_text(errors='replace');totals=re.findall(r'^Ran (\d+) tests? in ',text,re.M)
            count=int(totals[-1]) if totals else None
            footer=re.search(r'^(OK|FAILED)(?: \(([^)]*)\))?$',text,re.M)
            skipped=0
            if footer and footer.group(2):
                v=re.search(r'skipped=(\d+)',footer.group(2));skipped=int(v.group(1)) if v else 0
            status='timed_out' if timed else ('passed' if rc==0 and count and footer and footer.group(1)=='OK' else 'failed')
            # Compare every archived source/document byte with its frozen input.
            # Tests may create/modify registries, fixtures and projects; never code.
            changed=[]
            with zipfile.ZipFile(archive) as z:
                for i in z.infolist():
                    if i.is_dir() or Path(i.filename).suffix not in ('.py','.md'):continue
                    file=Path(tmp)/i.filename
                    if not file.is_file() or hashlib.sha256(file.read_bytes()).digest()!=hashlib.sha256(z.read(i)).digest():changed.append(i.filename)
            if changed:status='source_changed'
            results.append({'suite':suite,'status':status,'exit_code':rc,'test_count':count,'skipped':skipped,'duration_seconds':round(time.monotonic()-start,3),'log':log.name,'log_sha256':digest(log),'source_changes':changed})
        need(digest(archive)==before,'Frozen archive changed during testing');report()
    return report()

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('archive');p.add_argument('output');p.add_argument('--suite',action='append');p.add_argument('--timeout',type=int,default=1800)
    a=p.parse_args(argv);r=run(a.archive,a.output,a.suite,a.timeout);print(json.dumps(r,indent=2))
    return 0 if r['complete'] and all(x['status']=='passed' and not x['skipped'] for x in r['results']) else 1
