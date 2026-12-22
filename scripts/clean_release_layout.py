"""Make a new release layout. Never edit or remove original files."""
import argparse,csv,hashlib,io,json,shutil
from pathlib import Path
def digest(b):return hashlib.sha256(b).hexdigest()
def clean(source,output):
    source=Path(source).resolve(strict=True)
    output=Path(output).resolve()
    if output.exists() or output.is_relative_to(source):
        raise ValueError('Use a fresh directory outside the input')
    output.mkdir(parents=True)
    actions=[]
    for f in source.rglob('*'):
        if f.is_symlink() or f.is_junction():raise ValueError('Standalone inputs required')
        if not f.is_file():continue
        rel=f.relative_to(source)
        if rel.parts[0] not in ('automation','backend','bundled-models'):continue
        out=output/rel
        out.parent.mkdir(parents=True,exist_ok=True)
        if f.name in ('davis_rollercoaster.mp4','Tokyo-Walk_rgb.mp4') and f.parent.name=='example_videos':
            actions.append([rel.as_posix(),'sample excluded',digest(f.read_bytes())])
            continue
        if f.parent.name.endswith('.dist-info') and f.name in ('direct_url.json','RECORD'):
            direct=f.with_name('direct_url.json')
            if direct.exists() and json.loads(direct.read_bytes())['url'].lower().startswith('file:'):
                if f==direct:
                    actions.append([rel.as_posix(),'local origin omitted',digest(f.read_bytes())])
                    continue
                lines=f.read_bytes().splitlines(keepends=True)
                filtered=[ln for ln in lines if not next(csv.reader([ln.decode('utf8')]))[0].replace('\\','/').endswith('/direct_url.json')]
                if len(filtered)!=len(lines)-1:raise ValueError('Unexpected RECORD '+str(rel))
                out.write_bytes(b''.join(filtered))
                actions.append([rel.as_posix(),'index reconciled',digest(out.read_bytes())])
                continue
        shutil.copyfile(f,out)

    project=Path(__file__).resolve().parents[1]
    legal=output/'automation/Legal'
    legal.mkdir(parents=True,exist_ok=True)
    for name in ['ABOUT.txt','COPYRIGHT','LICENSE','THIRD_PARTY_NOTICES.md']:
        if (project/name).is_file():
            shutil.copyfile(project/name,legal/name)
    (legal/'THIRD-PARTY-NOTICES.md').write_text('See the accompanying component notice archive for this release and the third-party license files alongside the installed libraries. Their own terms apply.\n',encoding='utf8',newline='\n')

    import base64
    root=output/'backend/reefvision-api/_internal'
    for name,version in [('sentencepiece','0.2.1'),('tokenizers','0.22.1')]:
        folder=root/(name+'-'+version+'.dist-info')
        if not folder.is_dir():raise ValueError('Inspect the new dependency version before packaging')
        license=folder/'licenses/LICENSE'
        license.parent.mkdir(exist_ok=True)
        raw=(project/'legal'/(name+'-LICENSE.txt')).read_bytes()
        if license.exists() and license.read_bytes()!=raw:raise ValueError('Unexpected upstream text')
        license.write_bytes(raw)
        record=folder/'RECORD'
        if record.exists():
            path=license.relative_to(root).as_posix()
            lines=[line for line in record.read_text('utf8').splitlines() if not line.startswith(path+',')]
            encoded=base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')
            lines.append(path+',sha256='+encoded+','+str(len(raw)))
            record.write_text('\n'.join(lines)+'\n',encoding='utf8',newline='\n')
    return actions
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input')
    p.add_argument('output')
    args=p.parse_args()
    print(json.dumps(clean(args.input,args.output),indent=2))
