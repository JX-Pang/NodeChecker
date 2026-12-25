import json
import os
import re
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests
import yaml

SKIP_KEYWORDS = (
    "剩余流量",
    "套餐到期",
    "距离下次",
    "官网",
    "地址发布",
    "过期时间",
    "流量重置",
    "使用前请",
    "节点超时",
    "刷新订阅",
    "建议更新",
    "群组",
    "频道",
    "防失联",
)

SUPPORTED_TYPES = {
    "vless",
    "vmess",
    "trojan",
    "ss",
    "ssr",
    "hysteria",
    "hysteria2",
    "tuic",
    "anytls",
    "wireguard",
    "socks5",
    "http",
    "snell",
    "ssh",
}

MULTIPLIER_PATTERNS = (
    re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*倍(?:率)?"),
    re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s*[xX×](?![a-zA-Z0-9])"),
    re.compile(r"(?<![a-zA-Z0-9])[xX×]\s*(\d+(?:\.\d+)?)(?!\d)"),
)


def parse_multiplier(name: str) -> float:
    """Extract billing multiplier (e.g. '0.1倍率', '0.01x') from node name."""
    for pat in MULTIPLIER_PATTERNS:
        m = pat.search(name)
        if m:
            try:
                val = float(m.group(1))
                if 0.0 <= val <= 100.0:
                    return val
            except ValueError:
                pass
    return 1.0


def format_bytes_gb(num: Optional[int]) -> Optional[float]:
    if num is None or num < 0:
        return None
    return round(num / (1024 ** 3), 2)


def mask_label(label: str) -> str:
    """Mask email addresses when exporting sanitized reports."""
    return re.sub(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", r"\1***@\2", label)


def is_placeholder_node(name: str) -> bool:
    if not name or not name.strip():
        return True
    return any(k in name for k in SKIP_KEYWORDS)


def sanitize_proxy(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name", "")).strip()
    ptype = str(raw.get("type", "")).strip().lower()
    server = str(raw.get("server", "")).strip()
    port = raw.get("port")
    if is_placeholder_node(name) or ptype not in SUPPORTED_TYPES or not server or port is None:
        return None
    try:
        port_int = int(port)
        if not (1 <= port_int <= 65535):
            return None
    except (TypeError, ValueError):
        return None

    p = dict(raw)
    p["name"] = name
    p["type"] = ptype
    p["server"] = server
    p["port"] = port_int
    for key in ("password", "uuid", "token", "username", "auth-str", "obfs-password", "sni", "servername"):
        if key in p and p[key] is not None:
            p[key] = str(p[key])
    if isinstance(p.get("reality-opts"), dict):
        ro = dict(p["reality-opts"])
        for rk in ("public-key", "short-id"):
            if rk in ro and ro[rk] is not None:
                ro[rk] = str(ro[rk])
        p["reality-opts"] = ro
    if isinstance(p.get("ws-opts"), dict):
        ws = dict(p["ws-opts"])
        if "path" in ws and ws["path"] is not None:
            ws["path"] = str(ws["path"])
        p["ws-opts"] = ws
    return p


def infer_network(proxy: Dict[str, Any]) -> str:
    ptype = proxy.get("type", "")
    if ptype in ("hysteria2", "hysteria", "tuic", "wireguard"):
        return "udp"
    net = proxy.get("network")
    if net:
        return str(net).lower()
    return "tcp"


def parse_yaml_content(content: str, airport_id: str, label: str, source_kind: str, sub_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Parse Clash/Mihomo YAML text into an airport dict (keeps raw proxies only in memory)."""
    data = yaml.safe_load(content)
    if not isinstance(data, dict):
        raise ValueError("订阅文件不是有效的 Clash/Mihomo YAML 格式")
    raw_proxies = data.get("proxies")
    if not isinstance(raw_proxies, list):
        raise ValueError("未在配置中找到 proxies 节点列表")

    nodes = []
    type_counts: Dict[str, int] = {}
    skipped = 0
    seen_names = set()
    for item in raw_proxies:
        p = sanitize_proxy(item)
        if not p:
            skipped += 1
            continue
        # Ensure unique name within the airport
        base_name = p["name"]
        unique_orig = base_name
        idx = 2
        while unique_orig in seen_names:
            unique_orig = f"{base_name} #{idx}"
            idx += 1
        seen_names.add(unique_orig)
        p["name"] = unique_orig
        net = infer_network(p)
        t = p["type"]
        type_counts[t] = type_counts.get(t, 0) + 1
        nodes.append({
            "name": unique_orig,
            "type": t,
            "network": net,
            "multiplier": parse_multiplier(unique_orig),
            "raw": p,
        })

    if not nodes:
        raise ValueError("解析后没有可用的有效代理节点")

    traffic = None
    if isinstance(sub_info, dict) and sub_info.get("total"):
        used = int(sub_info.get("upload", 0) or 0) + int(sub_info.get("download", 0) or 0)
        total = int(sub_info.get("total", 0) or 0)
        remain = max(0, total - used)
        expire_ts = int(sub_info.get("expire", 0) or 0)
        traffic = {
            "used_gb": format_bytes_gb(used),
            "total_gb": format_bytes_gb(total),
            "remain_gb": format_bytes_gb(remain),
            "expire_ts": expire_ts if expire_ts > 0 else None,
        }

    return {
        "id": airport_id,
        "label": label,
        "display_label": mask_label(label),
        "source_kind": source_kind,
        "node_count": len(nodes),
        "skipped_count": skipped,
        "type_counts": type_counts,
        "traffic": traffic,
        "nodes": nodes,
    }


def _parse_sub_info_json(val: Any) -> Optional[Dict[str, Any]]:
    if not val:
        return None
    if isinstance(val, dict):
        return val
    try:
        return json.loads(str(val))
    except Exception:
        return None


def _parse_userinfo_header(header: str) -> Optional[Dict[str, Any]]:
    if not header:
        return None
    info: Dict[str, Any] = {}
    for part in header.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip().lower()
            try:
                info[k] = int(v.strip())
            except ValueError:
                pass
    return info if info.get("total") else None


def discover_flclash_airports() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Read-only discovery of airports imported in local FlClash."""
    appdata = os.environ.get("APPDATA", "")
    fl_dir = os.path.join(appdata, "com.follow", "clash")
    profiles_dir = os.path.join(fl_dir, "profiles")
    db_path = os.path.join(fl_dir, "database.sqlite")
    if not os.path.isdir(profiles_dir):
        return [], "未检测到本地 FlClash 配置目录"

    meta_map: Dict[str, Dict[str, Any]] = {}
    if os.path.isfile(db_path):
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
            cur = conn.cursor()
            # Never query the `url` column!
            rows = cur.execute('SELECT "id", "label", "subscription_info" FROM "profiles"').fetchall()
            for pid, label, sub_info in rows:
                meta_map[str(pid)] = {
                    "label": str(label or pid),
                    "sub_info": _parse_sub_info_json(sub_info),
                }
            conn.close()
        except Exception:
            pass

    airports: List[Dict[str, Any]] = []
    errors: List[str] = []
    for fname in sorted(os.listdir(profiles_dir)):
        if not fname.lower().endswith((".yaml", ".yml")):
            continue
        pid = os.path.splitext(fname)[0]
        fpath = os.path.join(profiles_dir, fname)
        meta = meta_map.get(pid, {})
        label = meta.get("label") or pid
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            ap = parse_yaml_content(
                content,
                airport_id=f"flclash_{pid}",
                label=label,
                source_kind="FlClash 本地配置",
                sub_info=meta.get("sub_info"),
            )
            airports.append(ap)
        except Exception as e:
            errors.append(f"{mask_label(label)}: {e}")

    note = ("部分配置读取失败: " + "；".join(errors)) if errors else None
    return airports, note


def load_yaml_file(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"找不到文件: {path}")
    label = os.path.splitext(os.path.basename(path))[0]
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    aid = f"file_{uuid.uuid4().hex[:8]}"
    return parse_yaml_content(content, aid, label, "本地 YAML 文件")


def load_subscription_url(url: str, custom_label: str = "", use_system_proxy: bool = True) -> Dict[str, Any]:
    """Fetch subscription YAML into memory only (URL is never persisted or exported)."""
    url = url.strip()
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("订阅链接必须以 http:// 或 https:// 开头")

    headers = {"User-Agent": "clash-verge/v2.0 mihomo/1.19"}
    session = requests.Session()
    session.trust_env = use_system_proxy
    resp = session.get(url, headers=headers, timeout=20)
    resp.raise_for_status()
    sub_info = _parse_userinfo_header(resp.headers.get("subscription-userinfo", ""))
    label = custom_label.strip() or f"导入订阅-{time.strftime('%H%M%S')}"
    aid = f"sub_{uuid.uuid4().hex[:8]}"
    return parse_yaml_content(resp.text, aid, label, "订阅链接（仅内存）", sub_info=sub_info)


def airport_summary(ap: Dict[str, Any]) -> Dict[str, Any]:
    """Return safe, secret-free summary dict for UI display."""
    return {
        "id": ap["id"],
        "label": ap["display_label"],
        "source_kind": ap["source_kind"],
        "node_count": ap["node_count"],
        "skipped_count": ap["skipped_count"],
        "type_counts": ap["type_counts"],
        "traffic": ap["traffic"],
    }
