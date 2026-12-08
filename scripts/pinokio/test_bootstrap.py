import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import bootstrap

class InstallationTests(unittest.TestCase):
    def test_staged_installer_loads_its_patch_owner_from_outside_import_path(self):
        import shutil,subprocess,sys
        with tempfile.TemporaryDirectory() as directory:
            staged=Path(directory)/'staged/scripts/pinokio'
            staged.mkdir(parents=True)
            for name in ('bootstrap.py','hi3d_source.py','hi3d-memory-patch.json'):
                shutil.copy2(Path(bootstrap.__file__).with_name(name),staged/name)
            # Preview 36's updater loads the candidate by file path before Git
            # installs its new files. Neither the old checkout nor sys.path has
            # the new correction owner yet.
            code='''import importlib.util,sys
from pathlib import Path
root=Path(sys.argv[1])
spec=importlib.util.spec_from_file_location('_foundry_staged_bootstrap',root/'bootstrap.py')
candidate=importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate)
assert Path(candidate.hi3d_source.__file__).resolve()==(root/'hi3d_source.py').resolve()
assert candidate.hi3d_source.contract()['id']=='release-pass-buffers-v1'
'''
            result=subprocess.run([sys.executable,'-I','-c',code,str(staged)],cwd=directory,
                                  capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_download_identifies_client_and_verifies_checksum(self):
        import hashlib,io
        data=b'archive contents'
        class Response(io.BytesIO):
            headers={'Content-Length':str(len(data))}
        with tempfile.TemporaryDirectory() as directory, patch.object(bootstrap.urllib.request,'urlopen',side_effect=lambda *a,**k:Response(data)) as open_url:
            path=Path(directory)/'archive.zip'
            bootstrap.download('https://example.invalid/archive.zip',path,hashlib.sha256(data).hexdigest())
            request=open_url.call_args.args[0]
            self.assertIsInstance(request,bootstrap.urllib.request.Request)
            self.assertIn('Mumblebox-Foundry',request.get_header('User-agent'))
            self.assertEqual(path.read_bytes(),data)

    def test_verified_archive_cache_skips_the_network(self):
        import hashlib
        data=b'verified archive'
        with tempfile.TemporaryDirectory() as directory, patch.object(bootstrap.urllib.request,'urlopen') as open_url:
            path=Path(directory)/'archive.zip';path.write_bytes(data)
            bootstrap.download('https://example.invalid/archive.zip',path,hashlib.sha256(data).hexdigest())
            open_url.assert_not_called()
            self.assertEqual(path.read_bytes(),data)

    def test_bad_download_does_not_replace_existing_archive(self):
        import io
        class Response(io.BytesIO):
            headers={'Content-Length':'9'}
        with tempfile.TemporaryDirectory() as directory, patch.object(bootstrap.urllib.request,'urlopen',side_effect=lambda *a,**k:Response(b'incorrect')):
            path=Path(directory)/'archive.zip';path.write_bytes(b'previous archive')
            with self.assertRaisesRegex(ValueError,'checksum'):
                bootstrap.download('https://example.invalid/archive.zip',path,'0'*64)
            self.assertEqual(path.read_bytes(),b'previous archive')

    def test_managed_python_ignores_conflicting_pinokio_preference(self):
        with patch.object(bootstrap.os, 'environ', {**bootstrap.os.environ, 'UV_PYTHON_PREFERENCE': 'only-system'}), patch.object(bootstrap,'capture',return_value='python310') as capture:
            self.assertEqual(bootstrap.managed_python('uv','3.10'),'python310')
            self.assertNotIn('UV_PYTHON_PREFERENCE',capture.call_args.kwargs['env'])
            self.assertEqual(bootstrap.os.environ['UV_PYTHON_PREFERENCE'],'only-system')

    def test_native_wheels_select_required_packages_among_extra_upstream_wheels(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            required=('cumesh','flex_gemm','nvdiffrast','nvdiffrec_render','o_voxel')
            for package in (*required,'custom_rasterizer','dcx_pkg','natten'):
                (root/f'{package}-1.0-cp313-cp313-win_amd64.whl').touch()
            (root/'cumesh-1.0-cp312-cp312-win_amd64.whl').touch()
            selected=bootstrap.native_wheels(root,'cp313-win_amd64')
            self.assertEqual([p.name.split('-')[0] for p in selected],list(required))
            selected[0].unlink()
            with self.assertRaisesRegex(ValueError,'cumesh'):
                bootstrap.native_wheels(root,'cp313-win_amd64')

    def test_source_retry_recovers_empty_clone_and_preserves_modified_checkout(self):
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve();upstream=root/'upstream';upstream.mkdir()
            def git(*args,cwd=upstream):
                return subprocess.check_output(['git',*args],cwd=cwd,text=True,stderr=subprocess.STDOUT).strip()
            git('init');git('config','user.name','Installer test');git('config','user.email','test@example.invalid')
            (upstream/'README.md').write_text('original')
            git('add','README.md');git('commit','-m','fixture')
            spec={'repository':str(upstream),'revision':git('rev-parse','HEAD')}
            target=root/'installed'
            git('clone','--no-checkout',str(upstream),str(target))
            bootstrap.checkout(spec,target)
            self.assertEqual((target/'README.md').read_text(),'original')
            (target/'README.md').write_text('user edit')
            with self.assertRaises(ValueError):bootstrap.checkout(spec,target)
            self.assertEqual((target/'README.md').read_text(),'user edit')

    def test_relocatable_paths_and_no_default_shared_weights(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve()
            layout=bootstrap.Layout(root)
            self.assertEqual(layout.data,root/'.pinokio'/'data')
            self.assertTrue(layout.worker_python.is_relative_to(root))
            self.assertTrue(layout.comfy.is_relative_to(root))

    def test_step_is_recorded_only_after_success_and_retries_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            state=bootstrap.StepState(Path(directory)/'steps.json')
            with self.assertRaises(RuntimeError):
                state.run('host','v1',lambda: (_ for _ in ()).throw(RuntimeError('interrupted')))
            self.assertNotIn('host',state.values)
            calls=[]
            state.run('host','v1',lambda:calls.append(1))
            state.run('host','v1',lambda:calls.append(2))
            self.assertEqual(calls,[1])
            state.run('host','v2',lambda:calls.append(3))
            self.assertEqual(calls,[1,3])

    def test_archive_rejects_escape_paths(self):
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve();archive=root/'bad.zip'
            with zipfile.ZipFile(archive,'w') as z:z.writestr('../escape','bad')
            with self.assertRaises(ValueError):bootstrap.extract_checked(archive,root/'destination')
            self.assertFalse((root/'escape').exists())

    def test_orbit_probe_initializes_server_and_rejects_missing_nodes(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as directory:
            layout = bootstrap.Layout(Path(directory))
            sources = {
                "folder_paths.py": "def set_user_directory(path): pass\n",
                "comfy/cli_args.py": "from types import SimpleNamespace\nargs = SimpleNamespace()\n",
                "app/assets/manager.py": "class NoAssets:\n    def __init__(self, args): pass\n",
                "server.py": "class PromptServer:\n    def __init__(self, loop, assets):\n        PromptServer.instance = self\n",
                "comfy_extras/nodes_minimax_h3.py": "PH3ImageConditioning = MiniMaxH3ImageToVideo = object()\n",
            }
            for name, content in sources.items():
                path = layout.comfy / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            package = layout.comfy / "custom_nodes/ComfyUI-KJNodes/__init__.py"
            package.parent.mkdir(parents=True)
            body = "from server import PromptServer\nserver = PromptServer.instance\n"
            package.write_text(body + "NODE_CLASS_MAPPINGS = dict(MiniMaxChunkFeedForward=1, MiniMaxLowVRAMAttention=2)\n", encoding="utf-8")
            layout.host_python = sys.executable
            with patch.object(bootstrap, "run", side_effect=lambda args: subprocess.run(
                [str(arg) for arg in args], check=True, capture_output=True, text=True
            )) as run:
                bootstrap.probe_orbit_nodes(layout)
                run.assert_called_once()
                package.write_text(body + "NODE_CLASS_MAPPINGS = dict(MiniMaxChunkFeedForward=1)\n", encoding="utf-8")
                with self.assertRaises(subprocess.CalledProcessError) as failure:
                    bootstrap.probe_orbit_nodes(layout)
                self.assertIn("MiniMaxLowVRAMAttention", failure.exception.stderr)

    def test_release_software_install_does_not_enable_model_downloads(self):
        root=Path(__file__).resolve().parents[2]
        manifest=json.loads((root/'dependencies.json').read_text())
        commands=bootstrap.hi3d_setup_commands(Path('hi3d'),Path('python310'))
        flat=[str(arg) for command in commands for arg in command]
        self.assertNotIn('-DownloadModels',flat)
        self.assertNotIn('hi3d_workbench.model_cli',flat)
        self.assertIn('torch==2.11.0+cu128',flat)
        self.assertFalse(manifest['hi3d_workbench']['download_models_during_install'])

if __name__=='__main__':unittest.main()
