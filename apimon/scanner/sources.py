from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from apimon.scanner.models import ScanError, SourceFile, SourceLimits

IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "vendor",
    "venv",
    ".venv",
    "env",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "coverage",
    "htmlcov",
    "target",
    "bin",
    "obj",
    ".idea",
    ".vscode",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "site-packages",
    "bower_components",
}

BINARY_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".svgz",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".tgz",
    ".7z",
    ".rar",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".bin",
    ".o",
    ".a",
    ".class",
    ".jar",
    ".war",
    ".pyc",
    ".pyo",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
    ".mp3",
    ".mp4",
    ".mov",
    ".avi",
    ".wav",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".lock",
}

MAX_TEXT_BYTES = 512 * 1024  # never decode more than this per file


def _looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:4096]


def iter_source_files(root: Path, limits: SourceLimits | None = None) -> Iterator[SourceFile]:
    limits = limits or SourceLimits()
    root = root.resolve()
    total_bytes = 0
    count = 0
    skipped = 0
    for current, dirs, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        rel_dir = current_path.relative_to(root)
        depth = 0 if str(rel_dir) == "." else len(rel_dir.parts)
        if depth >= limits.max_depth:
            dirs[:] = []
            skipped += len(filenames)
            continue
        dirs[:] = sorted(
            d for d in dirs if d not in IGNORED_DIRS and not (current_path / d).is_symlink()
        )
        for filename in sorted(filenames):
            file_path = current_path / filename
            if file_path.is_symlink():
                skipped += 1
                continue
            rel_path = file_path.relative_to(root).as_posix()
            suffix = file_path.suffix.lower()
            if suffix in BINARY_EXTENSIONS:
                skipped += 1
                continue
            try:
                stat_result = file_path.stat()
            except OSError:
                skipped += 1
                continue
            if stat_result.st_size > limits.max_file_bytes:
                skipped += 1
                continue
            count += 1
            if count > limits.max_files:
                raise ScanError(f"Repository exceeds the {limits.max_files} file scan limit")
            total_bytes += stat_result.st_size
            if total_bytes > limits.max_total_bytes:
                raise ScanError(f"Repository exceeds the {limits.max_total_bytes} byte scan limit")
            try:
                with file_path.open("rb") as handle:
                    raw = handle.read(MAX_TEXT_BYTES)
            except OSError:
                skipped += 1
                continue
            if _looks_binary(raw):
                skipped += 1
                continue
            text = raw.decode("utf-8", errors="ignore")
            yield SourceFile(
                rel_path=rel_path,
                abs_path=str(file_path),
                size=stat_result.st_size,
                text=text,
            )


def _safe_extract_zip(archive: Path, destination: Path, limits: SourceLimits) -> None:
    try:
        zf = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ScanError("The uploaded archive is not a valid ZIP file") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_zip_entries:
            raise ScanError("Archive contains too many entries")
        total = 0
        root = destination.resolve()
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
                raise ScanError("Archive contains an unsafe absolute path")
            parts = [part for part in raw_name.split("/") if part not in ("", ".")]
            if any(part == ".." for part in parts):
                raise ScanError("Archive contains a path traversal entry")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ScanError("Archive contains a symbolic link")
            if info.flag_bits & 0x1:
                raise ScanError("Archive contains encrypted entries")
            total += info.file_size
            if total > limits.max_zip_uncompressed:
                raise ScanError("Archive uncompressed size exceeds the safety limit")
            target = (root / Path(*parts)).resolve() if parts else root
            if target != root and root not in target.parents:
                raise ScanError("Archive contains an unsafe path")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=64 * 1024)


def _github_clone_url(source_ref: str, token: str | None) -> str:
    parsed = urlparse(source_ref)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"github.com", "www.github.com"}:
        raise ScanError("Only GitHub repository URLs (https://github.com/owner/repo) are supported")
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise ScanError("GitHub URL must point to a repository, for example https://github.com/acme/orders-api")
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if token:
        credentials = f"x-access-token:{token}@"
    else:
        credentials = ""
    return f"https://{credentials}github.com/{owner}/{repo}.git"


def _sanitize_git_error(message: str, token: str | None) -> str:
    text = message or "git clone failed"
    if token:
        text = text.replace(token, "[REDACTED]")
    text = re.sub(r"https://[^@\s]+@", "https://", text)
    return text.strip()[:500]


def _clone_github(source_ref: str, destination: Path, *, token: str | None, branch: str | None, limits: SourceLimits) -> None:
    clone_url = _github_clone_url(source_ref, token)
    env = os.environ.copy()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_ASKPASS": "echo",
            "GCM_INTERACTIVE": "never",
        }
    )
    command = [
        "git",
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-tags",
        "--no-recurse-submodules",
        "-c",
        "protocol.file.allow=never",
        "-c",
        "core.symlinks=false",
        "-c",
        "core.hooksPath=/dev/null",
    ]
    if branch:
        command += ["--branch", branch]
    command += ["--", clone_url, str(destination)]
    try:
        completed = subprocess.run(
            command,
            env=env,
            capture_output=True,
            text=True,
            timeout=limits.clone_timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ScanError("git is not installed or not available on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ScanError(f"Repository clone timed out after {limits.clone_timeout} seconds") from exc
    if completed.returncode != 0:
        detail = _sanitize_git_error(completed.stderr or completed.stdout, token)
        if "Authentication failed" in detail or "could not read Username" in detail or "Repository not found" in detail:
            raise ScanError("Could not access the repository. Check the URL, branch, and access token.")
        raise ScanError(f"Repository clone failed: {detail}")
    # Remove VCS metadata before scanning; it is never needed.
    git_dir = destination / ".git"
    if git_dir.exists():
        shutil.rmtree(git_dir, ignore_errors=True)


@contextmanager
def acquire_source(
    source_ref: str,
    *,
    github_token: str | None = None,
    branch: str | None = None,
    limits: SourceLimits | None = None,
) -> Iterator[Path]:
    """Yield a read-only scan root for a local folder, ZIP file, or GitHub URL."""
    limits = limits or SourceLimits()
    if not source_ref or not source_ref.strip():
        raise ScanError("A repository URL, local folder, or ZIP file is required")
    source_ref = source_ref.strip()

    if source_ref.startswith(("http://", "https://")):
        with tempfile.TemporaryDirectory(prefix="apimon-scan-") as temp_dir:
            destination = Path(temp_dir) / "repo"
            _clone_github(source_ref, destination, token=github_token, branch=branch, limits=limits)
            yield destination
        return

    local_path = Path(source_ref).expanduser()
    if not local_path.exists():
        raise ScanError("Source path does not exist")
    if local_path.is_file():
        if local_path.suffix.lower() != ".zip":
            raise ScanError("Only ZIP archives are supported as file sources")
        with tempfile.TemporaryDirectory(prefix="apimon-zip-") as temp_dir:
            destination = Path(temp_dir) / "repo"
            destination.mkdir(parents=True, exist_ok=True)
            _safe_extract_zip(local_path, destination, limits)
            yield destination
        return
    if local_path.is_dir():
        yield local_path.resolve()
        return
    raise ScanError("Unsupported source type")
