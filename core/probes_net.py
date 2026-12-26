import math
import time
from typing import Any, Dict, List, Optional

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def make_session(port: int) -> requests.Session:
    px = f"http://127.0.0.1:{port}"
    s = requests.Session()
    s.trust_env = False
    s.proxies = {"http": px, "https": px}
    s.headers.update({
        "User-Agent": UA,
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


def parse_cf_trace(text: str) -> Dict[str, str]:
    info: Dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()
    return info


def mask_ip(ip: str) -> str:
    """Partially mask IPv4/IPv6 for safer display/export if needed."""
    if not ip:
        return ""
    if ":" in ip:
        parts = ip.split(":")
        return ":".join(parts[:3]) + ":*"
    parts = ip.split(".")
    if len(parts) == 4:
        return f"{parts[0]}.{parts[1]}.*.*"
    return ip


def probe_alive_and_trace(port: int, timeout_204: float = 7.0, timeout_trace: float = 8.0) -> Dict[str, Any]:
    """Stage 0: liveness check (multi-endpoint retry) + Cloudflare exit trace."""
    s = make_session(port)
    rtts: List[int] = []
    last_reason = ""
    probe_urls = (
        "http://www.gstatic.com/generate_204",
        "http://cp.cloudflare.com/generate_204",
        "http://www.gstatic.com/generate_204",
    )
    try:
        for i, url in enumerate(probe_urls):
            t0 = time.perf_counter()
            try:
                with s.get(url, timeout=timeout_204, headers={"Connection": "close"}) as r:
                    if r.status_code in (200, 204):
                        rtts.append(int((time.perf_counter() - t0) * 1000))
                        # If first try succeeded, stop early to keep fast nodes snappy
                        if i == 0:
                            break
                    elif r.status_code == 502:
                        last_reason = "代理返回 502（节点入口超时或握手被断开）"
                    else:
                        last_reason = f"探测返回 HTTP {r.status_code}"
            except Exception as e:
                msg = str(e).lower()
                if "timed out" in msg or "timeout" in msg:
                    last_reason = "连接超时"
                else:
                    last_reason = "连接中断 / 握手失败"
            if not rtts and i < len(probe_urls) - 1:
                time.sleep(0.35)

        if not rtts:
            return {
                "alive": False,
                "init_rtt_ms": None,
                "cf_ip": "",
                "cf_ip_masked": "",
                "cf_loc": "",
                "cf_colo": "",
                "fail_reason": last_reason or "无法访问 204 探测页",
            }

        cf_ip = ""
        cf_loc = ""
        cf_colo = ""
        try:
            with s.get("https://www.cloudflare.com/cdn-cgi/trace", timeout=timeout_trace) as r:
                if r.status_code == 200:
                    info = parse_cf_trace(r.text)
                    cf_ip = info.get("ip", "")
                    cf_loc = info.get("loc", "")
                    cf_colo = info.get("colo", "")
        except Exception:
            cf_loc = "?"

        return {
            "alive": True,
            "init_rtt_ms": min(rtts),
            "cf_ip": cf_ip,
            "cf_ip_masked": mask_ip(cf_ip),
            "cf_loc": cf_loc,
            "cf_colo": cf_colo,
            "fail_reason": "",
        }
    finally:
        s.close()


def _percentile(sorted_vals: List[int], p: float) -> Optional[int]:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return int(sorted_vals[int(k)])
    return int(round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)))


def probe_stability(port: int, count: int = 6, timeout: float = 5.0) -> Dict[str, Any]:
    """Stage 2: multi-sample latency, P50/P95, jitter and failure rate."""
    s = make_session(port)
    samples: List[Optional[int]] = []
    probe_urls = (
        "http://www.gstatic.com/generate_204",
        "http://cp.cloudflare.com/generate_204",
    )
    try:
        for i in range(count):
            url = probe_urls[i % len(probe_urls)]
            t0 = time.perf_counter()
            try:
                with s.get(url, timeout=timeout, headers={"Connection": "close"}) as r:
                    if r.status_code in (200, 204):
                        samples.append(int((time.perf_counter() - t0) * 1000))
                    else:
                        samples.append(None)
            except Exception:
                samples.append(None)
    finally:
        s.close()

    ok = [x for x in samples if x is not None]
    fail_count = len(samples) - len(ok)
    loss_pct = round(fail_count / len(samples) * 100, 1) if samples else 100.0
    if not ok:
        return {
            "samples": samples,
            "p50_ms": None,
            "p95_ms": None,
            "avg_ms": None,
            "jitter_ms": None,
            "loss_pct": loss_pct,
        }

    ok_sorted = sorted(ok)
    diffs = [abs(ok[i] - ok[i - 1]) for i in range(1, len(ok))]
    jitter = int(round(sum(diffs) / len(diffs))) if diffs else 0
    return {
        "samples": samples,
        "p50_ms": _percentile(ok_sorted, 0.50),
        "p95_ms": _percentile(ok_sorted, 0.95),
        "avg_ms": int(round(sum(ok) / len(ok))),
        "jitter_ms": jitter,
        "loss_pct": loss_pct,
    }


def probe_bandwidth(
    port: int,
    down_bytes: int = 2_000_000,
    test_upload: bool = False,
    up_bytes: int = 1_000_000,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Stage 3: sequential download (and optional upload) bandwidth test."""
    s = make_session(port)
    res: Dict[str, Any] = {
        "down_bytes": 0,
        "down_sec": 0.0,
        "down_kbs": 0.0,
        "down_mbs": 0.0,
        "down_mbps": 0.0,
        "down_partial": False,
        "up_bytes": None,
        "up_sec": None,
        "up_kbs": None,
        "up_mbs": None,
        "up_mbps": None,
    }
    try:
        # Download test
        size = 0
        t0 = time.perf_counter()
        partial = False
        try:
            url = f"https://speed.cloudflare.com/__down?bytes={int(down_bytes)}"
            with s.get(url, stream=True, timeout=(4.0, timeout)) as r:
                r.raise_for_status()
                for chunk in r.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if time.perf_counter() - t0 >= timeout:
                        partial = True
                        break
        except Exception:
            partial = True
        elapsed = max(0.01, time.perf_counter() - t0)
        if size > 0:
            kbs = (size / 1024.0) / elapsed
            mbs = (size / (1024.0 * 1024.0)) / elapsed
            mbps = (size * 8.0 / 1_000_000.0) / elapsed
            res.update({
                "down_bytes": size,
                "down_sec": round(elapsed, 2),
                "down_kbs": round(kbs, 1),
                "down_mbs": round(mbs, 2),
                "down_mbps": round(mbps, 2),
                "down_partial": partial or (size < down_bytes),
            })

        # Optional upload test
        if test_upload:
            payload = b"0" * int(up_bytes)
            u_size = 0
            ut0 = time.perf_counter()
            try:
                with s.post(
                    "https://speed.cloudflare.com/__up",
                    data=payload,
                    headers={"Content-Type": "application/octet-stream"},
                    timeout=(6.0, timeout),
                ) as r:
                    if r.status_code in (200, 204):
                        u_size = len(payload)
            except Exception:
                pass
            u_elapsed = max(0.01, time.perf_counter() - ut0)
            if u_size > 0:
                res.update({
                    "up_bytes": u_size,
                    "up_sec": round(u_elapsed, 2),
                    "up_kbs": round((u_size / 1024.0) / u_elapsed, 1),
                    "up_mbs": round((u_size / (1024.0 * 1024.0)) / u_elapsed, 2),
                    "up_mbps": round((u_size * 8.0 / 1_000_000.0) / u_elapsed, 2),
                })
            else:
                res.update({"up_bytes": 0, "up_sec": round(u_elapsed, 2), "up_kbs": 0.0, "up_mbs": 0.0, "up_mbps": 0.0})
    finally:
        s.close()

    return res
