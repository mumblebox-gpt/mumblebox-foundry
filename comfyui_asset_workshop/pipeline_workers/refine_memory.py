"""Refinement startup pressure guard and bounded worker failure presentation.

These floors refuse already-exhausted memory; they do not predict the peak
required by geometry-dependent decoding or establish supported hardware.
"""
import math
import os
import re

MIN_HOST_GB = 2.0
MIN_DEVICE_GB = 1500 / 1024


def windows_commit():
    """Read optional process-available commitment headroom, not disk free space."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD),
                    *[(name, ctypes.c_ulonglong) for name in
                      ('total_phys', 'available_phys', 'total_commit', 'available_commit',
                       'total_virtual', 'available_virtual', 'available_extended')]]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
    except (AttributeError, OSError):
        return None
    return {'free_gb': status.available_commit / 1024**3,
            'limit_gb': status.total_commit / 1024**3}


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError('Could not read valid ' + label + '; Hi3D refinement did not start.')
    return value


def assess(hardware, resolution, cpu_offload, *, commit=None):
    if resolution not in (512, 1024, 1536) or not isinstance(cpu_offload, bool):
        raise ValueError('Choose supported Hi3D refinement settings.')
    if hardware.get('device_type') != 'cuda':
        raise ValueError('Hi3D refinement requires NVIDIA CUDA; no CPU-only fallback was started.')
    ram = _number(hardware.get('ram_free_gb'), 'available system RAM')
    vram = _number(hardware.get('vram_free_gb'), 'available GPU memory')
    _number(hardware.get('ram_total_gb'), 'total system RAM')
    _number(hardware.get('vram_total_gb'), 'total GPU memory')
    detail = f' Selected refinement: {resolution}; CPU offload: {"on" if cpu_offload else "off"}.'
    if ram < MIN_HOST_GB:
        raise ValueError(f'Only {ram:.2f} GiB of system RAM is available. Hi3D refinement did not start.'
                         + detail + ' Free system memory before retrying. The 2 GiB startup guard is not a workload-fit guarantee.')
    if commit is not None:
        free = _number(commit.get('free_gb'), 'available Windows commit')
        _number(commit.get('limit_gb'), 'Windows commit limit')
        if free < MIN_HOST_GB:
            raise ValueError(f'Only {free:.2f} GiB of Windows commit headroom is available. Hi3D refinement did not start.'
                             + detail + ' Free memory or review the Windows commit limit before retrying.')
    if vram < MIN_DEVICE_GB:
        raise ValueError(f'Only {vram:.2f} GiB of GPU memory is available. Hi3D refinement did not start.'
                         + detail + ' Retry when the GPU has more free memory; this is a startup-pressure guard, not a predicted peak.')
    warnings = ['Startup pressure checks passed; the selected asset\'s peak RAM/VRAM requirement is not verified.']
    if cpu_offload:
        warnings.append('CPU offload stores weights in system RAM and still computes on CUDA.')
    if resolution == 1536:
        warnings.append('1536 runs three refinement passes; decoding can need substantially more memory than sampling.')
    return {'schema': 'foundry.refinement-memory/1', 'resolution': resolution,
            'cpu_offload': cpu_offload, 'fit_verified': False,
            'hardware': dict(hardware), 'commit': commit, 'warnings': warnings}


def preflight(resolution, cpu_offload):
    from ..memory_policy import hardware_info
    return assess(hardware_info(), resolution, cpu_offload, commit=windows_commit())


def _text(value, limit):
    if not isinstance(value, str):
        return ''
    value = re.sub(r'\b(?:hf_|sk-)[A-Za-z0-9_-]{16,}', '[redacted credential]', value)
    value = re.sub(r'(?im)(authorization\s*:\s*|api[_-]?key\s*[=:]\s*)\S+', r'\1[redacted]', value)
    return ''.join(char for char in value if char in '\n\t' or ord(char) >= 32)[:limit]


def failure_message(job, job_id, last_phase):
    failure = job.get('failure')
    if not isinstance(failure, dict):
        failure = {}
    identity = job_id if isinstance(job_id, str) and re.fullmatch(r'[a-fA-F0-9]{32}', job_id) else 'unavailable'
    phase = _text(last_phase, 48) or 'unknown'
    kind = _text(failure.get('error_type'), 96) or _text(job.get('state'), 48) or 'failed'
    message = _text(failure.get('error'), 1024) or _text(job.get('message'), 1024) or 'The worker did not finish.'
    result = f'Hi3D job {identity}: {kind}; last observed phase: {phase}.\n{message}'
    trace = _text(failure.get('traceback'), 2400)
    if trace:
        result += '\nWorker traceback:\n' + trace
    return result[:4096]
