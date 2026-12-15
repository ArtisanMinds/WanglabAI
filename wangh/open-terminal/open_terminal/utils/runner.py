import asyncio
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping

from open_terminal.env import sanitized_environ


def subprocess_environment() -> dict[str, str]:
    """Use the same credential boundary for terminal and native agent commands."""
    env = sanitized_environ()
    if os.environ.get("WANGLAB_TERMINAL_GPU_UUID"):
        env["LD_PRELOAD"] = "/opt/wangh/libvgpu.so"
    return env


def workspace_terminal_command(
    argv: list[str], directory: str, root: str, mode: str = "workspace-write",
    *, additional_restrictions: list[str] | None = None,
) -> list[str]:
    """Apply the DSH workspace permission to an executor shell or subprocess."""
    workspace = os.path.realpath(root)
    directory = os.path.realpath(directory)
    if directory == workspace or os.path.commonpath([workspace, directory]) != workspace:
        raise PermissionError("Terminal must start inside its selected workspace")
    if mode == "danger-full-access":
        return argv
    if mode not in {"read-only", "workspace-write"}:
        raise ValueError("Invalid terminal sandbox mode")
    gpu = bool(os.environ.get("WANGLAB_TERMINAL_GPU_UUID"))
    command = [
        "/usr/bin/bwrap",
        "--ro-bind", "/", "/",
        "--dev", "/dev",
    ]
    if gpu:
        # The NVIDIA hook adds a procfs submount, and HAMi accounts allocations
        # by PID across tabs. Use the private executor's PID namespace and keep
        # its procfs read-only in each shell's independent mount/user namespace.
        command.extend(["--unshare-user", "--ro-bind", "/proc", "/proc"])
        # NVIDIA's runtime injects one physical GPU into this container.
        # Leave the rest of the host devices behind the container boundary.
        devices = [
            path for path in sorted(os.listdir("/dev"))
            if re.fullmatch(r"nvidia[0-9]+", path)
        ]
        if len(devices) != 1:
            raise PermissionError("GPU terminal requires exactly one NVIDIA device")
        for device in [*devices, "nvidiactl", "nvidia-uvm", "nvidia-uvm-tools"]:
            path = f"/dev/{device}"
            if not stat.S_ISCHR(os.stat(path).st_mode):
                raise PermissionError(f"Invalid NVIDIA device {device}")
            command.extend(["--dev-bind", path, path])
    else:
        command.extend(["--unshare-pid", "--proc", "/proc"])
    command.append("--die-with-parent")
    if gpu and mode == "read-only":
        command.extend(["--bind", "/tmp/wanglab-gpu", "/tmp/wanglab-gpu"])
    if mode == "workspace-write":
        command.extend(["--bind", "/tmp", "/tmp"])
    # Hide the account workspace and recreate the selected root as the only
    # mount under it. The synthetic parents stay read-only in both modes.
    command.extend([
        "--tmpfs", workspace, "--dir", directory, "--remount-ro", workspace,
        "--bind" if mode == "workspace-write" else "--ro-bind", directory, directory,
    ])
    command.extend(additional_restrictions or ())
    return [*command, "--", *argv]


try:
    import fcntl
    import pty
    import struct
    import termios

    _PTY_AVAILABLE = True
except ImportError:
    _PTY_AVAILABLE = False  # Windows

try:
    from winpty import PTY, PtyProcess as WinPtyProcess

    _WINPTY_AVAILABLE = True
except ImportError:
    _WINPTY_AVAILABLE = False


def _pty_child_setup(slave_fd: int):
    """Give a PTY child a controlling terminal as well as a new session."""

    def setup() -> None:
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

    return setup


async def read_pty(fd: int) -> bytes:
    """Wait for descriptor readiness without occupying a worker thread."""
    loop = asyncio.get_running_loop()
    while True:
        try:
            return os.read(fd, 4096)
        except BlockingIOError:
            ready = loop.create_future()
            def readable():
                if not ready.done():
                    ready.set_result(None)
            loop.add_reader(fd, readable)
            try:
                await ready
            finally:
                loop.remove_reader(fd)
        except OSError:
            return b""


async def write_pty(fd: int, data: bytes):
    loop = asyncio.get_running_loop()
    remaining = memoryview(data)
    while remaining:
        try:
            written = os.write(fd, remaining)
            remaining = remaining[written:]
        except BlockingIOError:
            ready = loop.create_future()
            def writable():
                if not ready.done():
                    ready.set_result(None)
            loop.add_writer(fd, writable)
            try:
                await ready
            finally:
                loop.remove_writer(fd)


class ProcessRunner(ABC):
    """Unified interface for running a subprocess via PTY or pipes."""

    @abstractmethod
    async def read_output(self, log_file) -> None:
        """Read output from the process and write entries to *log_file*."""

    @abstractmethod
    def write_input(self, data: bytes) -> None:
        """Send *data* to the process's stdin / PTY."""

    @abstractmethod
    async def kill(self, force: bool = False) -> None:
        """Terminate (SIGTERM) or kill (SIGKILL) the process."""

    @abstractmethod
    async def wait(self) -> int:
        """Wait for the process to exit and return the exit code."""

    @abstractmethod
    def close(self) -> None:
        """Release file descriptors and other resources."""

    @property
    @abstractmethod
    def pid(self) -> int:
        """PID of the child process."""


class PtyRunner(ProcessRunner):
    """Spawn a command under a pseudo-terminal (Unix)."""

    def __init__(self, command: str, cwd: str | None, env: dict | None, run_as_user: str | None = None):
        self._run_as_user = run_as_user
        if run_as_user:
            # Build the inner command: optionally cd first, then run the command.
            inner = f"cd {shlex.quote(cwd)} && {command}" if cwd else command
            # Apply explicit overrides after sudo resets the target user's environment.
            command = shlex.join([
                "sudo", "-u", run_as_user, "--", "env", "--",
                *(f"{key}={value}" for key, value in (env or {}).items()),
                "bash", "-c", inner,
            ])
            cwd = None  # Popen runs as parent user — can't chdir into chmod 700 dirs
        master_fd, slave_fd = pty.openpty()
        try:
            # Set a reasonable default window size (80x24).
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
            self._process = subprocess.Popen(
                command,
                shell=True,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=cwd,
                env=env,
                preexec_fn=_pty_child_setup(slave_fd),
            )
        except Exception:
            os.close(slave_fd)
            os.close(master_fd)
            raise
        os.close(slave_fd)
        self._master_fd = master_fd
        os.set_blocking(master_fd, False)

    async def read_output(self, log_file) -> None:
        while True:
            try:
                data = await read_pty(self._master_fd)
                if not data:
                    break
            except OSError:
                break  # EIO when child exits
            if log_file:
                await log_file.write(
                    json.dumps(
                        {
                            "type": "output",
                            "data": data.decode(errors="replace"),
                            "ts": time.time(),
                        }
                    )
                    + "\n"
                )

    def write_input(self, data: bytes) -> None:
        os.write(self._master_fd, data)

    def _signal_group(self, sig: int) -> None:
        """Send *sig* to the child's entire process group.

        Falls back to signalling just the leader if the group is already gone.
        """
        try:
            os.killpg(self._process.pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                self._process.send_signal(sig)
            except ProcessLookupError:
                pass

    async def kill(self, force: bool = False) -> None:
        if force and self._run_as_user and os.geteuid() != 0:
            # sudo cannot forward SIGKILL. Signal the workspace members of the
            # group as their owner before killing the server-owned wrapper.
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    ["sudo", "-n", "-u", self._run_as_user, "--", "/bin/kill", "-KILL", "--", f"-{self.pid}"],
                    stderr=subprocess.DEVNULL, timeout=2,
                )
            except subprocess.TimeoutExpired:
                pass  # Still stop the wrapper; the caller checks for actual exit.
            if self._process.returncode is not None:
                return  # The logger already reaped the wrapper while sudo was running.
        self._signal_group(signal.SIGKILL if force else signal.SIGTERM)

    async def wait(self) -> int:
        while self._process.poll() is None:
            await asyncio.sleep(0.05)
        return self._process.returncode

    def close(self) -> None:
        if self._master_fd is not None:
            fd, self._master_fd = self._master_fd, None
            try:
                os.close(fd)
            except OSError:
                pass

    @property
    def pid(self) -> int:
        return self._process.pid


class PipeRunner(ProcessRunner):
    """Spawn a command with stdin/stdout/stderr pipes (cross-platform fallback)."""

    def __init__(self, command: str, cwd: str | None, env: dict | None):
        self._process: asyncio.subprocess.Process = None  # type: ignore[assignment]
        self._command = command
        self._cwd = cwd
        self._env = env

    async def start(self) -> None:
        self._process = await asyncio.create_subprocess_shell(
            self._command,
            start_new_session=os.name != "nt",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            cwd=self._cwd,
            env=self._env,
        )

    async def read_output(self, log_file) -> None:
        async def read_stream(stream, label):
            async for line in stream:
                if log_file:
                    await log_file.write(
                        json.dumps(
                            {
                                "type": label,
                                "data": line.decode(errors="replace"),
                                "ts": time.time(),
                            }
                        )
                        + "\n"
                    )

        async with asyncio.TaskGroup() as readers:
            readers.create_task(read_stream(self._process.stdout, "stdout"))
            readers.create_task(read_stream(self._process.stderr, "stderr"))

    def write_input(self, data: bytes) -> None:
        self._process.stdin.write(data)

    async def drain_input(self) -> None:
        await self._process.stdin.drain()

    async def kill(self, force: bool = False) -> None:
        if os.name == "nt":
            if self._process.returncode is None:
                self._process.kill() if force else self._process.terminate()
            return
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.killpg(self._process.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            # No dedicated process group — fall back to the child directly.
            try:
                self._process.send_signal(sig)
            except ProcessLookupError:
                pass

    async def wait(self) -> int:
        # After a timeout cancels the readers, paused pipe transports can keep
        # wait() pending even after the child is killed. Drain before reaping.
        async def discard(stream):
            while await stream.read(4096):
                pass
        await asyncio.gather(discard(self._process.stdout), discard(self._process.stderr))
        await self._process.wait()
        return self._process.returncode

    def close(self) -> None:
        if self._process.stdin:
            self._process.stdin.close()

    @property
    def pid(self) -> int:
        return self._process.pid


def windows_command_shell(env: Mapping[str, str]) -> str:
    return env.get("COMSPEC", "cmd.exe")


class WinPtyRunner(ProcessRunner):
    """Spawn a command under a Windows pseudo-terminal (ConPTY via pywinpty)."""

    def __init__(self, command: str, cwd: str | None, env: dict | None):
        spawn_env = {**subprocess_environment(), **(env or {})}

        shell = windows_command_shell(spawn_env)
        executable = shutil.which(shell, path=spawn_env.get("PATH"))
        if executable is None:
            raise FileNotFoundError(shell)
        # PtyProcess.spawn applies C argv escaping to quotes inside the cmd.exe script.
        backend = os.environ.get("PYWINPTY_BACKEND")
        pty = PTY(80, 24, backend=int(backend) if backend is not None else None)
        env_block = "\0".join(f"{key}={value}" for key, value in spawn_env.items()) + "\0"
        cmdline = f' /s /c "{command}"' if command else None
        pty.spawn(executable, cmdline=cmdline, cwd=cwd or os.getcwd(), env=env_block)
        self._pty = WinPtyProcess(pty)

    async def read_output(self, log_file) -> None:
        loop = asyncio.get_event_loop()

        def _read_blocking():
            try:
                return self._pty.read(4096)
            except EOFError:
                return ""
            except Exception:
                return ""

        while True:
            data = await loop.run_in_executor(None, _read_blocking)
            if not data:
                if not self._pty.isalive():
                    break
                await asyncio.sleep(0.05)
                continue
            if log_file:
                await log_file.write(
                    json.dumps(
                        {
                            "type": "output",
                            "data": data,
                            "ts": time.time(),
                        }
                    )
                    + "\n"
                )

    def write_input(self, data: bytes) -> None:
        self._pty.write(data.decode(errors="replace"))

    async def kill(self, force: bool = False) -> None:
        self._pty.terminate(force=force)

    async def wait(self) -> int:
        while self._pty.isalive():
            await asyncio.sleep(0.1)
        return self._pty.exitstatus or 0

    def close(self) -> None:
        if self._pty.isalive():
            self._pty.terminate()

    @property
    def pid(self) -> int:
        return self._pty.pid

async def create_runner(
    command: str,
    cwd: str | None,
    env: dict | None,
    run_as_user: str | None = None,
) -> ProcessRunner:
    """Factory: create a PTY runner on Unix, WinPTY runner on Windows, or pipe fallback."""
    if _PTY_AVAILABLE:
        return PtyRunner(command, cwd, env, run_as_user=run_as_user)
    if _WINPTY_AVAILABLE:
        return WinPtyRunner(command, cwd, env)
    runner = PipeRunner(command, cwd, env)
    await runner.start()
    return runner
