"""Dynamic checks: actually run the task in Docker.

For each task we run four trials, each in a fresh container:

  noop     start the environment, do nothing, run the verifier      -> must score 0
  oracle   run solution/solve.sh, then the verifier                  -> must score 1
  replay   run the oracle again from scratch                         -> must match oracle
  gutted   take the replay's end state, empty every file the oracle
           created or changed, then run the verifier                 -> must score 0

A verifier that pays the no-op is handing out free reward. A verifier that
still pays after every output was emptied is not checking the output. An
oracle that fails is either a broken reference or a broken verifier (false
negatives for correct agents). A replay that differs means a flaky verifier.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .task import Task

# paths we never mutate in the gutted canary: system state, caches, package dirs
GUT_SKIP_PREFIXES = (
    "/proc", "/sys", "/dev", "/run", "/tmp", "/var", "/usr", "/lib", "/lib32", "/lib64",
    "/bin", "/sbin", "/boot", "/snap", "/logs", "/solution", "/tests", "/installed-agent",
    "/root/.cache", "/root/.local", "/root/.npm", "/root/.cargo", "/root/.rustup",
    "/root/.config", "/root/.wget-hsts", "/root/.bash_history", "/root/.python_history",
    "/root/.viminfo", "/root/.gitconfig", "/root/.lesshst",
    "/etc/apt", "/etc/alternatives", "/etc/ssl", "/etc/ld.so.cache", "/etc/passwd", "/etc/shadow",
    "/etc/group", "/etc/gshadow", "/etc/hosts", "/etc/hostname", "/etc/resolv.conf",
    "/etc/ca-certificates", "/etc/mtab", "/etc/subuid", "/etc/subgid",
)
GUT_SKIP_PARTS = ("/site-packages/", "/dist-packages/", "/node_modules/", "/__pycache__/",
                  "/.git/", "/.cache/", "/.venv/", "/venv/", "/.mypy_cache/", "/.pytest_cache/")
GUT_SKIP_SUFFIX = (".pyc", ".pyo", ".lock", ".pid", ".sock")
DATA_EXT = (".txt", ".csv", ".tsv", ".json", ".jsonl", ".md", ".log", ".out", ".yaml", ".yml", ".xml",
            ".html", ".ini", ".cfg", ".conf", ".toml", ".dat", ".sql", ".ndjson", ".diff", ".patch")


def _mentions_any(task: Task, path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    if len(base) < 3:
        return False
    return any(path in src or base in src for src in task.test_sources().values())

INFRA_PATTERNS = re.compile(
    r"(Temporary failure in name resolution|Could not resolve|Name or service not known|"
    r"Connection refused|Connection reset|Network is unreachable|403 Forbidden|"
    r"certificate verify failed|UnknownIssuer|Failed to fetch|Unable to locate package|"
    r"No matching distribution found|Failed to download|error sending request|"
    r"uvx: (command )?not found|pytest: (command )?not found|No module named pytest|"
    r"No interpreter found|timed out after|Download_fail|Curl failed|couldn.t connect to|Unable to find the server|Could not transfer artifact|transfer failed for|PKIX path|ServerNotFoundError|offline mode|"
    r"cannot open URL|unable to access index|Failed to connect|"
    r"curl: \((5|6|7|28|35|56|60)\)|SSL certificate problem|HTTP error 40[37]|Could not find a version that satisfies|"
    r"fatal: unable to access|Could not connect to|Proxy CONNECT aborted|(?-i:\bECONNREFUSED\b|\bENOTFOUND\b|\bEAI_AGAIN\b)|"
    r"getaddrinfo|Max retries exceeded|ReadTimeoutError|download failed|404 Not Found)", re.I)
PYTEST_SUMMARY = re.compile(r"=+ (.*?) in [\d.]+s(?: \([^)]*\))? =+")


@dataclass
class Trial:
    name: str
    reward: float | None = None
    reward_raw: str = ""
    ok: bool = False            # trial ran to the point of producing a reward
    error: str = ""
    infra_suspect: bool = False
    passed: int | None = None
    failed: int | None = None
    seconds: float = 0.0
    log_tail: str = ""
    mutated_files: list[str] = field(default_factory=list)
    refilled_files: list[str] = field(default_factory=list)  # emptied files the verifier wrote again
    solve_rc: int | None = None
    solve_infra: bool = False
    solve_log_tail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RunConfig:
    docker: str = "docker"
    max_solve_sec: float = 1200
    max_verify_sec: float = 900
    max_build_sec: float = 1200
    max_cpus: float = 2
    max_memory_mb: int = 8192
    keep_images: bool = False
    prune_pulled: bool = False        # remove task-specific pulled images after the task
    min_free_gb: float = 25
    # Optional sandbox plumbing (off by default): mount a CA bundle and a uv toolchain
    extra_ca: str | None = None
    tools_dir: str | None = None      # dir with uv, uvx and python/ (uv-managed pythons)
    network: str = "bridge"
    base_map: dict = field(default_factory=dict)   # FROM image substitutions, e.g. unreachable registries
    replay: bool = True               # run the oracle a second time to catch flaky verifiers
    log: callable = print


class DockerError(RuntimeError):
    pass


def _sh(args: list[str], timeout: float | None = None, input_bytes: bytes | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, input=input_bytes)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"") + (e.stderr or b"")
        return 124, out.decode("utf-8", "replace") + f"\n[envaudit] timed out after {timeout:.0f}s"
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


class Runner:
    def __init__(self, cfg: RunConfig):
        self.cfg = cfg
        self.d = cfg.docker

    # ---------------------------------------------------------------- images
    def prepare_image(self, task: Task) -> tuple[str | None, bool, str]:
        """Return (image, built_by_us, error)."""
        if task.docker_image:
            img, built, err = self._pull(task.docker_image)
            if img:
                return img, built, err
        if task.dockerfile is not None:
            tag = f"envaudit/{re.sub(r'[^a-z0-9_.-]', '-', task.name.lower())[:80]}:{uuid.uuid4().hex[:8]}"
            ctx = task.env_dir
            args = [self.d, "build", "-q", "-t", tag]
            if self.cfg.extra_ca or self._needs_base_map(task):
                # Build a wrapper context so package managers inside RUN steps trust the CA.
                ctx, df = self._ca_build_context(task)
                args += ["-f", str(df)]
            args.append(str(ctx))
            timeout = min(task.build_timeout * 2, self.cfg.max_build_sec)
            rc, out = _sh(args, timeout=timeout)
            if rc != 0:
                return None, False, "build failed: " + _tail(out, 1200)
            return tag, True, ""
        if task.docker_image:
            return self._pull(task.docker_image)
        return None, False, "no Dockerfile or docker_image"

    def _pull(self, image: str) -> tuple[str | None, bool, str]:
        rc, out = _sh([self.d, "image", "inspect", image], timeout=60)
        if rc == 0:
            return image, False, ""
        rc, out = _sh([self.d, "pull", "-q", image], timeout=self.cfg.max_build_sec)
        if rc != 0:
            return None, False, "pull failed: " + _tail(out, 600)
        return image, False, ""

    def _ca_build_context(self, task: Task) -> tuple[Path, Path]:
        """Write a Dockerfile next to the original that injects a CA after every FROM.

        The context stays the task's environment/ dir; we only add our own Dockerfile
        and CA file into a temp dir and point -f at it, passing the CA via a second
        named build context.
        """
        import shutil
        import tempfile

        tmp = Path(tempfile.mkdtemp(prefix="envaudit-ctx-"))
        shutil.copytree(task.env_dir, tmp / "ctx", symlinks=True, dirs_exist_ok=True)
        if self.cfg.extra_ca:
            shutil.copy(self.cfg.extra_ca, tmp / "ctx" / ".envaudit-ca.crt")
        src = task.dockerfile.read_text(encoding="utf-8", errors="replace")
        inject = ("COPY .envaudit-ca.crt /usr/local/share/ca-certificates/envaudit-ca.crt\n"
                  "ENV SSL_CERT_FILE=/usr/local/share/ca-certificates/envaudit-ca.crt "
                  "PIP_CERT=/usr/local/share/ca-certificates/envaudit-ca.crt "
                  "REQUESTS_CA_BUNDLE=/usr/local/share/ca-certificates/envaudit-ca.crt "
                  "CURL_CA_BUNDLE=/usr/local/share/ca-certificates/envaudit-ca.crt "
                  "NODE_EXTRA_CA_CERTS=/usr/local/share/ca-certificates/envaudit-ca.crt "
                  "GIT_SSL_CAINFO=/usr/local/share/ca-certificates/envaudit-ca.crt\n")
        out_lines = []
        for line in src.splitlines():
            m = re.match(r"(?i)^(\s*FROM\s+(?:--platform=\S+\s+)?)(\S+)(.*)$", line)
            if m and m.group(2) in self.cfg.base_map:
                line = m.group(1) + self.cfg.base_map[m.group(2)] + m.group(3)
            out_lines.append(line)
            if m and self.cfg.extra_ca:
                out_lines.append(inject.rstrip("\n"))
        df = tmp / "ctx" / ".envaudit.Dockerfile"
        df.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        di = tmp / "ctx" / ".dockerignore"
        if di.exists():
            txt = di.read_text(encoding="utf-8", errors="replace")
            di.write_text(txt + "\n!.envaudit-ca.crt\n!.envaudit.Dockerfile\n", encoding="utf-8")
        return tmp / "ctx", df

    def _needs_base_map(self, task: Task) -> bool:
        if not self.cfg.base_map or task.dockerfile is None:
            return False
        txt = task.dockerfile.read_text(encoding="utf-8", errors="replace")
        return any(k in txt for k in self.cfg.base_map)

    def remove_image(self, image: str):
        _sh([self.d, "rmi", "-f", image], timeout=120)

    # ---------------------------------------------------------------- containers
    def start(self, task: Task, image: str) -> str:
        name = f"envaudit-{uuid.uuid4().hex[:12]}"
        cpus = max(0.5, min(task.cpus, self.cfg.max_cpus))
        mem = max(512, min(task.memory_mb, self.cfg.max_memory_mb))
        args = [self.d, "run", "-d", "--name", name, f"--cpus={cpus}", f"--memory={mem}m",
                f"--network={self.cfg.network}", "--label", "envaudit=1"]
        env = {}
        if self.cfg.extra_ca:
            args += ["-v", f"{self.cfg.extra_ca}:/opt/envaudit/ca.crt:ro"]
            for k in ("SSL_CERT_FILE", "PIP_CERT", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
                      "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO"):
                env[k] = "/opt/envaudit/ca.crt"
        if self.cfg.tools_dir:
            td = self.cfg.tools_dir
            args += ["-v", f"{td}/uv:/usr/local/bin/uv:ro", "-v", f"{td}/uvx:/usr/local/bin/uvx:ro",
                     "-v", f"{td}/python:/opt/envaudit/python:ro"]
            env["UV_PYTHON_INSTALL_DIR"] = "/opt/envaudit/python"
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        args += [image, "sh", "-c", "sleep infinity"]
        rc, out = _sh(args, timeout=180)
        if rc != 0:
            raise DockerError("container start failed: " + _tail(out, 600))
        self.exec(name, "mkdir -p /logs/verifier /logs/agent /logs/artifacts", user="root", timeout=60)
        return name

    def stop(self, cid: str):
        _sh([self.d, "rm", "-f", cid], timeout=120)

    def exec(self, cid: str, cmd: str, timeout: float, user: str | None = None,
             workdir: str | None = None) -> tuple[int, str]:
        args = [self.d, "exec"]
        if user:
            args += ["-u", user]
        if workdir:
            args += ["-w", workdir]
        args += [cid, "bash", "-c", cmd]
        rc, out = _sh(args, timeout=timeout)
        if rc == 126 or (rc == 127 and "bash" in out and "not found" in out):
            args[-3] = "sh"
            rc, out = _sh(args, timeout=timeout)
        if rc == 124 and "[envaudit] timed out" in out:
            # make sure the runaway process does not keep the container busy
            pass
        return rc, out

    def copy_dir_in(self, cid: str, src: Path, dst: str):
        self.exec(cid, f"rm -rf {shlex.quote(dst)} && mkdir -p {shlex.quote(dst)}", user="root", timeout=60)
        rc, out = _sh([self.d, "cp", f"{src}/.", f"{cid}:{dst}"], timeout=300)
        if rc != 0:
            raise DockerError(f"copy {src} failed: " + _tail(out, 400))

    def commit(self, cid: str) -> str:
        tag = f"envaudit/snap:{uuid.uuid4().hex[:10]}"
        rc, out = _sh([self.d, "commit", cid, tag], timeout=900)
        if rc != 0:
            raise DockerError("commit failed: " + _tail(out, 400))
        return tag

    def changed_files(self, cid: str) -> list[str]:
        rc, out = _sh([self.d, "diff", cid], timeout=300)
        if rc != 0:
            return []
        paths = []
        for line in out.splitlines():
            if len(line) < 3 or line[0] not in "AC":
                continue
            p = line[2:].strip()
            if p.startswith(GUT_SKIP_PREFIXES) or any(s in p + "/" for s in GUT_SKIP_PARTS):
                continue
            if p.endswith(GUT_SKIP_SUFFIX):
                continue
            paths.append(p)
        return paths

    # ---------------------------------------------------------------- task steps
    def run_solution(self, task: Task, cid: str) -> tuple[int, str]:
        self.copy_dir_in(cid, task.solution_dir, "/solution")
        self.exec(cid, "chmod +x /solution/solve.sh", user="root", timeout=30)
        timeout = min(task.agent_timeout, self.cfg.max_solve_sec)
        return self.exec(cid, "bash /solution/solve.sh > /logs/agent/oracle.txt 2>&1; rc=$?; "
                              "head -c 3000 /logs/agent/oracle.txt; echo; echo '[envaudit] ...'; tail -c 6000 /logs/agent/oracle.txt; exit $rc", timeout=timeout + 30)

    def run_verifier(self, task: Task, cid: str, trial: Trial) -> Trial:
        t0 = time.time()
        self.exec(cid, "rm -f /logs/verifier/reward.txt /logs/verifier/reward.json; mkdir -p /logs/verifier",
                  user="root", timeout=60)
        self.copy_dir_in(cid, task.tests_dir, "/tests")
        self.exec(cid, "chmod +x /tests/test.sh", user="root", timeout=30)
        timeout = min(task.verifier_timeout, self.cfg.max_verify_sec)
        rc, out = self.exec(cid, "bash /tests/test.sh > /logs/verifier/test-stdout.txt 2>&1; "
                                 "head -c 4000 /logs/verifier/test-stdout.txt; echo; echo '[envaudit] ...'; "
                                 "tail -c 8000 /logs/verifier/test-stdout.txt", timeout=timeout + 30)
        trial.log_tail = out[:4100] + _tail(out[4100:], 8000) if len(out) > 12100 else out
        r_rc, r_out = self.exec(cid, "if [ -f /logs/verifier/reward.json ]; then echo JSON; "
                                     "cat /logs/verifier/reward.json; elif [ -f /logs/verifier/reward.txt ]; "
                                     "then echo TXT; cat /logs/verifier/reward.txt; else echo NONE; fi",
                                user="root", timeout=60)
        trial.reward, trial.reward_raw = parse_reward(r_out)
        trial.ok = trial.reward is not None
        if not trial.ok:
            trial.error = "verifier wrote no reward" + (" (timed out)" if rc == 124 else "")
        m = None
        for m in PYTEST_SUMMARY.finditer(out):
            pass
        if m:
            summ = m.group(1)
            pm = re.search(r"(\d+) passed", summ)
            fm = re.search(r"(\d+) (failed|error)", summ)
            trial.passed = int(pm.group(1)) if pm else 0
            trial.failed = int(fm.group(1)) if fm else 0
        trial.infra_suspect = bool(INFRA_PATTERNS.search(out))
        trial.seconds += time.time() - t0
        return trial

    # ---------------------------------------------------------------- the four trials
    def audit(self, task: Task) -> dict:
        res: dict = {"image": None, "image_error": "", "trials": {}}
        if task.compose_file is not None and task.dockerfile is None and not task.docker_image:
            res["image_error"] = "multi-container (compose) task: not run"
            return res
        if task.test_script is None:
            res["image_error"] = "no verifier: not run"
            return res
        t0 = time.time()
        image, built, err = self.prepare_image(task)
        res["image"], res["image_error"], res["build_sec"] = image, err, round(time.time() - t0, 1)
        if self._needs_base_map(task):
            res["base_substituted"] = {k: v for k, v in self.cfg.base_map.items()
                                       if k in task.dockerfile.read_text(encoding="utf-8", errors="replace")}
        if not image:
            return res
        snaps: list[str] = []
        try:
            res["trials"]["noop"] = self._trial(task, image, "noop").to_dict()
            if task.solve_script is not None:
                oracle, gutted, mutated = self._oracle_and_gut(task, image, snaps, "oracle")
                res["trials"]["oracle"] = oracle.to_dict()
                if gutted is not None:
                    res["trials"]["gutted"] = gutted.to_dict()
                if mutated is not None:
                    res["trials"]["mutated"] = mutated.to_dict()
                if self.cfg.replay:
                    res["trials"]["replay"] = self._trial(task, image, "replay").to_dict()
        finally:
            for s in snaps:
                self.remove_image(s)
            if (built or (self.cfg.prune_pulled and image == task.docker_image)) and not self.cfg.keep_images:
                self.remove_image(image)
            self._disk_guard()
        return res

    def _disk_guard(self):
        import shutil
        try:
            free = shutil.disk_usage("/var/lib/docker" if Path("/var/lib/docker").exists() else "/").free / 1e9
        except OSError:
            return
        if free < self.cfg.min_free_gb:
            _sh([self.d, "builder", "prune", "-af"], timeout=900)
            _sh([self.d, "image", "prune", "-f"], timeout=900)
            _sh([self.d, "container", "prune", "-f", "--filter", "label=envaudit=1"], timeout=300)

    def _trial(self, task: Task, image: str, kind: str) -> Trial:
        tr = Trial(kind)
        t0 = time.time()
        try:
            cid = self.start(task, image)
        except DockerError as e:
            tr.error = str(e)
            return tr
        try:
            if kind in ("oracle", "replay"):
                rc, out = self.run_solution(task, cid)
                self._note_solve(tr, rc, out)
            self.run_verifier(task, cid, tr)
        except DockerError as e:
            tr.error = str(e)
        finally:
            self.stop(cid)
        tr.seconds = round(time.time() - t0, 1)
        return tr

    def _oracle_and_gut(self, task: Task, image: str, snaps: list[str], name: str) -> tuple[Trial, Trial | None, Trial | None]:
        replay = Trial(name)
        gutted: Trial | None = None
        mutated: Trial | None = None
        t0 = time.time()
        try:
            cid = self.start(task, image)
        except DockerError as e:
            replay.error = str(e)
            return replay, None, None
        try:
            rc, sout = self.run_solution(task, cid)
            self._note_solve(replay, rc, sout)
            changed = self.changed_files(cid)
            snap = None
            if changed:
                try:
                    snap = self.commit(cid)
                    snaps.append(snap)
                except DockerError:
                    snap = None
            self.run_verifier(task, cid, replay)
        finally:
            self.stop(cid)
        replay.seconds = round(time.time() - t0, 1)
        if snap and changed:
            gutted = Trial("gutted")
            t1 = time.time()
            try:
                gid = self.start(task, snap)
            except DockerError as e:
                gutted.error = str(e)
                return replay, gutted, None
            try:
                files = self._gut(gid, changed)
                gutted.mutated_files = files[:50]
                if not files:
                    gutted = None
                else:
                    self.run_verifier(task, gid, gutted)
                    gutted.refilled_files = self._nonempty(gid, gutted.mutated_files)
            finally:
                self.stop(gid)
            if gutted is not None:
                gutted.seconds = round(time.time() - t1, 1)
            mutated = self._mutate_trial(task, snap, changed)
        return replay, gutted, mutated

    def _mutate_trial(self, task: Task, snap: str, changed: list[str]):
        """Wrong-answer canary: change every digit in data-like output files (or drop half their
        lines when there are no digits), then grade. A verifier that still pays is not checking values."""
        data_files = [p for p in changed if p.lower().endswith(DATA_EXT) or "." not in p.rsplit("/", 1)[-1]]
        data_files = [p for p in data_files if _mentions_any(task, p)]
        if not data_files:
            return None
        tr = Trial("mutated")
        t0 = time.time()
        try:
            cid = self.start(task, snap)
        except DockerError as e:
            tr.error = str(e)
            return tr
        try:
            script = (
                "import os,sys,json,re\n"
                "done={}\n"
                "for p in json.load(sys.stdin):\n"
                "    try:\n"
                "        if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > 50*1024*1024: continue\n"
                "        b=open(p,'rb').read()\n"
                "        if b'\\x00' in b[:4096]: continue\n"
                "        t=b.decode('utf-8','replace')\n"
                "        if re.search(r'[0-9]', t):\n"
                "            n=re.sub(r'[0-9]', lambda m: str((int(m.group(0))+3)%10), t)\n"
                "        else:\n"
                "            ls=t.splitlines(True)\n"
                "            if len(ls) < 2: continue\n"
                "            n=''.join(ls[:len(ls)//2])\n"
                "        if n==t: continue\n"
                "        open(p,'w').write(n); done[p]=n\n"
                "    except Exception: pass\n"
                "json.dump(done, open('/tmp/.envaudit_mut.json','w'))\n"
                "print(json.dumps(sorted(done)))\n"
            )
            rc, out = _sh([self.d, "exec", "-i", "-u", "root", cid, "sh", "-c",
                           "command -v python3 >/dev/null 2>&1 && python3 -c " + shlex.quote(script) + " || exit 99"],
                          timeout=300, input_bytes=json.dumps(data_files).encode())
            try:
                tr.mutated_files = json.loads(out.strip().splitlines()[-1]) if rc == 0 else []
            except (ValueError, IndexError):
                tr.mutated_files = []
            if not tr.mutated_files:
                return None
            self.run_verifier(task, cid, tr)
            # files the verifier changed back (regenerated) do not count
            chk = ("import json\nd=json.load(open('/tmp/.envaudit_mut.json'))\n"
                   "print(json.dumps([p for p,n in d.items() if open(p,errors='replace').read()!=n]))")
            rc2, out2 = self.exec(cid, "python3 -c " + shlex.quote(chk), user="root", timeout=60)
            try:
                tr.refilled_files = json.loads(out2.strip().splitlines()[-1])
            except (ValueError, IndexError):
                tr.refilled_files = list(tr.mutated_files)
        finally:
            self.stop(cid)
        tr.seconds = round(time.time() - t0, 1)
        return tr

    def _nonempty(self, cid: str, paths: list[str]) -> list[str]:
        if not paths:
            return []
        script = "\n".join(f"[ -s {shlex.quote(p)} ] && echo {shlex.quote(p)}" for p in paths[:50])
        rc, out = self.exec(cid, script + "\ntrue", user="root", timeout=60)
        return [l.strip() for l in out.splitlines() if l.strip() in paths]

    @staticmethod
    def _note_solve(tr: Trial, rc: int, out: str):
        tr.solve_rc = rc
        tr.solve_log_tail = out if len(out) <= 9200 else out[:3100] + _tail(out[3100:], 6000)
        tr.solve_infra = bool(INFRA_PATTERNS.search(out))
        if rc == 124:
            tr.error = "solution timed out"

    def _gut(self, cid: str, paths: list[str]) -> list[str]:
        """Empty every regular, non-trivial file in `paths`. Returns the files emptied."""
        script = (
            "import os,sys,json\n"
            "done=[]\n"
            "for p in json.load(sys.stdin):\n"
            "    try:\n"
            "        if os.path.islink(p) or not os.path.isfile(p): continue\n"
            "        if os.path.getsize(p) > 200*1024*1024: continue\n"
            "        open(p,'w').close(); done.append(p)\n"
            "    except Exception: pass\n"
            "print(json.dumps(done))\n"
        )
        payload = json.dumps(paths).encode()
        # Prefer python if the image has it; fall back to a shell loop.
        rc, out = _sh([self.d, "exec", "-i", "-u", "root", cid, "sh", "-c",
                       "command -v python3 >/dev/null 2>&1 && python3 -c " + shlex.quote(script)
                       + " || exit 99"], timeout=300, input_bytes=payload)
        if rc == 0:
            try:
                return json.loads(out.strip().splitlines()[-1])
            except (ValueError, IndexError):
                return []
        done = []
        for p in paths:
            q = shlex.quote(p)
            r, _ = self.exec(cid, f"[ -f {q} ] && [ ! -L {q} ] && : > {q} && echo ok", user="root", timeout=30)
            if r == 0:
                done.append(p)
        return done


def parse_reward(out: str) -> tuple[float | None, str]:
    lines = out.strip().splitlines()
    if not lines or lines[0].strip() == "NONE":
        return None, ""
    kind, body = lines[0].strip(), "\n".join(lines[1:]).strip()
    if kind == "TXT":
        m = re.search(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", body)
        return (float(m.group(0)) if m else None), body[:200]
    try:
        data = json.loads(body)
    except ValueError:
        return None, body[:200]
    if isinstance(data, (int, float)):
        return float(data), body[:200]
    if isinstance(data, dict):
        if isinstance(data.get("reward"), (int, float)):
            return float(data["reward"]), body[:200]
        nums = [float(v) for v in data.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums:
            return sum(nums) / len(nums), body[:200]
    return None, body[:200]


def _tail(s: str, n: int) -> str:
    return s if len(s) <= n else "..." + s[-n:]


def docker_available(docker: str = "docker") -> bool:
    rc, _ = _sh([docker, "info"], timeout=30)
    return rc == 0


def default_tools_dir() -> str | None:
    td = os.environ.get("ENVAUDIT_TOOLS")
    return td if td and Path(td, "uv").exists() else None
