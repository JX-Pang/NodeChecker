import csv
import html
import json
import os
import time
from typing import Any, Dict, List

import yaml

from core.loader import mask_label
from core.paths import APP_VERSION, get_reports_dir

AI_ORDER = [
    ("gemini", "Gemini"),
    ("openai", "OpenAI"),
    ("claude", "Claude"),
    ("ms_copilot", "MS Copilot"),
    ("gh_copilot", "GH Copilot"),
]


def _sanitize_row_for_export(row: Dict[str, Any]) -> Dict[str, Any]:
    """Strictly omit any secrets, raw proxy configs, hostnames, or unmasked emails."""
    return {
        "airport": mask_label(str(row.get("airport", ""))),
        "name": str(row.get("name", "")),
        "type": str(row.get("type", "")),
        "network": str(row.get("network", "")),
        "multiplier": row.get("multiplier", 1.0),
        "alive": bool(row.get("alive", False)),
        "cf_loc": row.get("cf_loc", ""),
        "cf_colo": row.get("cf_colo", ""),
        "cf_ip_masked": row.get("cf_ip_masked", ""),
        "init_rtt_ms": row.get("init_rtt_ms"),
        "p50_ms": row.get("p50_ms"),
        "p95_ms": row.get("p95_ms"),
        "jitter_ms": row.get("jitter_ms"),
        "loss_pct": row.get("loss_pct"),
        "speed_tested": bool(row.get("speed_tested", False)),
        "down_kbs": row.get("down_kbs"),
        "down_mbs": row.get("down_mbs"),
        "down_mbps": row.get("down_mbps"),
        "down_partial": bool(row.get("down_partial", False)),
        "up_mbs": row.get("up_mbs"),
        "up_mbps": row.get("up_mbps"),
        "ai": row.get("ai") or {},
        "score": row.get("score", 0.0),
        "note": str(row.get("note", "")),
    }


def build_report_payload(results: List[Dict[str, Any]], meta: Dict[str, Any]) -> Dict[str, Any]:
    sanitized = [_sanitize_row_for_export(r) for r in results]
    sanitized.sort(key=lambda x: (-float(x.get("score", 0)), x.get("p50_ms") or 99999))
    return {
        "app": "NodeChecker",
        "version": APP_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "meta": meta,
        "results": sanitized,
    }


def save_history_json(results: List[Dict[str, Any]], meta: Dict[str, Any]) -> str:
    payload = build_report_payload(results, meta)
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = os.path.join(get_reports_dir(), f"report_{ts}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def list_history_reports() -> List[Dict[str, Any]]:
    rdir = get_reports_dir()
    items = []
    for fname in sorted(os.listdir(rdir), reverse=True):
        if not (fname.startswith("report_") and fname.endswith(".json")):
            continue
        p = os.path.join(rdir, fname)
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            rows = data.get("results") or []
            alive = sum(1 for r in rows if r.get("alive"))
            gem = sum(1 for r in rows if ((r.get("ai") or {}).get("gemini") or {}).get("status") == "ok")
            oai = sum(1 for r in rows if ((r.get("ai") or {}).get("openai") or {}).get("status") == "ok")
            cla = sum(1 for r in rows if ((r.get("ai") or {}).get("claude") or {}).get("status") == "ok")
            items.append({
                "filename": fname,
                "path": p,
                "generated_at": data.get("generated_at", ""),
                "total": len(rows),
                "alive": alive,
                "gemini_ok": gem,
                "openai_ok": oai,
                "claude_ok": cla,
                "meta": data.get("meta") or {},
            })
        except Exception:
            pass
    return items[:40]


def load_history_report(filename: str) -> Dict[str, Any]:
    safe = os.path.basename(filename)
    path = os.path.join(get_reports_dir(), safe)
    if not os.path.isfile(path):
        raise FileNotFoundError("报告文件不存在")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def export_csv(results: List[Dict[str, Any]], out_path: str) -> str:
    rows = [_sanitize_row_for_export(r) for r in results]
    rows.sort(key=lambda x: (-float(x.get("score", 0)), x.get("p50_ms") or 99999))
    headers = [
        "综合分", "机场", "节点名称", "协议", "网络", "倍率", "存活", "出口国家", "机房", "出口IP(脱敏)",
        "Gemini", "Gemini地区", "OpenAI", "OpenAI地区", "Claude", "Claude地区",
        "MS Copilot", "GH Copilot",
        "P50(ms)", "P95(ms)", "抖动(ms)", "丢包率(%)", "下行(MB/s)", "下行(Mbps)", "上行(MB/s)", "备注",
    ]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for r in rows:
            ai = r["ai"]
            w.writerow([
                r["score"],
                r["airport"],
                r["name"],
                r["type"],
                r["network"],
                r["multiplier"],
                "是" if r["alive"] else "否",
                r["cf_loc"],
                r["cf_colo"],
                r["cf_ip_masked"],
                (ai.get("gemini") or {}).get("label", "-"),
                (ai.get("gemini") or {}).get("region", ""),
                (ai.get("openai") or {}).get("label", "-"),
                (ai.get("openai") or {}).get("region", ""),
                (ai.get("claude") or {}).get("label", "-"),
                (ai.get("claude") or {}).get("region", ""),
                (ai.get("ms_copilot") or {}).get("label", "-"),
                (ai.get("gh_copilot") or {}).get("label", "-"),
                r["p50_ms"] if r["p50_ms"] is not None else "",
                r["p95_ms"] if r["p95_ms"] is not None else "",
                r["jitter_ms"] if r["jitter_ms"] is not None else "",
                r["loss_pct"] if r["loss_pct"] is not None else "",
                r["down_mbs"] if r["down_mbs"] is not None else "",
                r["down_mbps"] if r["down_mbps"] is not None else "",
                r["up_mbs"] if r["up_mbs"] is not None else "",
                r["note"],
            ])
    return out_path


def export_html(results: List[Dict[str, Any]], meta: Dict[str, Any], out_path: str) -> str:
    payload = build_report_payload(results, meta)
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    gen_at = html.escape(payload["generated_at"])

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>NodeChecker 检测报告 - {gen_at}</title>
<style>
  :root {{ --bg:#f4f6fb; --card:#fff; --text:#18212f; --muted:#64748b; --border:#e2e8f0; --ok:#0f9d58; --risk:#d97706; --chal:#b45309; --bad:#dc2626; --accent:#2563eb; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); padding:24px; }}
  .wrap {{ max-width:1360px; margin:0 auto; }}
  h1 {{ margin:0 0 6px; font-size:22px; }}
  .sub {{ color:var(--muted); font-size:13px; margin-bottom:18px; }}
  .bar {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:14px; }}
  .chip {{ border:1px solid var(--border); background:var(--card); padding:6px 12px; border-radius:999px; font-size:12px; cursor:pointer; }}
  .chip.active {{ background:var(--accent); color:#fff; border-color:var(--accent); }}
  input[type=search] {{ padding:7px 12px; border:1px solid var(--border); border-radius:8px; font-size:13px; min-width:220px; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; overflow:auto; box-shadow:0 2px 10px rgba(15,23,42,.04); }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th,td {{ padding:10px 12px; border-bottom:1px solid var(--border); text-align:left; white-space:nowrap; }}
  th {{ background:#f8fafc; position:sticky; top:0; cursor:pointer; user-select:none; color:#334155; font-weight:600; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
  .b-ok {{ background:#dcfce7; color:#15803d; }}
  .b-risk {{ background:#ffedd5; color:#c2410c; }}
  .b-challenge {{ background:#fef3c7; color:#a16207; }}
  .b-blocked {{ background:#fee2e2; color:#b91c1c; }}
  .b-error,.b-skip {{ background:#f1f5f9; color:#64748b; }}
  .score {{ font-weight:700; color:var(--accent); }}
  .muted {{ color:var(--muted); font-size:12px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>NodeChecker 节点 AI 与性能检测报告</h1>
  <div class="sub">生成时间：{gen_at} · 已自动脱敏（不含订阅链接、密钥、UUID 或服务器域名）</div>
  <div class="bar" id="filters">
    <input type="search" id="q" placeholder="搜索节点名 / 机场 / 国家..."/>
    <button class="chip active" data-f="all">全部</button>
    <button class="chip" data-f="gemini">Gemini 可用</button>
    <button class="chip" data-f="openai">OpenAI 可用</button>
    <button class="chip" data-f="claude">Claude 可用</button>
    <button class="chip" data-f="ms_copilot">MS Copilot 可用</button>
    <button class="chip" data-f="gh_copilot">GH Copilot 可用</button>
    <button class="chip" data-f="allai">AI 全通</button>
    <button class="chip" data-f="noloss">0% 丢包</button>
  </div>
  <div class="card">
    <table>
      <thead><tr>
        <th data-k="score">评分</th>
        <th data-k="airport">机场</th>
        <th data-k="name">节点</th>
        <th data-k="type">协议</th>
        <th data-k="multiplier">倍率</th>
        <th data-k="cf_loc">出口</th>
        <th>Gemini</th><th>OpenAI</th><th>Claude</th><th>MS Copilot</th><th>GH Copilot</th>
        <th data-k="p50_ms">P50</th>
        <th data-k="p95_ms">P95</th>
        <th data-k="loss_pct">丢包</th>
        <th data-k="down_mbs">下行</th>
        <th data-k="up_mbs">上行</th>
      </tr></thead>
      <tbody id="tb"></tbody>
    </table>
  </div>
</div>
<script>
const DATA = {data_json};
let filter = 'all', sortKey = 'score', sortAsc = false;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
const badge = (obj) => {{
  if (!obj || !obj.status) return '<span class="badge b-skip">-</span>';
  const r = obj.region ? ' ' + esc(obj.region) : '';
  return `<span class="badge b-${{esc(obj.status)}}" title="${{esc(obj.detail || '')}}">${{esc(obj.label)}}${{r}}</span>`;
}};
function render() {{
  const q = document.getElementById('q').value.trim().toLowerCase();
  let rows = DATA.results.filter(r => {{
    if (q && !`${{r.airport}} ${{r.name}} ${{r.cf_loc}} ${{r.type}}`.toLowerCase().includes(q)) return false;
    const ok = k => (r.ai && r.ai[k] && r.ai[k].status === 'ok');
    if (filter === 'gemini') return ok('gemini');
    if (filter === 'openai') return ok('openai');
    if (filter === 'claude') return ok('claude');
    if (filter === 'ms_copilot') return ok('ms_copilot');
    if (filter === 'gh_copilot') return ok('gh_copilot');
    if (filter === 'allai') return ['gemini','openai','claude','ms_copilot','gh_copilot'].every(ok);
    if (filter === 'noloss') return r.alive && r.loss_pct === 0;
    return true;
  }});
  rows.sort((a,b) => {{
    let va = a[sortKey], vb = b[sortKey];
    if (va == null) va = sortAsc ? 1e9 : -1e9;
    if (vb == null) vb = sortAsc ? 1e9 : -1e9;
    if (typeof va === 'string') return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
    return sortAsc ? va - vb : vb - va;
  }});
  document.getElementById('tb').innerHTML = rows.map(r => `<tr>
    <td class="score">${{r.score ?? 0}}</td>
    <td>${{esc(r.airport)}}</td>
    <td title="${{esc(r.note || '')}}">${{esc(r.name)}}</td>
    <td class="muted">${{esc(r.type)}}/${{esc(r.network)}}</td>
    <td>${{r.multiplier}}x</td>
    <td>${{esc(r.cf_loc || '-')}} <span class="muted">${{esc(r.cf_colo || '')}}</span></td>
    <td>${{badge(r.ai?.gemini)}}</td>
    <td>${{badge(r.ai?.openai)}}</td>
    <td>${{badge(r.ai?.claude)}}</td>
    <td>${{badge(r.ai?.ms_copilot)}}</td>
    <td>${{badge(r.ai?.gh_copilot)}}</td>
    <td>${{r.p50_ms != null ? r.p50_ms + ' ms' : '-'}}</td>
    <td>${{r.p95_ms != null ? r.p95_ms + ' ms' : '-'}}</td>
    <td>${{r.loss_pct != null ? r.loss_pct + '%' : '-'}}</td>
    <td>${{r.speed_tested ? ((r.down_mbs || 0) > 0 ? (r.down_mbs + ' MB/s') : '<span class="muted">失败/跳过</span>') : (r.alive ? '<span class="muted">未测</span>' : '-')}}</td>
    <td>${{r.up_mbs != null ? (r.up_mbs + ' MB/s') : '-'}}</td>
  </tr>`).join('');
}}
document.querySelectorAll('.chip').forEach(el => el.onclick = () => {{
  document.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));
  el.classList.add('active'); filter = el.dataset.f; render();
}});
document.getElementById('q').oninput = render;
document.querySelectorAll('th[data-k]').forEach(th => th.onclick = () => {{
  const k = th.dataset.k;
  if (sortKey === k) sortAsc = !sortAsc; else {{ sortKey = k; sortAsc = (k === 'p50_ms' || k === 'p95_ms' || k === 'loss_pct'); }}
  render();
}});
render();
</script>
</body></html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return out_path


def export_flclash_groups(results: List[Dict[str, Any]], out_path: str, top_n: int = 8) -> str:
    """Export secret-free proxy-groups YAML snippet referencing top node names."""
    alive = [r for r in results if r.get("alive")]
    alive.sort(key=lambda x: (-float(x.get("score", 0)), x.get("p50_ms") or 99999))

    def top_names(pred):
        picked = []
        seen = set()
        for r in alive:
            if pred(r):
                nm = r["name"]
                if nm not in seen:
                    seen.add(nm)
                    picked.append(nm)
            if len(picked) >= top_n:
                break
        return picked

    def is_ok(r, k):
        return ((r.get("ai") or {}).get(k) or {}).get("status") == "ok"

    groups = []
    specs = [
        ("AI全能优选", lambda r: all(is_ok(r, k) for k in ("gemini", "openai", "claude"))),
        ("Gemini优选", lambda r: is_ok(r, "gemini")),
        ("OpenAI优选", lambda r: is_ok(r, "openai")),
        ("Claude优选", lambda r: is_ok(r, "claude")),
        ("Copilot优选", lambda r: is_ok(r, "ms_copilot") and is_ok(r, "gh_copilot")),
        ("高速稳定优选", lambda r: (r.get("loss_pct") or 100) <= 10 and (r.get("down_mbs") or 0) > 0),
    ]
    for gname, pred in specs:
        names = top_names(pred)
        if names:
            groups.append({
                "name": gname,
                "type": "select",
                "proxies": names,
            })

    header = (
        "# NodeChecker 生成的 FlClash 推荐策略组片段（不含任何密钥或服务器地址）\n"
        f"# 生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        "# 使用说明: 仅当对应机场配置包含同名节点时生效，建议配合 FlClash 覆写功能使用\n"
    )
    body = yaml.safe_dump({"proxy-groups": groups}, allow_unicode=True, sort_keys=False)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header + body)
    return out_path
