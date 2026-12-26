import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from core.exporter import save_history_json
from core.mihomo_runner import MihomoRunner
from core.probes_ai import probe_all_ai
from core.probes_net import probe_alive_and_trace, probe_bandwidth, probe_stability
from core.scoring import compute_score, count_ai_ok


class CheckEngine:
    def __init__(self):
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._runner: Optional[MihomoRunner] = None
        self.state: Dict[str, Any] = self._idle_state()

    def _idle_state(self) -> Dict[str, Any]:
        return {
            "running": False,
            "stopping": False,
            "stage": "idle",
            "stage_text": "等待开始检测",
            "done": 0,
            "total": 0,
            "percent": 0,
            "started_at": None,
            "finished_at": None,
            "elapsed_sec": 0,
            "error": None,
            "last_report_path": None,
            "results": [],
        }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            st = dict(self.state)
            st["results"] = [dict(r, ai=dict(r.get("ai") or {})) for r in self.state["results"]]
            if st["running"] and st["started_at"]:
                st["elapsed_sec"] = round(time.time() - st["started_at"], 1)
            return st

    def is_running(self) -> bool:
        with self._lock:
            return bool(self.state["running"])

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            if self.state["running"]:
                self.state["stopping"] = True
                self.state["stage_text"] = "正在停止并清理临时内核..."
        runner = self._runner
        if runner:
            threading.Thread(target=runner.stop, daemon=True).start()

    def start(self, items: List[Dict[str, Any]], options: Dict[str, Any]) -> None:
        if self.is_running():
            raise RuntimeError("当前已有检测任务正在运行")
        if not items:
            raise ValueError("请至少选择一个包含有效节点的机场")

        self._stop_event.clear()
        with self._lock:
            self.state = {
                "running": True,
                "stopping": False,
                "stage": "starting",
                "stage_text": f"正在校验并启动隔离 mihomo 内核（{len(items)} 个节点）...",
                "done": 0,
                "total": len(items),
                "percent": 0,
                "started_at": time.time(),
                "finished_at": None,
                "elapsed_sec": 0,
                "error": None,
                "last_report_path": None,
                "results": [],
            }
        self._thread = threading.Thread(target=self._run, args=(items, options), daemon=True)
        self._thread.start()

    def _set_stage(self, stage: str, text: str, done: Optional[int] = None, total: Optional[int] = None, pct: Optional[int] = None) -> None:
        with self._lock:
            self.state["stage"] = stage
            self.state["stage_text"] = text
            if done is not None:
                self.state["done"] = done
            if total is not None:
                self.state["total"] = total
            if pct is not None:
                self.state["percent"] = max(0, min(100, int(pct)))

    def _upsert_row(self, row: Dict[str, Any]) -> None:
        with self._lock:
            idx = row["_idx"]
            for i, existing in enumerate(self.state["results"]):
                if existing["_idx"] == idx:
                    self.state["results"][i] = row
                    return
            self.state["results"].append(row)

    def _run(self, items: List[Dict[str, Any]], options: Dict[str, Any]) -> None:
        runner = MihomoRunner()
        self._runner = runner
        checks = options.get("checks") or {}
        mode = options.get("mode", "balanced")  # quick / balanced / full
        workers = max(2, min(16, int(options.get("workers", 8))))
        stability_samples = int(options.get("stability_samples", 4 if mode == "quick" else (6 if mode == "balanced" else 8)))
        speed_scope = str(options.get("speed_scope", "none" if mode == "quick" else "all"))  # all / latency_top / ai_top / none
        do_speed = bool(options.get("do_speed", speed_scope != "none")) and speed_scope != "none"
        speed_top_n = int(options.get("speed_top_n", 15))
        down_mb = float(options.get("down_mb", 2 if mode != "full" else 5))
        down_bytes = max(512_000, int(down_mb * 1_000_000))
        test_upload = bool(options.get("test_upload", False))

        rows_by_idx: Dict[int, Dict[str, Any]] = {}

        try:
            mappings, invalid_items = runner.start(items)
            for inv in invalid_items:
                it = inv["item"]
                idx = it["_idx"]
                row = self._base_row(it, alive=False, note=f"配置校验未通过: {inv['error']}")
                rows_by_idx[idx] = row
                self._upsert_row(row)

            if self._stop_event.is_set():
                return

            total = len(mappings)
            self._set_stage("probe_alive", f"阶段 1/4：存活与出口国家初筛 (0/{total})", 0, total, 5)

            # Stage 0: Alive + CF trace
            alive_mappings = []
            done = 0
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(probe_alive_and_trace, port): (it, port) for it, port in mappings}
                for fut in as_completed(futs):
                    if self._stop_event.is_set():
                        ex.shutdown(wait=False, cancel_futures=True)
                        return
                    it, port = futs[fut]
                    tr = fut.result()
                    row = self._base_row(it, alive=tr["alive"])
                    row.update({
                        "init_rtt_ms": tr["init_rtt_ms"],
                        "cf_ip_masked": tr["cf_ip_masked"],
                        "cf_loc": tr["cf_loc"],
                        "cf_colo": tr["cf_colo"],
                        "note": "" if tr["alive"] else (tr.get("fail_reason") or "连接超时 / 无法访问 204"),
                    })
                    row["score"] = compute_score(row, options)
                    rows_by_idx[it["_idx"]] = row
                    self._upsert_row(row)
                    if tr["alive"]:
                        alive_mappings.append((it, port))
                    done += 1
                    pct = 5 + int((done / max(1, total)) * 20)
                    self._set_stage("probe_alive", f"阶段 1/4：存活与出口国家初筛 ({done}/{total}，存活 {len(alive_mappings)})", done, total, pct)

            if not alive_mappings or self._stop_event.is_set():
                return

            # Stage 1: AI checks
            any_ai = any(checks.get(k, True) for k in ("gemini", "openai", "claude", "ms_copilot", "gh_copilot"))
            if any_ai:
                done = 0
                a_total = len(alive_mappings)
                self._set_stage("probe_ai", f"阶段 2/4：检测 AI 服务可用性 (0/{a_total})", 0, a_total, 25)
                ai_workers = max(2, min(8, workers))
                with ThreadPoolExecutor(max_workers=ai_workers) as ex:
                    futs = {ex.submit(probe_all_ai, port, checks): (it, port) for it, port in alive_mappings}
                    for fut in as_completed(futs):
                        if self._stop_event.is_set():
                            ex.shutdown(wait=False, cancel_futures=True)
                            return
                        it, _ = futs[fut]
                        ai_res = fut.result()
                        row = rows_by_idx[it["_idx"]]
                        row["ai"] = ai_res
                        row["score"] = compute_score(row, options)
                        self._upsert_row(row)
                        done += 1
                        pct = 25 + int((done / max(1, a_total)) * 30)
                        self._set_stage("probe_ai", f"阶段 2/4：检测 AI 服务可用性 ({done}/{a_total})", done, a_total, pct)

            # Stage 2: Stability / P50 / P95 / jitter / loss
            if options.get("do_stability", True) and not self._stop_event.is_set():
                done = 0
                a_total = len(alive_mappings)
                self._set_stage("probe_stability", f"阶段 3/4：稳定性 / P50 / P95 / 丢包率 (0/{a_total})", 0, a_total, 55)
                stab_workers = max(2, min(6, workers))
                with ThreadPoolExecutor(max_workers=stab_workers) as ex:
                    futs = {ex.submit(probe_stability, port, stability_samples): (it, port) for it, port in alive_mappings}
                    for fut in as_completed(futs):
                        if self._stop_event.is_set():
                            ex.shutdown(wait=False, cancel_futures=True)
                            return
                        it, _ = futs[fut]
                        st = fut.result()
                        row = rows_by_idx[it["_idx"]]
                        row.update({
                            "p50_ms": st["p50_ms"],
                            "p95_ms": st["p95_ms"],
                            "jitter_ms": st["jitter_ms"],
                            "loss_pct": st["loss_pct"],
                        })
                        row["score"] = compute_score(row, options)
                        self._upsert_row(row)
                        done += 1
                        pct = 55 + int((done / max(1, a_total)) * 20)
                        self._set_stage("probe_stability", f"阶段 3/4：稳定性 / P50 / P95 / 丢包率 ({done}/{a_total})", done, a_total, pct)

            # Stage 3: Sequential bandwidth test (concurrency=1 for accurate speed)
            if do_speed and not self._stop_event.is_set():
                if speed_scope == "ai_top":
                    ranked = sorted(
                        alive_mappings,
                        key=lambda pair: (
                            -count_ai_ok(rows_by_idx[pair[0]["_idx"]]),
                            rows_by_idx[pair[0]["_idx"]].get("loss_pct") if rows_by_idx[pair[0]["_idx"]].get("loss_pct") is not None else 100,
                            rows_by_idx[pair[0]["_idx"]].get("p50_ms") or rows_by_idx[pair[0]["_idx"]].get("init_rtt_ms") or 99999,
                        ),
                    )
                    candidates = ranked[:speed_top_n]
                elif speed_scope == "latency_top":
                    ranked = sorted(
                        alive_mappings,
                        key=lambda pair: (
                            rows_by_idx[pair[0]["_idx"]].get("loss_pct") if rows_by_idx[pair[0]["_idx"]].get("loss_pct") is not None else 100,
                            rows_by_idx[pair[0]["_idx"]].get("p50_ms") or rows_by_idx[pair[0]["_idx"]].get("init_rtt_ms") or 99999,
                        ),
                    )
                    candidates = ranked[:speed_top_n]
                else:
                    # "all": test every alive node (fastest first for snappy feedback)
                    candidates = sorted(
                        alive_mappings,
                        key=lambda pair: (
                            rows_by_idx[pair[0]["_idx"]].get("loss_pct") if rows_by_idx[pair[0]["_idx"]].get("loss_pct") is not None else 100,
                            rows_by_idx[pair[0]["_idx"]].get("p50_ms") or rows_by_idx[pair[0]["_idx"]].get("init_rtt_ms") or 99999,
                        ),
                    )

                s_total = len(candidates)
                for i, (it, port) in enumerate(candidates, start=1):
                    if self._stop_event.is_set():
                        return
                    row = rows_by_idx[it["_idx"]]
                    # Fast-skip nodes that failed 100% of stability probes to save time
                    if row.get("loss_pct") is not None and row.get("loss_pct") >= 100.0:
                        row.update({
                            "speed_tested": True,
                            "down_bytes": 0,
                            "down_kbs": 0.0,
                            "down_mbs": 0.0,
                            "down_mbps": 0.0,
                            "down_partial": True,
                            "note": "丢包 100%，跳过测速",
                        })
                        row["score"] = compute_score(row, options)
                        self._upsert_row(row)
                        self._set_stage(
                            "probe_speed",
                            f"阶段 4/4：串行带宽测速 ({i}/{s_total}) · 跳过 {it['name']}（丢包100%）",
                            i,
                            s_total,
                            75 + int((i / max(1, s_total)) * 24),
                        )
                        continue

                    self._set_stage(
                        "probe_speed",
                        f"阶段 4/4：串行带宽测速 ({i}/{s_total}) · {it['name']}",
                        i - 1,
                        s_total,
                        75 + int(((i - 1) / max(1, s_total)) * 24),
                    )
                    bw = probe_bandwidth(port, down_bytes=down_bytes, test_upload=test_upload, timeout=10.0)
                    row.update(bw)
                    row["speed_tested"] = True
                    row["score"] = compute_score(row, options)
                    self._upsert_row(row)

            # Save history JSON automatically
            all_rows = list(rows_by_idx.values())
            meta = {
                "mode": mode,
                "airports": sorted(set(r.get("airport", "") for r in all_rows)),
                "checks": checks,
                "do_speed": do_speed,
                "test_upload": test_upload,
                "down_mb": down_mb if do_speed else 0,
            }
            report_path = save_history_json(all_rows, meta)
            with self._lock:
                self.state["last_report_path"] = report_path
                self.state["percent"] = 100
                self.state["stage"] = "done"
                self.state["stage_text"] = f"检测完成！共 {len(all_rows)} 个节点（存活 {len(alive_mappings)} 个），历史报告已保存"

        except Exception as e:
            with self._lock:
                self.state["error"] = str(e)
                self.state["stage"] = "error"
                self.state["stage_text"] = f"检测出错：{e}"
        finally:
            runner.stop()
            self._runner = None
            with self._lock:
                stopped = self._stop_event.is_set()
                self.state["running"] = False
                self.state["stopping"] = False
                self.state["finished_at"] = time.time()
                if self.state["started_at"]:
                    self.state["elapsed_sec"] = round(self.state["finished_at"] - self.state["started_at"], 1)
                if stopped and self.state["stage"] != "error":
                    self.state["stage"] = "stopped"
                    self.state["stage_text"] = "已停止检测并清理临时内核与配置"

    @staticmethod
    def _base_row(it: Dict[str, Any], alive: bool, note: str = "") -> Dict[str, Any]:
        return {
            "_idx": it["_idx"],
            "airport": it["airport"],
            "name": it["name"],
            "type": it["type"],
            "network": it["network"],
            "multiplier": it["multiplier"],
            "alive": alive,
            "cf_ip_masked": "",
            "cf_loc": "",
            "cf_colo": "",
            "init_rtt_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "jitter_ms": None,
            "loss_pct": None,
            "speed_tested": False,
            "down_kbs": None,
            "down_mbs": None,
            "down_mbps": None,
            "down_partial": False,
            "up_mbs": None,
            "up_mbps": None,
            "ai": {},
            "score": 0.0,
            "note": note,
        }
