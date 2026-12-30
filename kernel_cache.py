"""Keeping numba's cache of compiled kernels in step with their source. No pygame.

numba keeps each compiled function (cache=True) and only compiles it again when the file it is in changes. A kernel
that calls one in another file (physics._can_stand calls world.span_at, zombies._crowd calls physics._can_stand...)
keeps the callee as it was compiled into it, so a change to the callee alone goes unseen and the game runs the old
code. check() is run before any kernel is (raykernel imports it, and every module with kernels imports raykernel,
itself or through world): when the kernels' source is not what the cache was made from, the whole cache is emptied,
and the next start compiles everything again (some seconds). From the source the fingerprint is the kernel files'
contents; in a built program, which cannot change under it, its version.
"""
import glob
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
KERNEL_MODULES = ("particles", "pathing", "physics", "projectiles", "raykernel", "raylight", "raypitch", "raytilt",
                  "tracers", "world", "zombies")       # every module with numba kernels (@njit)
FINGERPRINT_FILE = "kernels.fingerprint"


def cache_dir():
    """Where numba keeps its cache: NUMBA_CACHE_DIR when set (a built program), else __pycache__ beside the source."""
    return os.environ.get("NUMBA_CACHE_DIR") or os.path.join(ROOT, "__pycache__")


def fingerprint():
    """What the cache has to have been made from: a hash of the kernel files, or the built program's version."""
    digest = hashlib.sha1()
    for name in KERNEL_MODULES:
        path = os.path.join(ROOT, name + ".py")
        if getattr(sys, "frozen", False) or not os.path.exists(path):
            from version import VERSION
            return f"version {VERSION}"
        with open(path, "rb") as source:
            digest.update(name.encode() + b"\0" + source.read() + b"\0")
    return digest.hexdigest()


def check(directory=None):
    """Empty numba's cache (its .nbi index and .nbc code files, in `directory` or cache_dir()) when it was made from
    other kernel source than there is now, and note what it is made from from now on. True if it was emptied."""
    directory = directory or cache_dir()
    marker = os.path.join(directory, FINGERPRINT_FILE)
    now = fingerprint()
    try:
        with open(marker, encoding="utf-8") as f:
            if f.read().strip() == now:
                return False
    except OSError:
        pass
    for path in glob.glob(os.path.join(directory, "**", "*.nb[ic]"), recursive=True):
        try:
            os.remove(path)
        except OSError:
            pass                        # (in use or gone: numba compiles again if it cannot load it)
    try:
        os.makedirs(directory, exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(now)
    except OSError:
        pass                            # (a cache that cannot be written to is never stale either)
    return True
