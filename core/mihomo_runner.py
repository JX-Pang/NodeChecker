import atexit
import os
import shutil
import socket
import subprocess
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import yaml

from core.paths import get_mihomo_path, get_temp_dir

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_ACTIVE_RUNNERS: List["MihomoRunner"] = []


def cleanup_stale_temp_dirs() -> None:
    """Best-effort cleanup of leftover temporary run folders from crashes."""
    tdir = get_temp_dir()
    if not os.path.isdir(tdir):
        return
    now = time.time()
    for name in os.listdir(tdir):
        if not name.startswith("run_"):
            continue
        p = os.path.join(tdir, name)
        if os.path.isdir(p) and (now - os.path.getmtime(p)) > 3600:
            shutil.rmtree(p, ignore_errors=True)


def _allocate_ports(count: int) -> List[int]:
    """Reserve `count` distinct ephemeral localhost ports."""
    socks = []
    ports = []
    try:
        for _ in range(count):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            ports.append(s.getsockname()[1])
            socks.append(s)
    finally:
        for s in socks:
            try:
                s.close()
            except Exception:
                pass
    return ports


def _wait_port(port: int, timeout: float = 12.0, proc: Optional[subprocess.Popen] = None) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.25)
        try:
            s.connect(("127.0.0.1", port))
            return True
        except OSError:
            time.sleep(0.15)
        finally:
            s.close()
    return False


class MihomoRunner:
    def __init__(self, mihomo_path: Optional[str] = None):
        self.mihomo_path = mihomo_path or get_mihomo_path()
        self.run_dir: Optional[str] = None
        self.cfg_path: Optional[str] = None
        self.proc: Optional[subprocess.Popen] = None
        self._closed = False
        _ACTIVE_RUNNERS.append(self)

    def _build_config(self, items: List[Dict[str, Any]], ports: List[int]) -> Dict[str, Any]:
        proxies = []
        listeners = []
        for idx, (item, port) in enumerate(zip(items, ports)):
            proxy_copy = dict(item["raw"])
            unique_name = f"N{idx:04d}"
            proxy_copy["name"] = unique_name
            proxies.append(proxy_copy)
            listeners.append({
                "name": f"in-{port}",
                "type": "mixed",
                "port": port,
                "listen": "127.0.0.1",
                "proxy": unique_name,
            })

        return {
            "mixed-port": 0,
            "port": 0,
            "socks-port": 0,
            "allow-lan": False,
            "bind-address": "127.0.0.1",
            "mode": "rule",
            "log-level": "silent",
            "ipv6": False,
            "unified-delay": True,
            "tcp-concurrent": True,
            "tun": {"enable": False},
            "dns": {
                "enable": True,
                "ipv6": False,
                "enhanced-mode": "normal",
                "default-nameserver": ["223.5.5.5", "119.29.29.29"],
                "nameserver": ["223.5.5.5", "119.29.29.29"],
                "proxy-server-nameserver": [
                    "https://223.5.5.5/dns-query",
                    "https://1.12.12.12/dns-query",
                    "https://doh.pub/dns-query",
                    "223.5.5.5",
                    "119.29.29.29",
                ],
            },
            "proxies": proxies,
            "listeners": listeners,
            "rules": ["MATCH,DIRECT"],
        }

    def _validate_config(self, cfg_path: str) -> Tuple[bool, str]:
        try:
            r = subprocess.run(
                [self.mihomo_path, "-t", "-d", self.run_dir, "-f", cfg_path],
                capture_output=True,
                text=True,
                errors="ignore",
                timeout=20,
                creationflags=CREATE_NO_WINDOW,
            )
            if r.returncode == 0:
                return True, ""
            return False, (r.stdout + "\n" + r.stderr).strip()
        except Exception as e:
            return False, str(e)

    def _filter_valid_items(self, items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Fast full-batch check; falls back to per-node validation only if batch fails."""
        ports = _allocate_ports(len(items))
        cfg = self._build_config(items, ports)
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
        ok, err = self._validate_config(self.cfg_path)
        if ok:
            return items, []

        valid, invalid = [], []
        for item in items:
            p = _allocate_ports(1)
            single_cfg = self._build_config([item], p)
            with open(self.cfg_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(single_cfg, f, allow_unicode=True, sort_keys=False)
            ok_one, err_one = self._validate_config(self.cfg_path)
            if ok_one:
                valid.append(item)
            else:
                invalid.append({"item": item, "error": err_one[:160]})
        if not valid:
            raise RuntimeError(f"所有节点均未通过 mihomo 配置校验：{err[:300]}")
        return valid, invalid

    def start(self, items: List[Dict[str, Any]]) -> Tuple[List[Tuple[Dict[str, Any], int]], List[Dict[str, Any]]]:
        if not os.path.isfile(self.mihomo_path):
            raise FileNotFoundError(f"未找到内置内核: {self.mihomo_path}")
        if not items:
            return [], []

        cleanup_stale_temp_dirs()
        self.run_dir = os.path.join(get_temp_dir(), f"run_{uuid.uuid4().hex[:10]}")
        os.makedirs(self.run_dir, exist_ok=True)
        self.cfg_path = os.path.join(self.run_dir, "runtime.yaml")

        valid_items, invalid_items = self._filter_valid_items(items)
        ports = _allocate_ports(len(valid_items))
        cfg = self._build_config(valid_items, ports)
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)

        self.proc = subprocess.Popen(
            [self.mihomo_path, "-d", self.run_dir, "-f", self.cfg_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )

        # Wait for first and last listeners to become ready
        ready = _wait_port(ports[0], timeout=12.0, proc=self.proc)
        if ready and len(ports) > 1:
            ready = _wait_port(ports[-1], timeout=6.0, proc=self.proc)
        if not ready:
            self.stop()
            raise RuntimeError("隔离测试内核启动失败或监听端口未就绪")

        return list(zip(valid_items, ports)), invalid_items

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                        self.proc.wait(timeout=2)
            except Exception:
                pass
            self.proc = None

        if self.run_dir and os.path.isdir(self.run_dir):
            # Retry briefly in case Windows file lock lingers after kill
            for _ in range(5):
                try:
                    shutil.rmtree(self.run_dir)
                    break
                except OSError:
                    time.sleep(0.15)
            self.run_dir = None
            self.cfg_path = None


@atexit.register
def _cleanup_all_runners() -> None:
    for r in list(_ACTIVE_RUNNERS):
        try:
            r.stop()
        except Exception:
            pass
