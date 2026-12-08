"""Own the narrow, hash-verified correction to the installed Hi3D source.

Keep the original Git checkouts and worker's complete source verification.
Only recognized before/after images may be changed; every other edit is refused.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

CONTRACT = Path(__file__).with_name('hi3d-memory-patch.json')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def contract():
    value = json.loads(CONTRACT.read_text(encoding='utf-8'))
    if value['schema'] != 'foundry.hi3d-source-patch/1':
        raise ValueError('Unsupported Hi3D correction contract.')
    if digest(value['base_manifest'].encode()) != value['base_manifest_sha256']:
        raise ValueError('Hi3D correction base manifest is damaged.')
    return value


def fingerprint():
    return digest(CONTRACT.read_bytes() + Path(__file__).read_bytes())


def _path(root, relative):
    target = root / relative
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError('Hi3D correction path escaped its installation.')
    return target


def _git_edits(root, allowed):
    if not (root / '.git').exists():
        return
    result = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no', '-z'],
                            cwd=root, capture_output=True, check=True)
    for row in result.stdout.decode('utf-8').split('\0'):
        if row and (row[:2] != ' M' or row[3:] not in allowed):
            raise ValueError('Preserving modified Hi3D software; resolve its unrelated edits before updating.')


def _endings(data):
    """Recognize only complete LF/CRLF representations, never arbitrary edits."""
    lf = data.replace(b'\r\n', b'\n')
    crlf = lf.replace(b'\n', b'\r\n')
    if data not in (lf, crlf):
        raise ValueError('Preserving mixed-line-ending edits to Hi3D source.')
    return lf, crlf


def _base_manifest(root, value):
    original = value['base_manifest'].encode()
    if (root / '.git').exists():
        result = subprocess.run(['git', 'cat-file', '--filters', 'HEAD:upstream-source-manifest.json'],
                                cwd=root, capture_output=True, check=True)
        if result.stdout not in _endings(original):
            raise ValueError('The Hi3D Git manifest differs from the pinned correction contract.')
        return result.stdout
    return original


def _images(directory):
    root = Path(directory).resolve()
    if root.name != 'hi3d' or root.parent.name != 'software' or root.parent.parent.name != '.pinokio':
        raise ValueError('Hi3D corrections belong only to this installation\'s .pinokio/software/hi3d.')
    value = contract()
    source_root = _path(root, 'upstream/Hi3Dv1.0')
    source = _path(source_root, value['pipeline'])
    manifest = _path(root, 'upstream-source-manifest.json')
    base_manifest = _base_manifest(root, value)
    expected = json.loads(base_manifest)
    if expected['revision'] != value['base_revision'] or expected['files'][value['pipeline']] != value['before_sha256']:
        raise ValueError('Hi3D correction revision or source identity is inconsistent.')
    provenance = [{
        'id': value['id'], 'base_revision': value['base_revision'],
        'path': value['pipeline'], 'before_sha256': value['before_sha256'],
        'after_sha256': value['after_sha256'], 'canonical_line_endings': 'CRLF',
    }]
    current_source, current_manifest = source.read_bytes(), manifest.read_bytes()
    current_hashes = {digest(image) for image in _endings(current_source)}
    line_ending = b'\r\n' if b'\r\n' in current_source else b'\n'
    anchor = value['anchor'].replace('\r\n', '\n').encode().replace(b'\n', line_ending)
    insertion = value['insertion'].replace('\r\n', '\n').encode().replace(b'\n', line_ending)
    if value['before_sha256'] in current_hashes:
        before_source = current_source
    elif value['after_sha256'] in current_hashes:
        inserted = anchor + insertion
        if current_source.count(inserted) != 1:
            raise ValueError('Hi3D correction cannot identify its original source.')
        before_source = current_source.replace(inserted, anchor)
    else:
        raise ValueError('Preserving unknown edits to the Hi3D inference source.')
    if value['before_sha256'] not in {digest(image) for image in _endings(before_source)} or before_source.count(anchor) != 1:
        raise ValueError('Hi3D correction preimage did not match the pinned source.')
    after_source = before_source.replace(anchor, anchor + insertion)
    if value['after_sha256'] not in {digest(image) for image in _endings(after_source)}:
        raise ValueError('Hi3D correction postimage checksum did not match.')
    _git_edits(root, {'upstream-source-manifest.json'})
    _git_edits(source_root, {value['pipeline']})
    # Validate all inputs before the first write, including unrelated source
    # edits. The existing worker repeats this verification before any inference.
    actual_files, known_hashes = {}, {}
    for relative, checksum in expected['files'].items():
        content = before_source if relative == value['pipeline'] else _path(source_root, relative).read_bytes()
        variants = {digest(image) for image in _endings(content)}
        if checksum not in variants:
            raise ValueError('Preserving modified Hi3D source: ' + relative)
        actual_files[relative] = digest(after_source if relative == value['pipeline'] else content)
        known_hashes[relative] = ({digest(image) for image in _endings(after_source)}
                                  if relative == value['pipeline'] else variants)
    patched_manifest = {**expected, 'files': actual_files, 'foundry_patches': provenance}
    after_manifest = (json.dumps(patched_manifest, ensure_ascii=False, indent=2) + '\n').encode()
    if current_manifest not in _endings(base_manifest):
        try:
            current = json.loads(current_manifest)
            canonical = (json.dumps(current, ensure_ascii=False, indent=2) + '\n').encode()
            valid = (set(current) == set(patched_manifest) and current['revision'] == expected['revision']
                     and current['foundry_patches'] == provenance and set(current['files']) == set(known_hashes)
                     and all(checksum in known_hashes[name] for name, checksum in current['files'].items())
                     and current_manifest in _endings(canonical))
        except (ValueError, TypeError, KeyError, AttributeError):
            valid = False
        if not valid:
            raise ValueError('Preserving unknown edits to the Hi3D source manifest.')
    return value, ((source, current_source, before_source, after_source),
                   (manifest, current_manifest, base_manifest, after_manifest))


def _unchanged(path, observed):
    if path.read_bytes() != observed:
        raise ValueError('Preserving intervening edits to Hi3D source; retry from its current state.')


def _replace(path, content, observed):
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix='.foundry.tmp')
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
        # Preparing the temporary file can take time. Recheck the exact bytes
        # that were validated, immediately before replacing this owner file.
        _unchanged(path, observed)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def verify(root):
    value, images = _images(root)
    if any(path.read_bytes() != after for path, _, _, after in images):
        raise ValueError('The installed Hi3D memory correction is incomplete.')
    return value['id']


def apply(root):
    value, images = _images(root)
    for path, observed, _, _ in images:
        _unchanged(path, observed)
    for path, observed, _, after in images:
        if observed != after:
            _replace(path, after, observed)
    verify(root)
    return value['id']


def restore_for_checkout(root):
    root = Path(root)
    if not root.exists() or not (root / 'upstream-source-manifest.json').is_file():
        return
    value = contract()
    if not (root / 'upstream/Hi3Dv1.0' / value['pipeline']).exists():
        # A fresh wrapper checkout precedes its separate inference checkout.
        if (root / 'upstream-source-manifest.json').read_bytes() in _endings(value['base_manifest'].encode()):
            return
        raise ValueError('Preserving a modified Hi3D manifest with missing inference source.')
    _, images = _images(root)
    for path, observed, _, _ in images:
        _unchanged(path, observed)
    for path, observed, before, _ in images:
        if observed != before:
            _replace(path, before, observed)
