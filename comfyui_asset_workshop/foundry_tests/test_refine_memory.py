"""Admission and failure contracts only; no service, model or workflow execution."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

PACK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACK))
policy_spec = importlib.util.spec_from_file_location('refine_memory', PACK/'pipeline_workers/refine_memory.py')
policy = None
if policy_spec and Path(policy_spec.origin).is_file():
    policy = importlib.util.module_from_spec(policy_spec)
    policy_spec.loader.exec_module(policy)


class RefinementMemoryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(policy, 'Shared refinement has no memory-pressure guard')
        self.hardware = dict(device_type='cuda', vram_total_gb=20, vram_free_gb=12,
                             ram_total_gb=28, ram_free_gb=18)

    def test_low_ram_is_refused_without_claiming_vram_exhaustion(self):
        with self.assertRaisesRegex(ValueError, 'system RAM'):
            policy.assess({**self.hardware, 'ram_free_gb':0.6}, 1536, True)

    def test_commit_and_device_pressure_are_refused_independently(self):
        for hardware, commit, expected in (
            (self.hardware, {'free_gb':0.5, 'limit_gb':40}, 'commit'),
            ({**self.hardware,'vram_free_gb':1}, None, 'GPU'),
            ({**self.hardware,'device_type':'cpu'}, None, 'CUDA'),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                policy.assess(hardware, 1024, True, commit=commit)

    def test_admission_is_not_a_fit_guarantee_and_never_changes_requested_settings(self):
        for resolution in (512,1024,1536):
            for offload in (False,True):
                result=policy.assess(self.hardware,resolution,offload)
                self.assertFalse(result['fit_verified'])
                self.assertEqual(result['resolution'],resolution)
                self.assertEqual(result['cpu_offload'],offload)
                self.assertEqual(result['hardware'],self.hardware)
                self.assertIsNone(result['commit'])
                self.assertTrue(result['warnings'])

    def test_nonfinite_or_missing_memory_is_not_treated_as_sufficient(self):
        for value in (float('nan'),-1,None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                policy.assess({**self.hardware,'ram_free_gb':value},1024,True)

    def test_failure_retains_job_phase_type_and_bounded_redacted_trace(self):
        secret='hf_'+'a'*30
        message=policy.failure_message({'message':'allocation failed','failure':{
            'error_type':'out_of_memory','error':'CUDA out of memory',
            'traceback':'in _decode_latents\nsecret='+secret+'\n'+'x'*20000}},'a'*32,'decoding')
        for expected in ('a'*32,'out_of_memory','decoding','CUDA out of memory','_decode_latents'):
            self.assertIn(expected,message)
        self.assertNotIn(secret,message)
        self.assertLessEqual(len(message),4096)

    def test_malformed_worker_detail_does_not_hide_the_original_failure(self):
        message=policy.failure_message({'message':'worker exited','failure':['unexpected']},'bad id','sampling')
        self.assertIn('worker exited',message)
        self.assertIn('sampling',message)
        self.assertNotIn('bad id',message)

    def test_client_refuses_before_upload_or_job_submission(self):
        import numpy as np
        from pipeline_workers import refine_client
        class Image:
            shape=(1,2,2,3)
            def __getitem__(self,index): return self
            def detach(self): return self
            def cpu(self): return self
            def numpy(self): return np.zeros((2,2,3),dtype=np.float32)
        mesh=types.SimpleNamespace(vertices=np.array([[0.,0,0],[1,0,0],[0,1,0]]),faces=np.array([[0,1,2]]))
        mm=types.ModuleType('comfy.model_management')
        mm.throw_exception_if_processing_interrupted=lambda:None
        mm.unload_all_models=lambda:None
        mm.soft_empty_cache=lambda:None
        comfy=types.ModuleType('comfy');comfy.model_management=mm
        utils=types.ModuleType('comfy.utils');utils.ProgressBar=lambda count:None
        with patch.dict(sys.modules,{'comfy':comfy,'comfy.model_management':mm,'comfy.utils':utils}), \
             patch('pipeline_workers.refine_memory.preflight',side_effect=ValueError('system RAM exhausted')), \
             patch.object(refine_client,'upload') as upload, patch.object(refine_client,'request') as request:
            with self.assertRaisesRegex(ValueError,'system RAM'):
                refine_client.Hi3DRefine().refine({'url':'http://127.0.0.1:8378'},Image(),mesh,1024,25,42,True,'sdpa')
            self.assertEqual(upload.call_count,0)
            self.assertEqual(request.call_count,0)


if __name__=='__main__':
    unittest.main()
