"""Integrity-pinned assets. Nothing is downloaded at import or demo time."""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    sha256: str

    @property
    def path(self) -> Path:
        root = os.getenv("CAUSALHARNESS_CACHE") or Path.home() / ".cache" / "causalharness"
        return Path(root) / self.name

    def read(self) -> bytes:
        if not self.path.is_file():
            raise ValueError(f"Missing {self.name}. Run causalharness setup first.")
        content = self.path.read_bytes()
        if hashlib.sha256(content).hexdigest() != self.sha256:
            raise ValueError(f"Checksum mismatch for {self.name}. Run causalharness setup again.")
        return content

    def install(self) -> Path:
        if self.path.exists():
            try:
                self.read()
                return self.path
            except ValueError:
                pass
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as fp:
            tmp = Path(fp.name)
        try:
            with httpx.stream("GET", self.url, follow_redirects=True, timeout=60) as response:
                response.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in response.iter_bytes():
                        f.write(chunk)
                        if f.tell() > 25_000_000:
                            raise ValueError("Download exceeds size cap")
            if hashlib.sha256(tmp.read_bytes()).hexdigest() != self.sha256:
                raise ValueError(f"Checksum mismatch for {self.name}")
            tmp.replace(self.path)
            return self.path
        finally:
            tmp.unlink(missing_ok=True)


PYTHON = Asset(
    "python-3.15.2-wasi.zip",
    "https://github.com/brettcannon/cpython-wasi-build/releases/download/"
    "v3.15.2/python-3.15.2-wasi_sdk-33.zip",
    "b8a63559c56760bbdc310dedb74fd69d10bcbafae26b705bea0ad353ad256888",
)
