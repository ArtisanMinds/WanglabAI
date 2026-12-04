"""Incremental filesystem searches with disk-backed Git and ripgrep results."""
from contextlib import contextmanager
import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile

from fastapi import HTTPException

from open_terminal.utils.limits import CHUNK_SIZE


def walk_entries(fs, root, show_hidden=True):
    for directory, dirs, files in os.walk(root):
        dirs[:] = [name for name in sorted(dirs)
                   if (show_hidden or not name.startswith("."))
                   and fs.is_path_allowed(os.path.join(directory, name))]
        for name, kind in sorted([(name, "directory") for name in dirs] + [(name, "file") for name in files]):
            path = os.path.join(directory, name)
            if (show_hidden or not name.startswith(".")) and fs.is_path_allowed(path):
                yield path, kind


def _nul_records(source):
    pending = b""
    while chunk := source.read(CHUNK_SIZE):
        records = (pending + chunk).split(b"\0")
        pending = records.pop()
        yield from records
    if pending:
        yield pending


@contextmanager
def disk_database():
    with tempfile.TemporaryDirectory() as directory:
        db = sqlite3.connect(os.path.join(directory, "search.sqlite"))
        try:
            db.execute("PRAGMA cache_size = -1024")
            db.execute("PRAGMA temp_store = FILE")
            yield db
        finally:
            db.close()


def search_entries(fs, root, show_hidden=False, *, git_files_as_files=False):
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(
                ["git", "-C", root, "ls-files", "-co", "--exclude-standard", "-z", "--", "."],
                stdout=output, stderr=subprocess.DEVNULL,
            )
        except OSError:
            result = None
        if result is None or result.returncode:
            yield from walk_entries(fs, root, show_hidden)
            return
        output.seek(0)
        with disk_database() as db:
            db.execute("CREATE TABLE entries (path BLOB PRIMARY KEY)")
            for raw in _nul_records(output):
                rel = os.fsdecode(raw)
                if not show_hidden and any(part.startswith(".") for part in rel.replace("\\", "/").split("/")):
                    continue
                path = os.path.normpath(os.path.join(root, rel))
                if not fs.is_path_allowed(path):
                    continue
                leaf = path
                while path != root and path.startswith(root.rstrip(os.sep) + os.sep):
                    if fs.is_path_allowed(path):
                        cursor = db.execute("INSERT OR IGNORE INTO entries VALUES (?)", (os.fsencode(path),))
                        if cursor.rowcount:
                            kind = "file" if git_files_as_files and path == leaf else "directory" if os.path.isdir(path) else "file"
                            yield path, kind
                    path = os.path.dirname(path)


@contextmanager
def matching_files(query, root, show_hidden):
    """Use rg's ignore rules without its potentially enormous JSON submatch arrays."""
    rg = shutil.which("rg")
    if not rg:
        yield None
        return
    with tempfile.TemporaryFile() as output:
        args = [rg, "--files-with-matches", "--null", "--no-messages", "--fixed-strings", "--ignore-case"]
        if show_hidden:
            args.append("--hidden")
        try:
            result = subprocess.run([*args, "--", query, root], stdout=output, stderr=subprocess.DEVNULL)
        except OSError:
            result = None
        if result is None or result.returncode not in (0, 1):
            yield None
            return
        output.seek(0)
        with disk_database() as db:
            db.execute("CREATE TABLE matches (path BLOB PRIMARY KEY)")
            db.executemany("INSERT OR IGNORE INTO matches VALUES (?)",
                           ((os.fsencode(os.path.normpath(os.fsdecode(raw))),) for raw in _nul_records(output)))
            yield lambda path: db.execute("SELECT 1 FROM matches WHERE path = ?", (os.fsencode(path),)).fetchone() is not None


def ranked_page(candidates, offset, limit):
    # Deep pagination must not keep offset + limit full-content matches in RAM.
    with disk_database() as db:
        db.execute("CREATE TABLE results (score INTEGER, length INTEGER, name TEXT, payload TEXT)")
        total = 0
        for score, length, name, result in candidates:
            db.execute("INSERT INTO results VALUES (?, ?, ?, ?)", (score, length, name, json.dumps(result)))
            total += 1
        rows = db.execute("SELECT payload FROM results ORDER BY score, length, name, rowid LIMIT ? OFFSET ?", (limit, offset))
        return {"results": [json.loads(row[0]) for row in rows],
                "next_offset": offset + limit if total > offset + limit else None}


async def search_workspace(fs, root, query, excluded_paths, show_hidden, respect_gitignore,
                           limit=512, max_entries=100000, timeout=30, request=None):
    """Port DSH workspace-files/search.ts discovery into the filesystem's execution world."""
    import re

    def exclusion(path):
        literal = re.sub(r"([\\*?\[\]{}!])", r"\\\1", path)
        return "--glob=!" + ("/" if "/" in path else "") + literal

    args = ["rg", "--files", "--sort=path", "--null", "--path-separator=/"]
    if show_hidden:
        args.append("--hidden")
    if not respect_gitignore:
        args.append("--no-ignore")
    args.extend(exclusion(path) for path in [".git", ".svn", ".hg", ".bzr", ".jj", ".sl", *excluded_paths])
    try:
        process = await asyncio.create_subprocess_exec(
            *args, cwd=root, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise HTTPException(502, "Could not launch workspace file search") from exc

    entries = {}
    needle = query.lower()
    by_path = "/" in query
    stderr = bytearray()

    def admit(path, kind):
        name = path.rsplit("/", 1)[-1]
        if needle in (path if by_path else name).lower():
            entries[path] = {"path": path, "type": kind}

    async def read_stderr():
        while chunk := await process.stderr.read(CHUNK_SIZE):
            stderr.extend(chunk[:max(0, 65536 - len(stderr))])

    async def collect():
        listed = 0
        stopped = False
        while True:
            try:
                raw = await process.stdout.readuntil(b"\0")
            except asyncio.IncompleteReadError:
                break
            if listed == max_entries:
                stopped = True
                break
            path = os.fsdecode(raw[:-1])
            listed += 1
            if not fs.is_path_allowed(os.path.realpath(os.path.join(root, path))):
                continue
            admit(path, "file")
            end = path.rfind("/")
            while end != -1:
                admit(path[:end], "directory")
                end = path.rfind("/", 0, end)
        if stopped:
            await stop()
        else:
            await process.wait()
        if not stopped and process.returncode not in (0, 1, 2):
            raise HTTPException(502, "Workspace file search failed: " + stderr.decode(errors="replace").strip())
        matches = sorted(entries.values(), key=lambda entry: (entry["path"].count("/"), entry["path"]))
        return {"matches": matches[:limit], "truncated": len(matches) > limit,
                "incomplete": stopped or process.returncode == 2}

    async def stop():
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 0.3)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        # Drain pipes before waiting: a full stdout transport can delay wait().
        while await process.stdout.read(CHUNK_SIZE):
            pass
        await process.wait()

    async def disconnected():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    diagnostic = asyncio.create_task(read_stderr())
    task = asyncio.create_task(collect())
    disconnect = asyncio.create_task(disconnected()) if request else None
    try:
        done, _ = await asyncio.wait(
            {task, disconnect} if disconnect else {task}, timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if not done:
            raise HTTPException(408, "Workspace file search timed out")
        if disconnect and disconnect in done:
            raise HTTPException(499, "Workspace file search cancelled")
        result = await task
        await diagnostic
        return result
    finally:
        task.cancel()
        if disconnect:
            disconnect.cancel()
        await asyncio.gather(*([task, disconnect] if disconnect else [task]), return_exceptions=True)
        await stop()
        await diagnostic
