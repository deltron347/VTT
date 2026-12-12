"""Whisper model discovery and download (Hugging Face cache)."""
import os
from typing import Callable

from . import config


class ModelMissing(Exception):
    """The model is not downloaded yet."""


def repo_id(name: str) -> str:
    from faster_whisper.utils import _MODELS
    if name not in config.MODELS or name not in _MODELS:
        raise ValueError(f"unknown model: {name}")
    return _MODELS[name]


def is_downloaded(name: str, cache_dir=None) -> bool:
    import huggingface_hub
    repo = repo_id(name)
    try:
        path = huggingface_hub.snapshot_download(
            repo, local_files_only=True, cache_dir=cache_dir)
    except Exception:
        return False
    return os.path.exists(os.path.join(path, "model.bin"))


def downloaded(names=config.MODELS, cache_dir=None) -> list:
    return [n for n in names if is_downloaded(n, cache_dir)]


def download(name: str, progress: Callable[[int, int], None]) -> str:
    """Download a model; progress gets cumulative (done, total) summed over the byte bars.

    Use only the ratio done/total (show a percentage): huggingface_hub may report the same
    bytes on more than one bar, so the absolute counts can be double-counted.
    """
    import huggingface_hub
    from tqdm.auto import tqdm

    bars = {}

    def report():
        done = sum(b.n for b in bars.values())
        total = sum(b.total or 0 for b in bars.values())
        progress(int(done), int(total))

    class Bar(tqdm):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            if kw.get("unit") == "B":
                bars[id(self)] = self
                report()

        def update(self, n=1):
            r = super().update(n)
            if id(self) in bars:
                report()
            return r

    return huggingface_hub.snapshot_download(repo_id(name), tqdm_class=Bar)
