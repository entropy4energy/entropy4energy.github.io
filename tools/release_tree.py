#!/usr/bin/env python3
"""Build in an empty directory and verify exactly which files may be published."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile

MANIFEST='.release-manifest.json'
def sha(path):
    digest=hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda:handle.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()
def files(root):
    root=Path(root).resolve();result={}
    for folder,dirs,names in os.walk(str(root)):
        for name in dirs:
            if (Path(folder)/name).is_symlink():raise ValueError('Output directory links are not allowed')
        for name in names:
            p=Path(folder)/name;rel=p.relative_to(root).as_posix()
            if rel==MANIFEST:continue
            if not p.is_file() or root not in p.resolve().parents:raise ValueError('Output file escapes the build directory: '+rel)
            result[rel]=sha(p)
    return result

def verify(root):
    root=Path(root)
    if (root/MANIFEST).is_symlink():raise ValueError('Manifest must be a regular file')
    expected=json.loads((root/MANIFEST).read_text())
    if expected.get('version')!=1 or not isinstance(expected.get('files'),dict):raise ValueError('Invalid release manifest')
    for rel,digest in expected['files'].items():
        path=PurePosixPath(rel)
        if path.is_absolute() or '..' in path.parts or path.as_posix()!=rel or not rel or rel==MANIFEST:raise ValueError('Invalid manifest path')
        if not isinstance(digest,str) or len(digest)!=64:raise ValueError('Invalid file digest')
    if files(root)!=expected['files']:raise ValueError('Release files differ from the build manifest')
    return expected['files']

def build(source,output,builder=None):
    source=Path(source).resolve();output=Path(output)
    if not output.is_absolute():output=source/output
    output=output.absolute()
    # A release may replace only its own generated output, never source or parent directories.
    if output.parent.resolve()!=source or output.name!='dist' or output.is_symlink():raise ValueError('Output must be the source directory’s dist folder')
    with tempfile.TemporaryDirectory(prefix='.release-build-',dir=str(source)) as name:
        staging=Path(name)
        if builder is None:
            subprocess.run(['make','BLDDIR='+str(staging)],cwd=str(source),check=True)
        else:builder(staging)
        manifest={'version':1,'files':files(staging)}
        if not manifest['files']:raise ValueError('Refusing empty release')
        (staging/MANIFEST).write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n')
        verify(staging)
        if output.exists():shutil.rmtree(str(output))
        shutil.copytree(str(staging),str(output),symlinks=False)
        verify(output)
    return manifest

def publish(output,destination):
    output=Path(output).resolve();destination=Path(destination).resolve()
    if destination==output or output in destination.parents or destination in output.parents:raise ValueError('Build and destination must be separate trees')
    # Copy and verify a private snapshot before touching the served directory.
    with tempfile.TemporaryDirectory(prefix='.release-copy-',dir=str(output.parent)) as name:
        snapshot=Path(name)/'tree';shutil.copytree(str(output),str(snapshot),symlinks=True)
        manifest=verify(snapshot)
        destination.mkdir(parents=True,exist_ok=True)
        for rel in sorted(manifest):
            target=destination/rel
            if any(p.is_symlink() for p in [target]+list(target.parents) if p!=destination.parent):raise ValueError('Destination link requires review')
        for rel in sorted(manifest):
            target=destination/rel;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(str(snapshot/rel),str(target))
        shutil.copy2(str(snapshot/MANIFEST),str(destination/MANIFEST))
    return len(manifest)

def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    b=sub.add_parser('build');b.add_argument('--source',default='.');b.add_argument('--output',default='dist')
    v=sub.add_parser('verify');v.add_argument('output')
    p=sub.add_parser('publish');p.add_argument('output');p.add_argument('destination')
    args=parser.parse_args()
    if args.command=='build':build(args.source,args.output)
    elif args.command=='verify':verify(args.output)
    else:publish(args.output,args.destination)
if __name__=='__main__':main()
