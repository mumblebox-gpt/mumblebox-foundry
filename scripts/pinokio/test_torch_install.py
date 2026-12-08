"""Real uv regression for a cutoff inherited by pinned CUDA-index installs."""
import functools
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote
import venv
import zipfile

import bootstrap


CUTOFF = '2026-12-04T11:29:50.8470048Z'  # Reported Pinokio environment.
TORCH, VISION, FILELOCK = '2.12.1+cu130', '0.27.1+cu130', '4.2.4'


def wheel(index, name, version, requires=(), uploaded=None):
    directory = index / name
    directory.mkdir(parents=True)
    filename = f'{name}-{version}-py3-none-any.whl'
    dist = f'{name}-{version}.dist-info'
    files = {
        f'{name}/__init__.py': f'__version__ = {version!r}\n',
        f'{dist}/METADATA': ('Metadata-Version: 2.1\n' + f'Name: {name}\nVersion: {version}\n'
                            + ''.join(f'Requires-Dist: {r}\n' for r in requires) + '\n'),
        f'{dist}/WHEEL': 'Wheel-Version: 1.0\nGenerator: Foundry-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
    }
    files[f'{dist}/RECORD'] = ''.join(f'{path},,\n' for path in [*files, f'{dist}/RECORD'])
    archive = directory / filename
    with zipfile.ZipFile(archive, 'w') as bundle:
        for path, content in files.items():
            bundle.writestr(path, content)
    timestamp = f' data-upload-time="{uploaded}"' if uploaded else ''
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    (directory / 'index.html').write_text(
        f'<a href="{quote(filename)}#sha256={checksum}"{timestamp}>{filename}</a>', encoding='utf-8')


class TorchInstallTests(unittest.TestCase):
    def test_scoped_command_preserves_the_inherited_cutoff(self):
        original = dict(os.environ)
        with patch.object(bootstrap.os, 'environ', {**os.environ, 'UV_EXCLUDE_NEWER': CUTOFF}), patch.object(bootstrap, 'run') as run:
            inherited = dict(os.environ)
            bootstrap.install_torch('uv', 'python', TORCH, VISION, 'https://cuda.example.invalid/simple')
            run.assert_called_once()
            argv = [str(a) for a in run.call_args.args[0]]
            self.assertEqual(argv[:3], ['uv', 'pip', 'install'])
            for flag, value in [('--python', 'python'), ('--index-url', 'https://cuda.example.invalid/simple'),
                                ('--exclude-newer', 'false')]:
                self.assertEqual(argv.count(flag), 1)
                self.assertEqual(argv[argv.index(flag) + 1], value)
            self.assertIn('torch==' + TORCH, argv)
            self.assertIn('torchvision==' + VISION, argv)
            self.assertEqual(dict(os.environ), inherited)
        self.assertEqual(dict(os.environ), original)

    @unittest.skipUnless(shutil.which('uv'), 'Real uv not installed')
    def test_real_uv_resolves_missing_timestamp_transitive_wheel(self):
        original = dict(os.environ)
        with tempfile.TemporaryDirectory(prefix='foundry-torch-cutoff-') as temporary:
            root = Path(temporary).resolve()
            index = root / 'simple'
            before = '2026-12-01T00:00:00Z'
            wheel(index, 'torch', TORCH, [f'filelock=={FILELOCK}'], before)
            wheel(index, 'torchvision', VISION, [f'torch=={TORCH}'], before)
            # PyTorch mirrors can omit upload metadata on a transitive dependency.
            wheel(index, 'filelock', FILELOCK)
            venv.EnvBuilder(with_pip=False).create(root / 'venv')
            python = root / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            env = {k: v for k, v in os.environ.items() if not k.startswith('UV_')}
            env.update(UV_EXCLUDE_NEWER=CUTOFF, UV_CACHE_DIR=str(root / 'cache'),
                       UV_NO_CONFIG='1', UV_PYTHON_DOWNLOADS='never', NO_PROXY='127.0.0.1,localhost')
            class QuietIndex(SimpleHTTPRequestHandler):
                def log_message(self, *_args):
                    pass
            server = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietIndex, directory=str(root)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}/simple'
                uv = shutil.which('uv')
                baseline = subprocess.run([uv, 'pip', 'install', '--python', str(python),
                    f'torch=={TORCH}', f'torchvision=={VISION}', '--index-url', url],
                    env=env, cwd=root, capture_output=True, text=True, timeout=30)
                self.assertNotEqual(baseline.returncode, 0, baseline.stdout + baseline.stderr)
                self.assertIn('filelock', baseline.stderr.lower())
                self.assertIn('upload', baseline.stderr.lower())
                # Import the real owner from this checkout in a child inheriting the identical cutoff.
                code = ('import pathlib,sys;sys.path.insert(0,str(pathlib.Path(sys.argv[1]).parent));'
                        'import bootstrap;assert pathlib.Path(bootstrap.__file__).resolve()==pathlib.Path(sys.argv[1]).resolve();'
                        'bootstrap.install_torch(*sys.argv[2:])')
                installed = subprocess.run([sys.executable, '-B', '-c', code, str(Path(bootstrap.__file__).resolve()),
                    uv, str(python), TORCH, VISION, url], env=env, cwd=root,
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
                versions = subprocess.check_output([str(python), '-B', '-c',
                    'import importlib.metadata as m,json;print(json.dumps({n:m.version(n) for n in ["torch","torchvision","filelock"]}))'],
                    env=env, cwd=root, text=True, timeout=10)
                self.assertEqual(json.loads(versions), {'torch': TORCH, 'torchvision': VISION, 'filelock': FILELOCK})
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        self.assertEqual(dict(os.environ), original)


if __name__ == '__main__':
    unittest.main()
