"""Filesystem abstraction for multi-user mode.

Provides :class:`UserFS`, a unified interface for file operations.

All I/O uses native Python (``aiofiles`` / ``os``).  In multi-user mode
workspace directories use setgid so that new files inherit their workspace's group.

After each write operation a ``sudo chown`` call fixes file ownership
so that files belong to the provisioned user, not the server process.
"""

import asyncio
import hashlib
import difflib
import os
import json
import re
import tempfile
import shutil
import stat
import subprocess
import uuid
import weakref
from collections.abc import AsyncIterable
from typing import BinaryIO

import aiofiles
import aiofiles.os
from starlette.responses import FileResponse

from open_terminal.utils.limits import CHUNK_SIZE, run_io


def file_etag(metadata: os.stat_result) -> str:
    """An opaque version of one opened inode, without reading the file."""
    version = (metadata.st_dev, metadata.st_ino, metadata.st_ctime_ns,
               metadata.st_mtime_ns, metadata.st_size)
    return '"' + hashlib.sha256(repr(version).encode()).hexdigest() + '"'


class FilePreconditionFailed(Exception):
    """The file no longer has the version opened by the editor."""


_upload_locks: weakref.WeakValueDictionary = weakref.WeakValueDictionary()


def _upload_lock(metadata, name):
    key = (metadata.st_dev, metadata.st_ino, name)
    lock = _upload_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _upload_locks[key] = lock
    return lock


class FullFileResponse(FileResponse):
    """Stream the original full response without adding HTTP range/cache semantics."""

    def set_stat_headers(self, stat_result):
        self.headers.setdefault("content-length", str(stat_result.st_size))

    async def __call__(self, scope, receive, send):
        if "accept-ranges" in self.headers:
            del self.headers["accept-ranges"]
        scope = {**scope, "headers": [(key, value) for key, value in scope.get("headers", []) if key.lower() not in (b"range", b"if-range")]}
        await super().__call__(scope, receive, send)


class TemporaryFileResponse(FullFileResponse):
    """Remove generated files even when sending the response is cancelled."""

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                os.unlink(self.path)
            except FileNotFoundError:
                pass


_LINE_BREAK = re.compile(r"\r\n|[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")


def line_range_offsets(text, start_line=None, end_line=None):
    start_boundary = (start_line or 1) - 1
    start = 0 if start_boundary == 0 else len(text)
    end = len(text)
    last_boundary = max(start_boundary, end_line or 0)
    if last_boundary:
        for number, match in enumerate(_LINE_BREAK.finditer(text), 1):
            if number == start_boundary:
                start = match.end()
            if number == end_line:
                end = match.end()
            if number >= last_boundary:
                break
    return start, end


def edit_patch(path: str, old: str, new: str) -> str | None:
    """Return the edit from *old* to *new* as a unified diff.

    The diff goes to the model too, so it is left out (None) when its lines take more space
    than the old and new file together, as in a full rewrite. Clients then show the edit
    from the request instead.
    """
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), path, path, n=3, lineterm=""))
    changes = sum(len(line) + 1 for line in lines[2:] if not line.startswith("@@"))
    return "\n".join(lines) if changes <= len(old) + len(new) else None


def text_chunks(source):
    """Yield splitlines-compatible line numbers and bounded pieces of text."""
    number = 1
    pending = ""
    for chunk in iter(lambda: source.read(CHUNK_SIZE), ""):
        chunk = pending + chunk
        pending = "\r" if chunk.endswith("\r") else ""
        if pending:
            chunk = chunk[:-1]
        start = 0
        for match in _LINE_BREAK.finditer(chunk):
            end = match.end()
            yield number, chunk[start:end]
            number += 1
            start = end
        if start < len(chunk):
            yield number, chunk[start:]
    if pending:
        yield number, pending


def _build_text_file_response(path, display_path, start_line=None, end_line=None, normalize_newlines=True):
    """Build the original JSON response on disk, including arbitrarily long lines."""
    fd, temporary = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output, open(path, encoding="utf-8", newline=None if normalize_newlines else "") as source:
            output.write('{"path":' + json.dumps(display_path) + ',"content":"')
            total = 0
            for total, chunk in text_chunks(source):
                if total >= (start_line or 1) and (end_line is None or total <= end_line):
                    output.write(json.dumps(chunk, ensure_ascii=False)[1:-1])
            output.write('","total_lines":' + str(total) + '}')
        return TemporaryFileResponse(temporary, media_type="application/json")
    except BaseException:
        os.unlink(temporary)
        raise


async def text_file_response(*args):
    task = asyncio.create_task(asyncio.to_thread(_build_text_file_response, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            response = await task
        except Exception:
            pass
        else:
            os.unlink(response.path)
        raise


class UserFS:
    """Filesystem operations scoped to an optional OS user.

    *username* is used for ownership fixups after writes (``None`` = stdlib).
    *home* is the user's home directory (default working directory).

    When *username* is set, path validation prevents access to other
    users' home directories (``/home/<other_user>/…``).
    """

    def __init__(self, username: str | None = None, home: str | None = None):
        self.username = username
        self.home = home or os.getcwd()

    # ------------------------------------------------------------------
    # Path resolution
    # ------------------------------------------------------------------

    def resolve_path(self, path: str, cwd: str | None = None) -> str:
        """Resolve *path* to an absolute path relative to the user's home.

        Absolute paths are normalised in place.  Relative paths are joined
        to *cwd* (if provided) or ``self.home`` so that they resolve against
        the session's working directory rather than the server process's
        ``os.getcwd()``.

        In multi-user mode, paths under ``/home/user`` (the server process's
        default home) are automatically rewritten to the provisioned user's
        home directory, since LLMs often hardcode that path.
        """
        if os.path.isabs(path):
            # Swap /home/user (and /home/usr, a common LLM hallucination)
            # → user's actual home when multi-user is active
            if self.username and self.home != "/home/user":
                for prefix in ("/home/user", "/home/usr"):
                    if path == prefix:
                        path = self.home
                        break
                    elif path.startswith(prefix + "/"):
                        path = self.home + path[len(prefix):]
                        break
            return os.path.normpath(path)
        return os.path.normpath(os.path.join(cwd or self.home, path))

    # ------------------------------------------------------------------
    # Path validation
    # ------------------------------------------------------------------

    def is_path_allowed(self, path: str) -> bool:
        """Return *False* if *path* is inside another user's home directory."""
        if not self.username:
            return True
        resolved = os.path.abspath(path)
        if not resolved.startswith("/home/"):
            return True
        parts = resolved.split("/")  # ['', 'home', '<user>', ...]
        if len(parts) >= 3:
            target_user_dir = parts[2]
            own_home_name = os.path.basename(self.home)
            if target_user_dir != own_home_name:
                return False
        return True

    def _check_path(self, path: str) -> None:
        """Reject paths inside another user's home directory."""
        if not self.is_path_allowed(path):
            raise PermissionError(
                f"Access denied: {os.path.abspath(path)} belongs to another user"
            )

    async def _chown(self, path: str) -> None:
        """Fix ownership of *path* to the provisioned user.

        The server uses the user's group to read and overwrite uploaded files.
        """
        if self.username:
            in_home = os.path.commonpath([os.path.realpath(path), self.home]) == self.home
            group = self.username
            if in_home and (await aiofiles.os.stat(self.home)).st_gid == os.getegid():
                group = os.getegid()
            await asyncio.to_thread(
                subprocess.run,
                ["sudo", "chown", f"{self.username}:{group}", "--", path],
                check=True, capture_output=True,
            )
            await asyncio.to_thread(
                subprocess.run,
                ["sudo", "chmod", "g+rw", path],
                check=True, capture_output=True,
            )

    async def _ensure_parents(self, path: str) -> None:
        """Create parent directories for *path* with correct permissions.

        In multi-user mode, uses ``sudo -u`` to create directories as the
        provisioned user (so creation succeeds even inside ``755`` dirs
        made by ``run_command``), then sets ``2770`` on each directory in
        the chain so the server process has group-write access.

        In single-user mode, falls back to plain ``makedirs``.
        """
        if not self.username:
            await aiofiles.os.makedirs(path, exist_ok=True)
            return
        # Create as the provisioned user to bypass 755 restrictions.
        await asyncio.to_thread(
            subprocess.run,
            ["sudo", "-u", self.username, "mkdir", "-p", path],
            check=True, capture_output=True,
        )
        # Walk upward, setting 2770 so the server process can create files in these directories.
        target = os.path.normpath(path)
        home = os.path.normpath(self.home)
        while target != home and target.startswith(home + "/"):
            await asyncio.to_thread(
                subprocess.run,
                ["sudo", "chmod", "2770", target],
                check=True, capture_output=True,
            )
            target = os.path.dirname(target)

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def open_workspace_download(self, path: str, root: str) -> BinaryIO:
        """Open a regular file inside an executor-resolved workspace root."""
        return os.fdopen(self._open_workspace_descriptor(path, root, directory=False), "rb")

    def open_workspace_directory(self, path: str, root: str) -> int:
        """Return an owned directory descriptor for a workspace-confined walk."""
        return self._open_workspace_descriptor(path, root, directory=True)

    def _open_workspace_descriptor(self, path: str, root: str, *, directory: bool) -> int:
        if not path or not os.path.isabs(root) or "\x00" in path or "\x00" in root:
            raise ValueError("Invalid workspace file path")
        if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
            raise NotImplementedError(
                "Workspace downloads require directory descriptors"
            )

        root = self.resolve_path(root)
        target = self.resolve_path(path, cwd=root)
        self._check_path(root)
        self._check_path(target)
        if os.path.commonpath((root, target)) != root:
            raise PermissionError("File is outside the selected workspace")

        # The bound root is already resolved by the executor. A replacement
        # symlink must not redirect the whole workspace after it was selected.
        if os.path.realpath(root, strict=True) != root:
            raise PermissionError("Workspace directory contains a symbolic link")
        target = os.path.realpath(target, strict=True)
        self._check_path(target)
        if os.path.commonpath((root, target)) != root:
            raise PermissionError("File is outside the selected workspace")
        if target == root and not directory:
            raise FileNotFoundError("Path is not a regular file")

        # Walk the resolved path using directory descriptors so a symlink
        # swapped in after realpath cannot redirect a subsequent open.
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        directory_fd = os.open(os.path.sep, directory_flags)
        try:
            parts = target.lstrip(os.path.sep).split(os.path.sep)
            for part in parts[:-1]:
                child_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = child_fd
            file_fd = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_DIRECTORY if directory else 0),
                dir_fd=directory_fd,
            )
            try:
                if not directory and not stat.S_ISREG(os.fstat(file_fd).st_mode):
                    raise FileNotFoundError("Path is not a regular file")
                return file_fd
            except BaseException:
                os.close(file_fd)
                raise
        finally:
            os.close(directory_fd)

    async def read(self, path: str) -> bytes:
        """Read raw bytes from *path*."""
        self._check_path(path)
        async with aiofiles.open(path, "rb") as f:
            return await f.read()

    async def read_text(self, path: str, encoding: str = "utf-8") -> str:
        """Read text from *path*."""
        self._check_path(path)
        async with aiofiles.open(path, "r", encoding=encoding, errors="strict") as f:
            return await f.read()

    async def exists(self, path: str) -> bool:
        """Check if *path* exists."""
        self._check_path(path)
        return await aiofiles.os.path.exists(path)

    async def isfile(self, path: str) -> bool:
        """Check if *path* is a regular file."""
        self._check_path(path)
        return await aiofiles.os.path.isfile(path)

    async def isdir(self, path: str) -> bool:
        """Check if *path* is a directory."""
        self._check_path(path)
        return await aiofiles.os.path.isdir(path)

    async def stat(self, path: str) -> dict:
        """Return size, mtime, and type for *path*."""
        self._check_path(path)
        s = await aiofiles.os.stat(path)
        return {
            "size": s.st_size,
            "modified": s.st_mtime,
            "type": "directory" if os.path.isdir(path) else "file",
            "writable": self._is_writable_sync(path),
        }

    def _is_writable_sync(self, path: str) -> bool:
        if not self.is_path_allowed(path):
            return False
        try:
            if os.statvfs(path).f_flag & getattr(os, "ST_RDONLY", 0):
                return False
        except (AttributeError, OSError):
            pass
        try:
            return os.access(path, os.W_OK, effective_ids=True)
        except (TypeError, OSError, NotImplementedError, AttributeError):
            return os.access(path, os.W_OK)

    async def is_writable(self, path: str) -> bool:
        """Return whether the current process can write to *path*."""
        return await asyncio.to_thread(self._is_writable_sync, path)

    async def listdir(self, path: str) -> list[dict]:
        """List contents with type, size, modification/creation times, and writability."""
        self._check_path(path)
        def _list_sync():
            entries = []
            with os.scandir(path) as children:
                for child in children:
                    full = child.path
                    if not self.is_path_allowed(full) or not self.is_path_allowed(os.path.realpath(full)):
                        continue
                    try:
                        info = child.stat()
                        entries.append({
                            "name": child.name,
                            "type": "directory" if stat.S_ISDIR(info.st_mode) else "file",
                            "size": info.st_size,
                            "modified": info.st_mtime,
                            "created": getattr(info, "st_birthtime", info.st_ctime if os.name == "nt" else None),
                            "writable": self._is_writable_sync(full),
                        })
                    except OSError:
                        continue
            entries.sort(key=lambda entry: entry["name"])
            # Python's Unix stat lacks birth time on Linux; ask GNU stat in batches.
            if entries and entries[0]["created"] is None:
                for offset in range(0, len(entries), 256):
                    batch = entries[offset:offset + 256]
                    try:
                        result = subprocess.run(
                            ["stat", "-L", r"--printf=%n\0%.9W\0", "--", *[e["name"] for e in batch]],
                            cwd=path, capture_output=True, timeout=10,
                            env={**os.environ, "LC_ALL": "C"},
                        )
                        if result.returncode and not result.stdout:
                            break
                        fields = result.stdout.split(b"\0")
                        created = dict(zip(fields[::2], fields[1::2]))
                        for entry in batch:
                            entry["created"] = float(created.get(os.fsencode(entry["name"]), b"0")) or None
                    except (OSError, subprocess.TimeoutExpired, ValueError):
                        break
            return entries
        return await run_io(_list_sync)

    async def walk(self, path: str) -> list[tuple[str, list[str], list[str]]]:
        """Walk directory tree. Returns list of (dirpath, dirnames, filenames).

        In multi-user mode, directories belonging to other users are pruned
        so their contents are never yielded.
        """
        self._check_path(path)
        def _walk_filtered():
            result = []
            for dirpath, dirnames, filenames in os.walk(path):
                # Prune directories belonging to other users (in-place
                # modification prevents os.walk from descending into them).
                dirnames[:] = [
                    d for d in dirnames
                    if self.is_path_allowed(os.path.join(dirpath, d))
                ]
                filenames = [
                    f for f in filenames
                    if self.is_path_allowed(os.path.join(dirpath, f))
                ]
                result.append((dirpath, dirnames, filenames))
            return result
        return await run_io(_walk_filtered)

    # ------------------------------------------------------------------
    # Write operations (native Python + chown for correct ownership)
    # ------------------------------------------------------------------

    async def write(self, path: str, content: str, encoding: str = "utf-8") -> None:
        """Write text *content* to *path*, creating parent dirs."""
        self._check_path(path)
        parent = os.path.dirname(path)
        if parent:
            await self._ensure_parents(parent)
        async with aiofiles.open(path, "w", encoding=encoding) as f:
            await f.write(content)
        await self._chown(path)

    async def write_bytes(self, path: str, data: bytes) -> None:
        """Write raw *data* to *path*, creating parent dirs."""
        self._check_path(path)
        parent = os.path.dirname(path)
        if parent:
            await self._ensure_parents(parent)
        async with aiofiles.open(path, "wb") as f:
            await f.write(data)
        await self._chown(path)

    async def write_chunks(self, path: str, chunks: AsyncIterable[bytes], *, overwrite: bool = True) -> int:
        """Publish complete chunks atomically; overwrite=False requires an absent target."""
        size, _ = await self._write_chunks(path, chunks, overwrite=overwrite)
        return size

    async def replace_workspace_chunks(self, path: str, chunks: AsyncIterable[bytes], *, root: str, if_match: str) -> tuple[int, str]:
        """Conditionally replace a confined file; serialize this process's uploads.

        External writers do not share this lock. Their changes are detected at
        the final stat check, but stat+rename is not a filesystem-wide CAS.
        """
        return await self._write_chunks(path, chunks, root=root, if_match=if_match)

    async def _write_chunks(self, path, chunks, *, overwrite=True, root=None, if_match=None):
        self._check_path(path)
        parent = os.path.dirname(path)
        conditional = if_match is not None
        directory_fd = None
        if conditional:
            if not root:
                raise ValueError("Conditional uploads require a workspace root")
            try:
                directory_fd = self.open_workspace_directory(parent, root)
            except (FileNotFoundError, NotADirectoryError) as error:
                raise FilePreconditionFailed() from error
            # All subsequent staging and replacement use this captured parent,
            # including chown's subprocess (whose /proc/self is a different PID).
            parent = f"/proc/{os.getpid()}/fd/{directory_fd}"
            path = os.path.join(parent, os.path.basename(path))
        elif parent:
            await self._ensure_parents(parent)
        temporary = os.path.join(parent, f".upload-{uuid.uuid4().hex}")

        def metadata():
            try:
                current = os.stat(path, follow_symlinks=not conditional)
            except FileNotFoundError:
                current = None
            if conditional:
                if current is not None and not stat.S_ISREG(current.st_mode):
                    raise PermissionError("Conditional upload target must be a regular file")
                if current is None or not (if_match.strip() == "*" or file_etag(current) in
                        [tag.strip() for tag in if_match.split(",") if not tag.strip().startswith("W/")]):
                    raise FilePreconditionFailed()
            return current

        try:
            previous = metadata()
            if previous is not None and not await asyncio.to_thread(self._is_writable_sync, path):
                raise PermissionError("File is not writable")
            lock = _upload_lock(os.stat(parent or "."), os.path.basename(path))
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            os.close(descriptor)
            size = 0
            async with aiofiles.open(temporary, "wb") as output:
                async for chunk in chunks:
                    await output.write(chunk)
                    size += len(chunk)
            if previous is not None:
                await asyncio.to_thread(os.chmod, temporary, stat.S_IMODE(previous.st_mode))
            await self._chown(temporary)
            async with lock:
                if conditional:
                    metadata()
                if overwrite:
                    os.replace(temporary, path)
                else:
                    os.link(temporary, path)
                version = file_etag(os.stat(path)) if conditional else None
            return size, version
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            if directory_fd is not None:
                os.close(directory_fd)

    async def mkdir(self, path: str) -> None:
        """Create directory *path* and parents."""
        self._check_path(path)
        await self._ensure_parents(path)

    async def remove(self, path: str) -> None:
        """Remove *path* (file or directory)."""
        self._check_path(path)
        if os.path.isdir(path):
            await asyncio.to_thread(shutil.rmtree, path)
        else:
            await aiofiles.os.remove(path)

    async def move(self, source: str, destination: str) -> None:
        """Move *source* to *destination*."""
        self._check_path(source)
        self._check_path(destination)
        await asyncio.to_thread(shutil.move, source, destination)
        await self._chown(destination)
