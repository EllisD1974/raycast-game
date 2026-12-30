"""kernel_cache: numba's cache of compiled kernels is emptied when the kernels' source is not what it was made from."""
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import kernel_cache


def fill(directory):
    os.makedirs(os.path.join(directory, "sub"), exist_ok=True)
    paths = [os.path.join(directory, "physics._can_stand-250.py313.nbi"),
             os.path.join(directory, "physics._can_stand-250.py313.1.nbc"),
             os.path.join(directory, "sub", "world.span_at-425.py313.nbi")]    # (NUMBA_CACHE_DIR keeps folders)
    for path in paths:
        with open(path, "w") as f:
            f.write("compiled")
    return paths


def test_a_cache_made_from_other_source_is_emptied_once(tmp_path):
    directory = str(tmp_path)
    paths = fill(directory)
    keep = os.path.join(directory, "physics.cpython-313.pyc")
    open(keep, "w").close()
    assert kernel_cache.check(directory)                    # (no fingerprint yet: made from who knows what)
    assert not any(os.path.exists(p) for p in paths) and os.path.exists(keep)
    fill(directory)
    assert not kernel_cache.check(directory)                # the same source: the cache stays
    assert all(os.path.exists(p) for p in paths)


def test_a_change_to_any_kernel_file_empties_the_cache(tmp_path, monkeypatch):
    directory = str(tmp_path)
    kernel_cache.check(directory)
    paths = fill(directory)
    monkeypatch.setattr(kernel_cache, "fingerprint", lambda: "after world.py changed")
    assert kernel_cache.check(directory)
    assert not any(os.path.exists(p) for p in paths)


def test_every_module_with_kernels_is_fingerprinted_and_imports_the_check():
    root = kernel_cache.ROOT
    with_kernels = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(root, "*.py"))
                          if "@njit" in open(p, encoding="utf-8").read() and not p.endswith("kernel_cache.py"))
    assert with_kernels == sorted(kernel_cache.KERNEL_MODULES)
