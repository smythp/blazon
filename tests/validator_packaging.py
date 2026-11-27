"""Offline artifact qualification in private disposable build/install trees.

Run: python3 -B -m tests.validator_packaging --output /absolute/evidence.json
This validates packaging and installed execution of the Phase 3 primary.
All subprocesses are bounded. Missing local build/venv/pip tools are setup errors.
"""
import argparse
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

ROOT=Path(__file__).resolve().parents[1]
RECORDS=[]
ROLLBACK_COMMIT='c04eaacf7689b46a893832e8c1c08f5383b81488'
ROLLBACK_TREE='a6336de9a8d695f90749da3df81180630d069c84'
ROLLBACK_HASHES={
    'pyproject.toml':'027e67c14c52f8f9b2de069ce168adbabc42d3d547a1655a703173f0670d2df7',
    'README.md':'62733097e43bc90941a34300c57dfd339e239dbb14e5fa8e62d90bcb0b2b53dc',
    'blazon/structure.py':'0cf0e15b861ebff1b5c2ea356a9a253f555b8514c04b1cc56307f3f684340d5f',
    'blazon/protocol.py':'0da0088a94d4176444ad0c4f9643bc05fd079c43a0ec252e71e96b3d045206a0',
}


def require(condition,label):
    if not condition:raise AssertionError(label)


# Deliberately bounded to these two existing scripts. These are structural
# fixtures, never shell commands to execute. A changed form requires review.
LAUNCHER_ASSIGNMENTS={
    'qud':'BLAZON=${BLAZON_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}',
    'mm7':'BLAZON=${BLAZON_REPO:-$(cd "$(dirname "$(realpath -- "${BASH_SOURCE[0]}")")/../.." && pwd)}',
}
LAUNCHER_RUNTIME={
    'qud':'''ensure_runtime() {
  local pids
  pids=$(pids_of blazon.runtime "$RUNTIME_SOCK" || true)
  if [ -n "$pids" ]; then
    if listening "$RUNTIME_SOCK"; then return; fi
    echo "Qud runtime process exists but $RUNTIME_SOCK is not listening; refusing to start a duplicate (pids $(join_pids "$pids"))" >&2
    return 1
  fi
  rm -f "$RUNTIME_SOCK"
  local sha; sha=$(git -C "$BLAZON" rev-parse --short HEAD)
  launch_detached "$BLAZON" "$LOGDIR/runtime.log" \\
    python3 -m blazon.runtime "$RUNTIME_SOCK" "$SPEAKER_SOCK" \\
      --target qud-mod --game qud --build-id "blazon/0.0.1+$sha"
  echo "runtime started on $sha"
}''',
    'mm7':'''ensure_runtime() {
  if [ -n "$(pid_of blazon.runtime || true)" ] && listening "$RUNTIME_SOCK"; then return; fi
  rm -f "$RUNTIME_SOCK"
  local sha; sha=$(git -C "$BLAZON" rev-parse --short HEAD)
  ( cd "$BLAZON" && setsid -f nohup python3 -m blazon.runtime "$RUNTIME_SOCK" "$SPEAKER_SOCK" \\
      --target openenroth-mm7 --game mm7 --build-id "blazon/0.0.1+$sha" > "$LOGDIR/runtime.log" 2>&1 < /dev/null )
  echo "runtime started on $sha"
}''',
}
QUD_DETACHED='''launch_detached() {
  local directory="$1" logfile="$2"
  shift 2
  (
    exec 9>&-
    cd "$directory"
    setsid -f nohup "$@" > "$logfile" 2>&1 < /dev/null
  )
}'''


def launcher_source(kind):
    path=ROOT/('tools/qud/run.sh' if kind=='qud' else 'tools/openenroth/mm7')
    return path,path.read_text()


def resolve_launcher_checkout(kind,source,script_path,env,caller_cwd):
    """Validate actual forms, then resolve only their declared path expressions.

    No shell is evaluated. Comments cannot satisfy a check. We reject changed
    runtime/helper bodies rather than pretending to interpret arbitrary shell.
    """
    active='\n'.join(line for line in source.splitlines() if not line.lstrip().startswith('#'))
    commands=[line for line in active.splitlines() if line.strip()]
    assignments=re.findall(r'(?m)^BLAZON=.*$',active)
    require(assignments==[LAUNCHER_ASSIGNMENTS[kind]] and
            commands[:2]==['set -euo pipefail',LAUNCHER_ASSIGNMENTS[kind]] and
            len(re.findall(r'(?<![\w])BLAZON\+?=',active))==1,'LAUNCHER_ASSIGNMENT:'+kind)
    def body(name):
        matches=re.findall(r'(?ms)^'+name+r'\(\) \{\n.*?^\}',active)
        require(len(matches)==1,'LAUNCHER_FUNCTION:'+kind+':'+name)
        return matches[0]
    require(body('ensure_runtime')==LAUNCHER_RUNTIME[kind],'LAUNCHER_RUNTIME_FORM:'+kind)
    if kind=='qud':
        require(body('launch_detached')==QUD_DETACHED,'LAUNCHER_DETACHED_FORM:qud')
    selected=env.get('BLAZON_REPO')
    if not selected:
        script=Path(caller_cwd)/script_path
        if kind=='mm7':script=script.resolve()
        selected=script.parent/'../..'
    selected=Path(selected)
    if not selected.is_absolute():selected=Path(caller_cwd)/selected
    return selected.resolve()


def launcher_controls():
    rows=[]
    for kind in ('qud','mm7'):
        path,source=launcher_source(kind)
        context={'HOME':'/tmp/validator-home','BLAZON_REPO':'/tmp/validator checkout'}
        def resolve(text,env=context):
            return resolve_launcher_checkout(kind,text,path,env,ROOT)
        require(resolve(source)==Path('/tmp/validator checkout'),'LAUNCHER_OVERRIDE:'+kind)
        fallback=ROOT
        for override in (None,''):
            env=dict(context);env.pop('BLAZON_REPO')
            if override is not None:env['BLAZON_REPO']=override
            require(resolve(source,env)==fallback,'LAUNCHER_FALLBACK:'+kind)
        require(resolve(source,dict(context,BLAZON_REPO='relative-checkout'))==ROOT/'relative-checkout',
                'LAUNCHER_RELATIVE_OVERRIDE:'+kind)
        positives=4
        if kind=='mm7':
            with tempfile.TemporaryDirectory(prefix='validator-launcher-') as directory:
                link=Path(directory)/'mm7'
                link.symlink_to(path)
                require(resolve_launcher_checkout(kind,source,link,{},directory)==ROOT,
                        'LAUNCHER_SYMLINK_FALLBACK:'+kind)
            positives+=1
        rows.append({'launcher':kind,'positive_resolutions':positives,'result':'pass'})
        assignment=LAUNCHER_ASSIGNMENTS[kind]
        mutations=[
            ('comment_only',source.replace(assignment,'# '+assignment),'LAUNCHER_ASSIGNMENT:'+kind),
            ('fake_assignment',source.replace(assignment,'# '+assignment+'\nBLAZON=/definitely-wrong'),'LAUNCHER_ASSIGNMENT:'+kind),
            ('later_override',source+'\nBLAZON=/definitely-wrong\n','LAUNCHER_ASSIGNMENT:'+kind),
            ('conditional_assignment',source.replace(assignment,'if false; then\n'+assignment+'\nfi'),'LAUNCHER_ASSIGNMENT:'+kind),
            ('comment_only_runtime',source.replace(LAUNCHER_RUNTIME[kind],
                '\n'.join('# '+line for line in LAUNCHER_RUNTIME[kind].splitlines())), 'LAUNCHER_FUNCTION:'+kind+':ensure_runtime'),
            ('wrong_runtime_command',source.replace('python3 -m blazon.runtime','python3 -m wrong.runtime'),'LAUNCHER_RUNTIME_FORM:'+kind),
            ('wrong_runtime_directory',source.replace(LAUNCHER_RUNTIME[kind],
                LAUNCHER_RUNTIME[kind].replace('"$BLAZON"','"/definitely-wrong"')),'LAUNCHER_RUNTIME_FORM:'+kind),
        ]
        if kind=='qud':
            mutations.append(('wrong_detached_directory',source.replace('cd "$directory"','cd /definitely-wrong'),
                              'LAUNCHER_DETACHED_FORM:qud'))
        for name,changed,marker in mutations:
            try:resolve(changed)
            except AssertionError as exc:
                require(str(exc)==marker,'WRONG_LAUNCHER_CONTROL_ASSERTION:'+name)
                rows.append({'launcher':kind,'control':name,'assertion':marker,'detected':True})
            else:raise AssertionError('SURVIVING_LAUNCHER_CONTROL:'+kind+':'+name)
    return rows


def run(command,cwd,env,expected=0,summary=None,timeout=180):
    p=subprocess.run([str(x) for x in command],cwd=cwd,env=env,text=True,capture_output=True,timeout=timeout)
    out=p.stdout+p.stderr
    record={'command':[str(x) for x in command],'cwd':str(cwd),'exit':p.returncode,
            'output':out if len(out)<3000 else out[-3000:]}
    RECORDS.append(record)
    require(p.returncode==expected,'COMMAND_EXIT:'+str(command)+': '+out[-2000:])
    return p


def wheel_sources(path):
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        forbidden=[n for n in names if n.startswith('blazon_source_validator/') and
                   ('/tests/' in n or n.endswith(('pyproject.toml','MANIFEST.in')))]
        require(not forbidden,'WHEEL_EXCLUDES_TESTS_AND_BUILD_FILES')
        return {n:z.read(n) for n in names if n.startswith('blazon_source_validator/')}


def environment(root):
    env=dict(os.environ)
    env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    env.update(PYTHONDONTWRITEBYTECODE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',
               PIP_CACHE_DIR=str(root/'pip-cache'),XDG_CACHE_HOME=str(root/'cache'),TMPDIR=str(root/'tmp'))
    (root/'tmp').mkdir()
    return env


def make_venv(root,env,site=False):
    command=[sys.executable,'-B','-m','venv']
    if site:command.append('--system-site-packages')
    run(command+[str(root)],root.parent,env)
    return root/'bin/python'


def copy_package(destination):
    shutil.copytree(ROOT/'blazon_source_validator',destination,
                    ignore=shutil.ignore_patterns('__pycache__','*.egg-info','build','dist'))


def build_project(source,out,env,wheel_only=False):
    """Build offline, using build when installed or setuptools' backend directly.

    Calling the backend directly lets the CPython 3.11 floor
    qualify artifacts without downloading the optional ``build`` frontend.
    """
    out.mkdir(parents=True,exist_ok=True)
    if importlib.util.find_spec('build') is not None:
        command=[sys.executable,'-B','-m','build','--no-isolation']
        if wheel_only:command.append('--wheel')
        run(command+['--outdir',out,source],out.parent,env)
        return
    require(importlib.util.find_spec('setuptools') is not None,'SETUP: missing local setuptools')
    calls="b.build_wheel(out)" if wheel_only else "(b.build_sdist(out), b.build_wheel(out))"
    code=("import setuptools.build_meta as b\n"
          "out="+repr(str(out))+"\n"
          "print("+calls+")\n")
    run([sys.executable,'-B','-c',code],source,env)


def qualify(work):
    env=environment(work)
    RECORDS.append({'launcher_controls':launcher_controls()})
    for name in ('setuptools',):
        require(importlib.util.find_spec(name) is not None,'SETUP: missing local '+name)
    source=work/'source';source.mkdir()
    copy_package(source/'blazon_source_validator')
    shutil.copytree(ROOT/'blazon',source/'blazon',ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy2(ROOT/'pyproject.toml',source/'pyproject.toml')
    shutil.copy2(ROOT/'README.md',source/'README.md')
    standalone=work/'standalone';bundled=work/'bundled';rebuilt=work/'rebuilt'
    build_project(source/'blazon_source_validator',standalone,env)
    build_project(source,bundled,env,wheel_only=True)
    sw=list(standalone.glob('*.whl'));bw=list(bundled.glob('*.whl'));sd=list(standalone.glob('*.tar.gz'))
    require(len(sw)==len(bw)==len(sd)==1,'ARTIFACT_COUNTS')
    a=wheel_sources(sw[0]);b=wheel_sources(bw[0]);require(a==b,'STANDALONE_BUNDLED_BYTES_IDENTICAL')
    require(set(a)=={'blazon_source_validator/'+p.name for p in (ROOT/'blazon_source_validator').glob('*.py')},'MODULE_INVENTORY')
    with zipfile.ZipFile(sw[0]) as z:
        require(not any(n.startswith('blazon/') for n in z.namelist()),'STANDALONE_HAS_NO_BLAZON')
    with zipfile.ZipFile(bw[0]) as z:
        for pattern in ('maps/*/*.json','fixtures/*.json'):
            for p in (ROOT/'blazon').glob(pattern):
                require(z.read('blazon/'+str(p.relative_to(ROOT/'blazon')))==p.read_bytes(),'BLAZON_DATA_PRESERVED')
    extracted=work/'extracted';extracted.mkdir()
    with tarfile.open(sd[0]) as tar:
        for member in tar.getmembers():
            require(not member.name.startswith('/') and '..' not in Path(member.name).parts and not member.issym() and not member.islnk(),'SAFE_SDIST_MEMBERS')
        tar.extractall(extracted)
    roots=list(extracted.iterdir());require(len(roots)==1,'SDIST_ONE_ROOT');archive=roots[0]
    assets=[p.relative_to(ROOT/'blazon_source_validator') for p in (ROOT/'blazon_source_validator/tests').rglob('*')
            if p.is_file() and '__pycache__' not in p.parts]
    for p in assets:require((archive/p).read_bytes()==(ROOT/'blazon_source_validator'/p).read_bytes(),'SDIST_ASSET:'+str(p))
    build_project(archive,rebuilt,env,wheel_only=True)
    rw=list(rebuilt.glob('*.whl'));require(len(rw)==1 and wheel_sources(rw[0])==a,'REBUILT_SDIST_BYTES')
    single_py=make_venv(work/'standalone-env',env)
    bundle_py=make_venv(work/'bundled-env',env)
    run([single_py,'-B','-m','pip','install','--no-index','--no-deps','--no-compile',rw[0]],work,env)
    run([bundle_py,'-B','-m','pip','install','--no-index','--no-deps','--no-compile',bw[0]],work,env)
    origin_code="""import json,pathlib,sys,importlib.metadata as m
import blazon_source_validator as v
assert pathlib.Path(v.__file__).resolve().is_relative_to(pathlib.Path(sys.prefix).resolve()), 'INSTALLED_ORIGIN'
assert not any(k == 'blazon' or k.startswith('blazon.') for k in sys.modules), 'STANDALONE_IMPORT_INDEPENDENCE'
print(json.dumps({'module':v.__file__,'prefix':sys.prefix,'distributions':[d.metadata['Name'] for d in m.distributions()]}))
"""
    for py in (single_py,bundle_py):
        result=run([py,'-B','-c',origin_code],work,env)
        report=json.loads(result.stdout)
        require(('blazon-source-validator' in report['distributions'])==(py==single_py),'NO_COINSTALL')
    # The root artifact's store reaches its bundled validator with no separate
    # validator distribution installed and nothing from the checkout on sys.path.
    adopted_code="""import json,pathlib,sys
import blazon.structure as structure, blazon_source_validator as v
prefix=pathlib.Path(sys.prefix).resolve()
assert pathlib.Path(structure.__file__).resolve().is_relative_to(prefix), 'BUNDLED_ROOT_ORIGIN'
assert pathlib.Path(v.__file__).resolve().is_relative_to(prefix), 'BUNDLED_VALIDATOR_ORIGIN'
assert structure.validate_transaction_envelope is v.validate_transaction_envelope, 'BUNDLED_ROOT_USES_VALIDATOR'
print(json.dumps({'structure':structure.__file__,'validator':v.__file__}))
"""
    run([bundle_py,'-B','-c',adopted_code],work,env)
    # Extracted-sdist route: relative test imports + installed module, no sys.path changes.
    run([single_py,'-B','-c',origin_code],archive,env)
    run([single_py,'-B','-m','tests.selfcheck'],archive,env)
    run([single_py,'-B','-m','unittest','discover','-s','tests','-t','.'],archive,env)
    run([single_py,'-B','-m','tests.run_mutations','--negative-controls'],archive,env)
    run([single_py,'-B','-m','tests.run_mutations'],archive,env,timeout=600)
    # Missing definitions cannot silently turn validation off.
    origin=json.loads(run([single_py,'-B','-c',origin_code],work,env).stdout)['module']
    protocol=Path(origin).with_name('protocol.py');hidden=protocol.with_suffix('.absent')
    protocol.rename(hidden)
    try:
        p=run([single_py,'-B','-c','import blazon_source_validator'],work,env,expected=1)
        require('ModuleNotFoundError' in p.stderr and 'protocol' in p.stderr,'MISSING_DEFINITIONS_FAIL_IMPORT')
    finally:hidden.rename(protocol)
    # Two isolated checkout copies, no standalone installation in this venv.
    local_py=make_venv(work/'checkout-env',env)
    source_code="""import pathlib,sys,json
import blazon_source_validator as v
assert pathlib.Path(v.__file__).resolve().is_relative_to(pathlib.Path.cwd()), 'CHECKOUT_ORIGIN'
print(json.dumps({'module':v.__file__,'cwd':str(pathlib.Path.cwd()),'python':sys.executable}))
"""
    for name in ('checkout-a','checkout-b'):
        checkout=work/name;checkout.mkdir();copy_package(checkout/'blazon_source_validator')
        run([local_py,'-B','-c',source_code],checkout,env)
        # Resolve from validated actual assignment/helper/runtime bodies. Execute
        # only an import probe at that derived cwd, never either launcher.
        for kind in ('qud','mm7'):
            script,launch=launcher_source(kind)
            launcher_env=dict(env,BLAZON_REPO=str(checkout),PATH=str(local_py.parent)+os.pathsep+env['PATH'])
            selected=resolve_launcher_checkout(kind,launch,script,launcher_env,work)
            RECORDS.append({'launcher':kind,'script':str(script),'source_sha256':hashlib.sha256(launch.encode()).hexdigest(),
                            'resolved_checkout':str(selected),'proof':'validated structural resolution; no launcher execution'})
            run(['python3','-B','-c',source_code],selected,launcher_env)
    # A root distribution may also be visible at site-packages. There is still
    # no separately installed standalone validator and no editable install.
    run([local_py,'-B','-m','pip','install','--no-index','--no-deps','--no-compile',bw[0]],work,env)
    for name in ('checkout-a','checkout-b'):
        run([local_py,'-B','-c',source_code],work/name,env)
    RECORDS.append({'artifact_inventory':{name:hashlib.sha256(data).hexdigest() for name,data in a.items()},
                    'sdist_test_assets':len(assets),'standalone_and_bundled_bytes_equal':True,
                    'qualification':'standalone and bundled packaging and conformance with the adopted store'})
    commit = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', ROLLBACK_COMMIT + '^{commit}'],
                            cwd=ROOT, env=dict(env, LC_ALL='C'), stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, timeout=30)
    if commit.returncode == 1 or (commit.returncode == 128 and
                                  commit.stderr.startswith(b'fatal: not a git repository (')):
        message = f"SKIP rollback check: commit {ROLLBACK_COMMIT} is absent"
        RECORDS.append({'rollback_commit': ROLLBACK_COMMIT, 'status': 'skipped', 'reason': message})
        print(message, flush=True)
        return
    commit.check_returncode()
    # The entire historical package and metadata come from one immutable commit.
    # Never mix current modules with old structure/protocol or consult HEAD here.
    rollback=work/'rollback';rollback.mkdir()
    tree=run(['git','rev-parse',ROLLBACK_COMMIT+':blazon'],ROOT,env).stdout.strip()
    require(tree==ROLLBACK_TREE,'ROLLBACK_SOURCE_TREE')
    archive_bytes=subprocess.run(['git','archive',ROLLBACK_COMMIT,'blazon','pyproject.toml','README.md'],
        cwd=ROOT,capture_output=True,check=True,timeout=30).stdout
    with tarfile.open(fileobj=io.BytesIO(archive_bytes)) as tar:
        for member in tar.getmembers():
            require(not member.name.startswith('/') and '..' not in Path(member.name).parts
                    and (member.isfile() or member.isdir()),'SAFE_ROLLBACK_MEMBERS')
        tar.extractall(rollback)
    hashes={str(p.relative_to(rollback)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in rollback.rglob('*') if p.is_file()}
    for name,digest in ROLLBACK_HASHES.items():
        require(hashes.get(name)==digest,'ROLLBACK_SOURCE_HASH:'+name)
    RECORDS.append({'rollback_commit':ROLLBACK_COMMIT,'blazon_tree':tree,'source_sha256':hashes})
    metadata=tomllib.loads((rollback/'pyproject.toml').read_text())
    require(metadata['tool']['setuptools']['packages']==['blazon'],'ROLLBACK_ROOT_METADATA')
    require(metadata['project']['name']=='blazon' and metadata['project']['version']=='0.0.1'
            and metadata['tool']['setuptools']['package-data']=={'blazon':['maps/*/*.json','fixtures/*.json']},
            'ROLLBACK_EXPECTED_METADATA')
    rollback_code="""import sys,json
from blazon.structure import EvidenceStore,EvidenceError
from blazon.protocol import SCHEMA
s=EvidenceStore()
try:s.apply({'type':'transaction','schema':SCHEMA,'source_run':'r'})
except EvidenceError as e:assert str(e)=='transaction_id must be a nonempty string'
else:raise AssertionError('LEGACY_ROLLBACK')
assert not any(n=='blazon_source_validator' or n.startswith('blazon_source_validator.') for n in sys.modules), 'UNEXPECTED_VALIDATOR_IMPORT'
print(json.dumps({'legacy':True,'validator_imported':False}))
"""
    # A distinct installed standalone may remain visible while old code works.
    run([single_py,'-B','-c',rollback_code],rollback,env)
    old_artifacts=work/'previous-wheel'
    build_project(rollback,old_artifacts,env,wheel_only=True)
    old=list(old_artifacts.glob('*.whl'));require(len(old)==1,'ROLLBACK_ARTIFACT_COUNT')
    run([bundle_py,'-B','-m','pip','install','--no-index','--no-deps','--no-compile','--force-reinstall',old[0]],work,env)
    run([bundle_py,'-B','-c',rollback_code],work,env)
    run([bundle_py,'-B','-c',
         'import importlib.util; assert importlib.util.find_spec("blazon_source_validator") is None; print("previous root wheel has no validator module")'],work,env)



def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path)
    parser.add_argument('--launcher-controls',action='store_true');args=parser.parse_args()
    if args.launcher_controls:
        print(json.dumps({'python':sys.version.split()[0],'launcher_controls':launcher_controls()},indent=2));return 0
    if args.output is None:parser.error('--output is required for artifact qualification')
    try:
        with tempfile.TemporaryDirectory(prefix='validator-pack-',dir='/tmp') as directory:qualify(Path(directory))
    except Exception as exc:
        RECORDS.append({'setup_or_assertion_failure':type(exc).__name__+': '+str(exc)})
        args.output.write_text(json.dumps(RECORDS,indent=2)+'\n')
        print('PACKAGING FAILED: '+str(exc),file=sys.stderr);return 1
    args.output.write_text(json.dumps(RECORDS,indent=2)+'\n')
    print(json.dumps({'commands':sum('command' in r for r in RECORDS),'result':'pass','evidence':str(args.output)}))
    return 0


if __name__=='__main__':raise SystemExit(main())
