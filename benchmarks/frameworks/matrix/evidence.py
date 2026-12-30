"""Bundle the exact test evidence, public-source digests and CLI reports."""
import io
import tarfile
import re
from pathlib import Path

from audit import read, require, FAMILIES
from score import OUT
from sources import BASE, PINS, sha


def paths():
    for name in ('tree','registry.json','exclusions.json','binaries','admission.json'):
        path=BASE/name
        if path.is_file():yield path
    for name in ('runners','tools','browser','ui'):
        for file in ('package.json','package-lock.json'):
            path=BASE/name/file
            if path.exists():yield path
    for name in ('originals','controls'):
        yield from (BASE/name).rglob('*')
    for family in FAMILIES:
        index=BASE/family/'results.json'
        yield index
        for record in read(index):
            yield from (BASE/family/record['path']).rglob('*')
    for ext in ('*.types.json','*.runtime.json','*.help'):
        yield from (BASE/'public').glob(ext)
    for fw in PINS:yield BASE/'public'/fw/'manifest.json'
    for name in ('regression','runtime-final','types-final','cli-final','inventory-final','audit-final','score','verify','compare-repeats','matrix-tests','build','native-fixes','native-suites','postcheck'):
        if (BASE/'logs'/name).is_file():yield BASE/'logs'/name


def save():
    archive=OUT/'belege.tar.gz'
    digests={}
    allowed=set()
    with tarfile.open(archive,mode='w:gz',compresslevel=5,format=tarfile.GNU_FORMAT) as tar:
        for path in sorted(set(paths())):
            require(not path.is_symlink() and path.resolve().is_relative_to(BASE),path,'unexpected symlink')
            if path.is_dir():continue
            name=path.relative_to(BASE).as_posix()
            require(not any(p.startswith('.') or p=='node_modules' for p in path.relative_to(BASE).parts),path,'unexpected filename')
            b=path.read_bytes()
            require(not re.search(rb'-----BEGIN (?:OPENSSH|RSA|EC) PRIVATE KEY-----|_authToken=|/Users/|gh[pousr]_[A-Za-z0-9]{32,}',b),path,'private content')
            digests[name]=sha(b)
            info=tarfile.TarInfo(name)
            info.size=len(b)
            info.mode=0o644
            tar.addfile(info,io.BytesIO(b))
        text=''.join(v+'  '+k+'\n' for k,v in sorted(digests.items())).encode()
        info=tarfile.TarInfo('SHA256SUMS')
        info.size=len(text)
        tar.addfile(info,io.BytesIO(text))
    with tarfile.open(archive,mode='r|gz') as tar:
        for rec in tar:
            require(rec.isfile(),rec.name)
            content=tar.extractfile(rec).read()
            if rec.name=='SHA256SUMS':
                require(content==text,'bad digest list')
                continue
            require(rec.name not in allowed and sha(content)==digests[rec.name],rec.name)
            allowed.add(rec.name)
    require(allowed==set(digests),'archive membership')
    print(archive.name,len(allowed),'files verified',archive.stat().st_size,'bytes',sha(archive.read_bytes()))


if __name__=='__main__':save()
