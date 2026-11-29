"""Run Library TeX jobs for the unprivileged WebUI over a Unix socket."""
import asyncio
from contextlib import asynccontextmanager, suppress
import errno
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import posixpath
import pwd
import re
import shutil
import socket
import stat
import time
import uuid

from aiohttp import web
import aiodocker
from aiodocker.exceptions import DockerError


log = logging.getLogger(__name__)
FREE_SPACE_RESERVE = 256 * 1024**2
AUX_CACHE_BYTES = 64 * 1024**2
AUX_CACHE_TOTAL_BYTES = 2 * 1024**3
AUX_CACHE_MAX_AGE = 7 * 24 * 60 * 60
# Limits are ceilings, not reservations: each job's container exists only while it runs.
# TeX is single-threaded, so throughput comes from concurrent jobs; the ceilings leave room
# for large figures, bibliographies and helper processes. /tmp counts against memory.
TEX_MEMORY = 16 * 1024**3
COMPILE_DEADLINE = 300
SYNCTEX_DEADLINE = 8
# The locator mounts the WebUI's retained maps here; synctex resolves their recorded inputs from it.
SYNCTEX_ROOT = "/sources"


def valid_entry(entry):
    return (isinstance(entry, str) and len(entry) <= 240 and entry.lower().endswith(".tex")
            and all(re.fullmatch(r"[\w][\w .-]*", part) and not part.endswith((" ", "."))
                    for part in entry.split("/")))


def prepare_root(path):
    # Docker resolves bind sources on the host. Every ancestor must be stable
    # and the configured absolute path must match inside the control plane.
    if not path.is_absolute():
        raise ValueError(f"TeX path must be absolute: {path}")
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            raise ValueError(f"Unsafe TeX path: {parent}")
    path.mkdir(mode=0o755, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
        raise ValueError(f"Unsafe TeX path: {path}")


class Broker:
    def __init__(self, docker, image, staging, uid, gid, concurrency):
        self.docker = docker
        self.image = image
        self.staging = staging
        self.uid = uid
        self.gid = gid
        self.slots = asyncio.Semaphore(concurrency)
        self.jobs = {}
        self.removals = {}
        self.aux_cache = staging / "aux-cache"
        self.aux_cache.mkdir(mode=0o700, exist_ok=True)
        self.locator = None
        self.locator_lock = asyncio.Lock()

    def app_directory(self, path):
        path.mkdir(mode=0o700)
        os.chown(path, self.uid, self.gid)

    async def allocate(self, request):
        job_id = uuid.uuid4().hex
        job = self.staging / job_id
        job.mkdir(mode=0o750)
        try:
            os.chown(job, 0, self.gid)
            self.app_directory(job / "sources")
            self.app_directory(job / "output")
        except OSError:
            shutil.rmtree(job)
            raise
        self.jobs[job_id] = None
        return web.json_response({"job_id": job_id})

    async def remove_job(self, job_id, task):
        if task is not None:
            if not task.done() and not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        try:
            await asyncio.to_thread(shutil.rmtree, self.staging / job_id)
        finally:
            self.removals.pop(job_id)

    async def cleanup_job(self, job_id):
        if job_id in self.jobs:
            task = self.jobs.pop(job_id)
            self.removals[job_id] = asyncio.create_task(self.remove_job(job_id, task))
        if job_id in self.removals:
            await asyncio.shield(self.removals[job_id])

    async def delete(self, request):
        # Cleanup continues while the caller waits, including on socket disconnect.
        await self.cleanup_job(request.match_info["job_id"])
        return web.Response(status=204)

    async def image_id(self, request):
        image = await self.docker.images.inspect(self.image)
        return web.json_response({"image_id": image["Id"]})

    def container_config(self, **options):
        return {
            "Image": self.image, "User": f"{self.uid}:{self.gid}", "NetworkDisabled": True,
            "HostConfig": {
                "NetworkMode": "none", "ReadonlyRootfs": True, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges"], "Memory": TEX_MEMORY, "MemorySwap": TEX_MEMORY,
                "NanoCpus": 8_000_000_000, "PidsLimit": 512,
                "Tmpfs": {"/tmp": "rw,nosuid,nodev,noexec,size=4g,mode=1777"}, "LogConfig": {"Type": "none"},
                **options.pop("host", {}),
            },
            **options,
        }

    @asynccontextmanager
    async def container(self, **options):
        creating = asyncio.create_task(self.docker.containers.create(self.container_config(**options)))
        try:
            container = await asyncio.shield(creating)
        except asyncio.CancelledError:
            await (await creating).delete(force=True)
            raise
        try:
            await container.start()
            yield container
        finally:
            await container.delete(force=True)

    def restore_aux(self, job, cache):
        directory = job / "cache"
        directory.mkdir(mode=0o755)
        with suppress(FileNotFoundError):
            os.link(self.aux_cache / f"{cache}.tar", directory / "aux.tar", follow_symlinks=False)
            os.utime(self.aux_cache / f"{cache}.tar")

    def store_aux(self, job, cache):
        # Keep the previous usable auxiliary state if the compiler could not replace it.
        target = self.aux_cache / f"{cache}.tar"
        try:
            source = os.open(job / "output" / "aux.tar", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return
        with os.fdopen(source, "rb") as archive:
            info = os.fstat(archive.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid or info.st_nlink != 1
                    or info.st_size > AUX_CACHE_BYTES):
                return
            partial = self.aux_cache / f".{cache}.{uuid.uuid4().hex}"
            try:
                with partial.open("xb") as output:
                    shutil.copyfileobj(archive, output)
                partial.chmod(0o644)
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        self.prune_aux()

    def prune_aux(self):
        expires = time.time() - AUX_CACHE_MAX_AGE
        retained = []
        for path in self.aux_cache.glob("*.tar"):
            with suppress(FileNotFoundError):
                info = path.stat()
                retained.append((info.st_mtime, info.st_size, path))
        total = 0
        for modified, size, path in sorted(retained, reverse=True):
            if modified < expires or total + size > AUX_CACHE_TOTAL_BYTES:
                path.unlink(missing_ok=True)
            else:
                total += size

    async def run_job(self, job, command, cache=None):
        mounts = [
            {"Type": "bind", "Source": str(job / name), "Target": "/" + name, "ReadOnly": readonly}
            for name, readonly in (("sources", True), ("output", False), *((("cache", True),) if cache else ()))
        ]
        if cache:
            await asyncio.to_thread(self.restore_aux, job, cache)
        async with self.slots, asyncio.timeout(COMPILE_DEADLINE), self.container(Cmd=command, host={"Mounts": mounts}) as container:
            waiting = asyncio.create_task(container.wait())
            try:
                while not (await asyncio.wait({waiting}, timeout=1))[0]:
                    self.check_space(job)
                self.check_space(job)
                if waiting.result()["StatusCode"]:
                    await self.raise_failure(container)
                if cache:
                    await asyncio.to_thread(self.store_aux, job, cache)
                return (await container.show())["Image"]
            finally:
                if not waiting.done():
                    waiting.cancel()
                    with suppress(asyncio.CancelledError):
                        await waiting

    @staticmethod
    async def raise_failure(container):
        if (await container.show())["State"].get("OOMKilled"):
            raise web.HTTPBadGateway(text="TeX ran out of memory")
        raise web.HTTPBadGateway(text="TeX tool failed")

    @staticmethod
    def check_space(job):
        if shutil.disk_usage(job).free < FREE_SPACE_RESERVE:
            raise web.HTTPInsufficientStorage(text="Not enough temporary storage to compile this project")

    async def start_job(self, job_id, command, cache=None):
        if not isinstance(job_id, str) or job_id not in self.jobs:
            raise web.HTTPNotFound(text="TeX job not found")
        if self.jobs[job_id] is not None:
            raise web.HTTPConflict(text="TeX job has already started")
        task = asyncio.create_task(self.run_job(self.staging / job_id, command, cache))
        self.jobs[job_id] = task
        image = await asyncio.shield(task)
        return web.json_response({"image_id": image})

    async def compile(self, request):
        payload = await request.json()
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest(text="Invalid TeX tool data")
        entry = payload.get("entry")
        if not valid_entry(entry):
            raise web.HTTPBadRequest(text="Choose a TeX source file")
        cache = payload.get("cache")
        if cache is not None and not (isinstance(cache, str) and re.fullmatch(r"[a-f0-9]{64}", cache)):
            raise web.HTTPBadRequest(text="Invalid TeX tool data")
        return await self.start_job(payload.get("job_id"), ["compile", entry], cache)

    async def locator_container(self):
        """One idle sandbox runs every SyncTeX lookup, so a lookup costs an exec instead of a container."""
        async with self.locator_lock:
            if self.locator is None:
                name = "wanglab-library-tex-locate-" + hashlib.sha256(str(self.staging).encode()).hexdigest()[:12]
                try:
                    # A killed broker or a removed locator leaves this name behind.
                    await self.docker.containers.container(name).delete(force=True)
                except DockerError as error:
                    if error.status != 404:
                        raise
                mounts = [{"Type": "bind", "Source": str(self.staging / "previews"), "Target": SYNCTEX_ROOT,
                           "ReadOnly": True}]
                container = await self.docker.containers.create(
                    self.container_config(Entrypoint=["sleep", "infinity"], host={"Mounts": mounts}), name=name)
                await container.start()
                self.locator = container
            return self.locator

    async def run_synctex(self, command):
        locator = await self.locator_container()
        try:
            process = await locator.exec(["timeout", str(SYNCTEX_DEADLINE), "synctex", *command, "-d", SYNCTEX_ROOT],
                                         stderr=False, workdir=SYNCTEX_ROOT)
            output = bytearray()
            async with process.start(detach=False) as stream:
                while message := await stream.read_out():
                    output += message.data
            exit_code = (await process.inspect())["ExitCode"]
        except DockerError:
            # The locator was stopped or removed; the next lookup starts another.
            if self.locator is locator:
                self.locator = None
            raise
        if exit_code:
            raise web.HTTPBadGateway(text="TeX tool failed")
        return output.decode("utf-8", "replace")

    async def sync(self, request):
        payload = await request.json()
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest(text="Invalid SyncTeX request")
        key = payload.get("key")
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key):
            raise web.HTTPBadRequest(text="Invalid SyncTeX request")
        # synctex reads {key}.synctex.gz beside this output name; the PDF itself is not needed.
        document = f"{key}.pdf"
        direction = payload.get("direction")
        if direction == "view":
            path, line = payload.get("path"), payload.get("line")
            if not valid_entry(path) or type(line) is not int or not 0 < line < 2**31:
                raise web.HTTPBadRequest(text="Invalid SyncTeX source position")
            command = ["view", "-i", f"{line}:0:{path}", "-o", document]
        elif direction == "edit":
            page, x, y = (payload.get(field) for field in ("page", "x", "y"))
            if (type(page) is not int or not 0 < page < 2**31
                    or any(type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1_000_000
                           for value in (x, y))):
                raise web.HTTPBadRequest(text="Invalid SyncTeX PDF position")
            command = ["edit", "-o", f"{page}:{x}:{y}:{document}"]
        else:
            raise web.HTTPBadRequest(text="Invalid SyncTeX direction")
        return web.json_response({"matches": synctex_matches(direction, await self.run_synctex(command))})


def synctex_matches(direction, output):
    result = []
    _, _, records = output.partition("SyncTeX result begin\n")
    for row in records.split("Output:")[1:]:
        fields = dict(line.split(":", 1) for line in row.splitlines() if ":" in line)
        if direction == "view" and "Page" in fields:
            result.append({"page": int(fields["Page"]), "x": float(fields["x"]), "y": float(fields["y"]),
                           "left": float(fields["h"]), "bottom": float(fields["v"]),
                           "width": float(fields["W"]), "height": float(fields["H"])})
        if direction == "edit" and "Input" in fields and "Line" in fields:
            source = posixpath.normpath(posixpath.join(SYNCTEX_ROOT, fields["Input"]))
            if source.startswith(SYNCTEX_ROOT + "/"):
                result.append({"path": source.removeprefix(SYNCTEX_ROOT + "/"), "line": int(fields["Line"])})
    return result


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except web.HTTPException as error:
        return web.json_response({"detail": error.text}, status=error.status)
    except TimeoutError:
        return web.json_response({"detail": "Compilation timed out"}, status=504)
    except DockerError as error:
        if error.status == 404:
            return web.json_response({"detail": "TeX compiler image is not installed"}, status=503)
        log.exception("TeX Docker operation failed")
        return web.json_response({"detail": "TeX tool failed"}, status=502)
    except (json.JSONDecodeError, UnicodeError):
        return web.json_response({"detail": "Invalid TeX tool data"}, status=400)
    except OSError as error:
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            return web.json_response({"detail": "Not enough temporary storage to compile this project"}, status=507)
        log.exception("TeX broker I/O failed")
        return web.json_response({"detail": "TeX tool failed"}, status=502)


async def application(staging, image, uid, gid, concurrency):
    app = web.Application(middlewares=[errors])

    async def docker_session(_app):
        async with aiodocker.Docker(url="unix:///var/run/docker.sock") as docker:
            broker = Broker(docker, image, staging, uid, gid, concurrency)
            app.router.add_get("/image", broker.image_id)
            app.router.add_post("/jobs", broker.allocate)
            app.router.add_delete("/jobs/{job_id}", broker.delete)
            app.router.add_post("/compile", broker.compile)
            app.router.add_post("/sync", broker.sync)
            yield
            await asyncio.gather(*(broker.cleanup_job(job_id) for job_id in tuple(broker.jobs | broker.removals)))
            if broker.locator:
                await broker.locator.delete(force=True)

    app.cleanup_ctx.append(docker_session)
    return app


def main():
    account = pwd.getpwnam("user")
    staging = Path(os.environ["LIBRARY_TEX_STAGING_DIR"])
    prepare_root(staging)
    previews = staging / "previews"
    previews.mkdir(mode=0o700, exist_ok=True)
    os.chown(previews, account.pw_uid, account.pw_gid, follow_symlinks=False)
    socket_path = Path(os.environ["LIBRARY_TEX_BROKER_SOCKET"])
    prepare_root(socket_path.parent)
    socket_path.unlink(missing_ok=True)
    image = os.environ["LIBRARY_TEX_IMAGE"]
    concurrency = max(1, int(os.environ.get("LIBRARY_TEX_CONCURRENCY", "8")))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(socket_path))
        os.chown(socket_path, 0, account.pw_gid)
        socket_path.chmod(0o660)
        try:
            web.run_app(application(staging, image, account.pw_uid, account.pw_gid, concurrency),
                        sock=listener, access_log=None, handler_cancellation=True)
        finally:
            socket_path.unlink()


if __name__ == "__main__":
    main()
