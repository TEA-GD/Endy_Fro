"""Run after staging changes. Generate the four GitHub downloads from the Git index."""
import hashlib
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=root)


def package():
    files = {}
    for line in git('ls-files', '--stage', '-z').decode().strip('\0').split('\0'):
        meta, path = line.split('\t', 1)
        mode, sha, stage = meta.split()
        if stage != '0':
            raise ValueError('Resolve merge conflicts before packaging')
        if '/downloads/' in path and path.endswith(('.zip', 'SHA256SUMS')):
            continue
        files[path] = (int(mode, 8), sha)

    checks = {}
    for folder, name, prefixes in [
        ('EndPoint', 'PC-Agent', ('EndPoint/Agent/', 'EndPoint/Build-PC-Agent.cmd')),
        ('EndPoint', 'EndPoint', ('EndPoint/',)),
        ('server', 'server', ('server/',)),
        ('ExtraFeatures', 'ExtraFeatures', ('ExtraFeatures/', 'server/ingestion/')),
    ]:
        out = root / folder / 'downloads' / (name + '.zip')
        out.parent.mkdir(exist_ok=True)
        with ZipFile(out, 'w') as archive:
            for path, (mode, sha) in files.items():
                if path.startswith(prefixes):
                    info = ZipInfo(path)
                    info.create_system = 3
                    info.external_attr = mode << 16
                    archive.writestr(info, git('cat-file', 'blob', sha), ZIP_DEFLATED)
        digest = hashlib.sha256(out.read_bytes()).hexdigest()
        checks.setdefault(folder, []).append(f'{digest}  {out.name}\n')
    for folder, lines in checks.items():
        (root / folder / 'downloads' / 'SHA256SUMS').write_text(''.join(lines))


if __name__ == '__main__':
    package()
