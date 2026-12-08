"""Real source patch and object-lifetime regressions; no models or CUDA imports."""
import ast
import gc
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import types
import unittest
import weakref
import zipfile
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('hi3d_source', HERE / 'hi3d_source.py')
repair = None
if spec and Path(spec.origin).is_file():
    repair = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(repair)


class SourcePatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / '.pinokio/software/hi3d'
        with zipfile.ZipFile(HERE / 'fixtures/hi3d-23dcc684-source.zip') as archive:
            archive.extractall(self.root)
        self.pipeline = self.root / 'upstream/Hi3Dv1.0/sparc3d/pipelines/sparc3d_pipeline.py'
        self.manifest = self.root / 'upstream-source-manifest.json'
        self.original = self.pipeline.read_bytes()
        self.original_manifest = self.manifest.read_bytes()

    def require_owner(self):
        self.assertIsNotNone(repair, 'The installer has no verified Hi3D source correction owner')
        return repair

    def apply(self):
        return self.require_owner().apply(self.root)

    def test_prior_pass_buffers_die_before_next_sampling_and_final_postprocessing(self):
        # First RED executes the actual old loop. Later it executes the exact
        # patched artifact, with only expensive tensor operations substituted.
        if repair:
            repair.apply(self.root)
        tree = ast.parse(self.pipeline.read_text())
        owner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Sparc3DPipeline')
        method = next(n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == '_run_refinement')
        constants = {target.id: ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     for target in node.targets if isinstance(target, ast.Name) and target.id in {
                         'STRUCTURE_RESOLUTIONS', 'OUTPUT_RESOLUTIONS', 'PASS_BUDGETS',
                         'TARGET_FACE_COUNTS', 'DECODE_FEATURE_CEILING'}}
        namespace = {**constants, 'Sparc3DPipelineOutput': types.SimpleNamespace}
        exec(compile('from __future__ import annotations\n' + ast.unparse(method), str(self.pipeline), 'exec'), namespace)

        class Buffer:
            pass

        class Probe:
            transformer_512 = object()
            transformer_1024 = object()

            def __init__(self):
                self.buffers = []
                self.events = []

            def live(self):
                gc.collect()
                return [name for name, ref in self.buffers if ref() is not None]

            def buffer(self, name):
                result = Buffer()
                self.buffers.append((name, weakref.ref(result)))
                return result

            def _sample_latents(self, *args, pass_index, **kwargs):
                self.events.append(('sampling', pass_index, self.live()))
                return self.buffer('latents' + str(pass_index))

            def _decode_latents(self, latents, structure):
                self.events.append(('decode', structure, self.live()))
                return self.buffer('decoded' + str(structure))

            def _decoded_feature_count(self, value):
                return 1

            def _extract_mesh(self, value):
                return 'cpu-mesh'

            def _adaptive_voxelize(self, *args):
                return 'coords'

            def _postprocess_mesh(self, mesh, **kwargs):
                self.events.append(('postprocessing', None, self.live()))
                return mesh

        probe = Probe()
        result = namespace['_run_refinement'](probe, 'condition', 'coords', structure_resolution=64,
                                               resolution=1536, num_inference_steps=25, generator=None)
        self.assertEqual(result.mesh, 'cpu-mesh')
        self.assertEqual(result.resolution, 1536)
        self.assertEqual([alive for phase, _, alive in probe.events if phase in ('sampling', 'postprocessing')],
                         [[], [], [], []], 'Previous GPU buffers remain referenced across passes')
        self.assertEqual([alive for phase, _, alive in probe.events if phase == 'decode'],
                         [['latents0'], ['latents1'], ['latents2']])

    def test_patch_is_idempotent_and_manifest_checks_every_source_file(self):
        identity = self.apply()
        before = self.pipeline.read_bytes(), self.manifest.read_bytes()
        self.assertEqual(self.apply(), identity)
        self.assertEqual((self.pipeline.read_bytes(), self.manifest.read_bytes()), before)
        manifest = json.loads(self.manifest.read_text())
        self.assertEqual(manifest['revision'], '23dcc684bc6e1fab86ecafb99ec5270edad122f9')
        self.assertEqual(manifest['foundry_patches'][0]['id'], identity)
        import hashlib
        for name, expected in manifest['files'].items():
            self.assertEqual(hashlib.sha256((self.root/'upstream/Hi3Dv1.0'/name).read_bytes()).hexdigest(), expected)
        self.require_owner().verify(self.root)

    def test_unknown_source_and_manifest_edits_are_preserved_before_any_write(self):
        self.apply()
        for target in (self.pipeline, self.manifest):
            before = self.pipeline.read_bytes(), self.manifest.read_bytes()
            target.write_bytes(target.read_bytes() + b'\nuser edit\n')
            changed = self.pipeline.read_bytes(), self.manifest.read_bytes()
            with self.assertRaises(ValueError):
                self.apply()
            self.assertEqual((self.pipeline.read_bytes(), self.manifest.read_bytes()), changed)
            self.pipeline.write_bytes(before[0])
            self.manifest.write_bytes(before[1])

    def test_known_interrupted_source_manifest_pair_is_repaired(self):
        self.apply()
        patched_source, patched_manifest = self.pipeline.read_bytes(), self.manifest.read_bytes()
        for source, manifest in ((patched_source, self.original_manifest), (self.original, patched_manifest)):
            self.pipeline.write_bytes(source)
            self.manifest.write_bytes(manifest)
            self.apply()
            self.assertEqual((self.pipeline.read_bytes(), self.manifest.read_bytes()), (patched_source, patched_manifest))

    def assert_intervening_edits_preserved(self, operation):
        self.require_owner()
        initial = self.pipeline.read_bytes(), self.manifest.read_bytes()
        for timing in ('after-plan', 'before-replace'):
            for target in (self.pipeline, self.manifest):
                with self.subTest(timing=timing, target=target.name):
                    self.pipeline.write_bytes(initial[0])
                    self.manifest.write_bytes(initial[1])
                    changed = target.read_bytes() + b'\n# intervening user edit\n'
                    images, replace = repair._images, repair._replace

                    def after_plan(root):
                        plan = images(root)
                        target.write_bytes(changed)
                        return plan

                    def before_replace(path, content, *args):
                        if path.resolve() == target.resolve():
                            target.write_bytes(changed)
                        return replace(path, content, *args)

                    name, injection = ('_images', after_plan) if timing == 'after-plan' else ('_replace', before_replace)
                    with patch.object(repair, name, side_effect=injection), self.assertRaises(ValueError):
                        operation(self.root)
                    self.assertEqual(target.read_bytes(), changed, 'The intervening user edit was overwritten')
        self.pipeline.write_bytes(initial[0])
        self.manifest.write_bytes(initial[1])

    def test_apply_preserves_edits_after_validation_plan(self):
        self.assert_intervening_edits_preserved(self.require_owner().apply)

    def test_restore_preserves_edits_after_validation_plan(self):
        self.apply()
        self.assert_intervening_edits_preserved(self.require_owner().restore_for_checkout)

    def test_restore_for_checkout_restores_only_known_changes(self):
        self.apply()
        self.require_owner().restore_for_checkout(self.root)
        self.assertEqual(self.pipeline.read_bytes(), self.original)
        self.assertEqual(self.manifest.read_bytes(), self.original_manifest)
        self.apply()
        self.pipeline.write_bytes(self.pipeline.read_bytes() + b'# user change\n')
        before = self.pipeline.read_bytes(), self.manifest.read_bytes()
        with self.assertRaises(ValueError):
            repair.restore_for_checkout(self.root)
        self.assertEqual((self.pipeline.read_bytes(), self.manifest.read_bytes()), before)

    def test_checkout_preparation_accepts_fresh_wrapper_before_inference_clone(self):
        self.require_owner()
        self.pipeline.unlink()
        repair.restore_for_checkout(self.root)
        self.assertEqual(self.manifest.read_bytes(), self.original_manifest)

    def test_cached_installer_receipt_still_repairs_known_partial_patch(self):
        import bootstrap
        self.assertTrue(hasattr(bootstrap, 'ensure_hi3d_patch'), 'Installer has no persistent correction step')
        layout = types.SimpleNamespace(hi3d=self.root)
        state = bootstrap.StepState(Path(self.temporary.name)/'steps.json')
        bootstrap.ensure_hi3d_patch(layout, state)
        self.pipeline.write_bytes(self.original)
        bootstrap.ensure_hi3d_patch(layout, state)
        repair.verify(self.root)
        self.pipeline.write_bytes(self.original + b'# user edit\n')
        before = self.pipeline.read_bytes(), self.manifest.read_bytes()
        with self.assertRaises(ValueError):
            bootstrap.ensure_hi3d_patch(layout, state)
        self.assertEqual((self.pipeline.read_bytes(), self.manifest.read_bytes()), before)

    def test_fresh_install_applies_source_correction_before_worker_probe(self):
        import bootstrap
        self.assertTrue(hasattr(bootstrap,'prepare_hi3d_inference'),'Fresh-install probe precedes correction')
        observed=[]
        def probe(arguments, **kwargs):
            self.assertEqual(arguments[-3:],['hi3d_workbench.worker','--diagnose','--probe'])
            self.require_owner().verify(self.root)
            observed.append('verified')
        with patch.object(bootstrap,'checkout'),patch.object(bootstrap,'run',side_effect=probe):
            bootstrap.prepare_hi3d_inference(types.SimpleNamespace(hi3d=self.root))
        self.assertEqual(observed,['verified'])

    def test_unrelated_tracked_user_edit_refuses_restore_without_partial_mutation(self):
        def git(*args, cwd=self.root):
            return subprocess.check_output(['git', *args], cwd=cwd, stderr=subprocess.STDOUT)
        git('init')
        git('config', 'user.name', 'Fixture')
        git('config', 'user.email', 'fixture@example.invalid')
        (self.root/'user-setting.txt').write_text('original')
        git('add', 'upstream-source-manifest.json', 'user-setting.txt')
        git('commit', '-m', 'fixture')
        self.apply()
        (self.root/'user-setting.txt').write_text('user edit')
        before = self.pipeline.read_bytes(), self.manifest.read_bytes()
        with self.assertRaises(ValueError):
            repair.restore_for_checkout(self.root)
        self.assertEqual((self.pipeline.read_bytes(), self.manifest.read_bytes()), before)
        self.assertEqual((self.root/'user-setting.txt').read_text(), 'user edit')

    def test_real_git_checkouts_accept_both_lf_and_crlf_without_weakening_hashes(self):
        import bootstrap
        self.require_owner()
        def git(cwd,*args):
            return subprocess.check_output(['git',*args],cwd=cwd,stderr=subprocess.STDOUT).decode().strip()
        sources=self.root/'upstream/Hi3Dv1.0'
        for path in sources.rglob('*'):
            if path.is_file():path.write_bytes(path.read_bytes().replace(b'\r\n',b'\n'))
        self.manifest.write_bytes(self.original_manifest.replace(b'\r\n',b'\n'))
        for repo in (sources,self.root):
            git(repo,'init');git(repo,'config','core.autocrlf','false')
            git(repo,'config','user.name','Fixture');git(repo,'config','user.email','fixture@example.invalid')
            git(repo,'add','.' if repo==sources else 'upstream-source-manifest.json')
            git(repo,'commit','-m','pristine LF source')
        for mode in ('false','true'):
            with self.subTest(mode=mode):
                target=Path(self.temporary.name)/mode/'.pinokio/software/hi3d'
                target.parent.mkdir(parents=True)
                for origin,destination in ((self.root,target),(sources,target/'upstream/Hi3Dv1.0')):
                    git(origin,'clone','--no-checkout',str(origin),str(destination))
                    git(destination,'config','core.autocrlf',mode)
                    bootstrap.checkout({'repository':str(origin),'revision':git(origin,'rev-parse','HEAD')},destination)
                before=(target/'upstream/Hi3Dv1.0/sparc3d/pipelines/sparc3d_pipeline.py').read_bytes()
                repair.apply(target);repair.verify(target)
                repair.restore_for_checkout(target)
                self.assertEqual((target/'upstream/Hi3Dv1.0/sparc3d/pipelines/sparc3d_pipeline.py').read_bytes(),before)
                self.assertEqual(git(target,'status','--porcelain','--untracked-files=no'),'',
                                 git(target,'diff','--','upstream-source-manifest.json')[:1500])
                self.assertEqual(git(target/'upstream/Hi3Dv1.0','status','--porcelain','--untracked-files=no'),'')


if __name__ == '__main__':
    unittest.main()
