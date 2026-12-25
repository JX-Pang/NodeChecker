import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

import webview

from core.engine import CheckEngine
from core.exporter import (
    export_csv,
    export_flclash_groups,
    export_html,
    list_history_reports,
    load_history_report,
)
from core.loader import (
    airport_summary,
    discover_flclash_airports,
    load_subscription_url,
    load_yaml_file,
)
from core.mihomo_runner import CREATE_NO_WINDOW, cleanup_stale_temp_dirs
from core.paths import APP_NAME, APP_VERSION, get_mihomo_path, get_reports_dir, get_ui_dir


def _open_dialog_const():
    fd = getattr(webview, "FileDialog", None)
    return fd.OPEN if fd is not None and hasattr(fd, "OPEN") else webview.OPEN_DIALOG


def _save_dialog_const():
    fd = getattr(webview, "FileDialog", None)
    return fd.SAVE if fd is not None and hasattr(fd, "SAVE") else webview.SAVE_DIALOG


def _get_mihomo_version() -> str:
    exe = get_mihomo_path()
    if not os.path.isfile(exe):
        return "缺失"
    try:
        r = subprocess.run(
            [exe, "-v"],
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=5,
            creationflags=CREATE_NO_WINDOW,
        )
        first = (r.stdout or r.stderr).strip().splitlines()
        return first[0] if first else "已内置"
    except Exception:
        return "已内置"


class Bridge:
    def __init__(self):
        self._window: Optional[webview.Window] = None
        self._engine = CheckEngine()
        self._airports: List[Dict[str, Any]] = []
        self._custom_airports: List[Dict[str, Any]] = []
        self._last_note: Optional[str] = None
        self._active_history_results: Optional[List[Dict[str, Any]]] = None
        self._active_history_meta: Optional[Dict[str, Any]] = None

    def set_window(self, window: webview.Window) -> None:
        self._window = window

    def shutdown(self) -> None:
        self._engine.stop()

    def _merged_airports(self) -> List[Dict[str, Any]]:
        return self._airports + self._custom_airports

    def init_app(self) -> Dict[str, Any]:
        cleanup_stale_temp_dirs()
        self._airports, self._last_note = discover_flclash_airports()
        return {
            "app_name": APP_NAME,
            "version": APP_VERSION,
            "mihomo_version": _get_mihomo_version(),
            "mihomo_ok": os.path.isfile(get_mihomo_path()),
            "reports_dir": get_reports_dir(),
            "airports": [airport_summary(a) for a in self._merged_airports()],
            "note": self._last_note,
            "history": list_history_reports(),
            "state": self._engine.snapshot(),
        }

    def refresh_airports(self) -> Dict[str, Any]:
        self._airports, self._last_note = discover_flclash_airports()
        return {
            "ok": True,
            "airports": [airport_summary(a) for a in self._merged_airports()],
            "note": self._last_note,
        }

    def import_yaml_dialog(self) -> Dict[str, Any]:
        if not self._window:
            return {"ok": False, "error": "窗口未就绪"}
        try:
            res = self._window.create_file_dialog(
                _open_dialog_const(),
                allow_multiple=True,
                file_types=("YAML 配置 (*.yaml;*.yml)", "所有文件 (*.*)"),
            )
            if not res:
                return {"ok": False, "cancelled": True}
            added = []
            errs = []
            for p in res:
                try:
                    ap = load_yaml_file(p)
                    self._custom_airports.append(ap)
                    added.append(ap["display_label"])
                except Exception as e:
                    errs.append(f"{os.path.basename(p)}: {e}")
            return {
                "ok": len(added) > 0,
                "added": added,
                "error": "；".join(errs) if errs else None,
                "airports": [airport_summary(a) for a in self._merged_airports()],
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def import_sub_url(self, url: str, label: str = "") -> Dict[str, Any]:
        try:
            ap = load_subscription_url(url, custom_label=label, use_system_proxy=True)
            self._custom_airports.append(ap)
            return {
                "ok": True,
                "added": ap["display_label"],
                "airports": [airport_summary(a) for a in self._merged_airports()],
            }
        except Exception as e:
            return {"ok": False, "error": f"拉取或解析失败：{e}"}

    def remove_airport(self, airport_id: str) -> Dict[str, Any]:
        self._custom_airports = [a for a in self._custom_airports if a["id"] != airport_id]
        return {
            "ok": True,
            "airports": [airport_summary(a) for a in self._merged_airports()],
        }

    def start_check(self, selected_ids: List[str], options: Dict[str, Any]) -> Dict[str, Any]:
        if self._engine.is_running():
            return {"ok": False, "error": "已有检测任务正在运行"}
        id_set = set(selected_ids or [])
        items: List[Dict[str, Any]] = []
        idx = 0
        for ap in self._merged_airports():
            if ap["id"] not in id_set:
                continue
            for n in ap["nodes"]:
                items.append({
                    "_idx": idx,
                    "airport": ap["display_label"],
                    "name": n["name"],
                    "type": n["type"],
                    "network": n["network"],
                    "multiplier": n["multiplier"],
                    "raw": n["raw"],
                })
                idx += 1
        if not items:
            return {"ok": False, "error": "请至少勾选一个机场"}
        try:
            self._active_history_results = None
            self._active_history_meta = None
            self._engine.start(items, options or {})
            return {"ok": True, "total": len(items)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def stop_check(self) -> Dict[str, Any]:
        self._engine.stop()
        return {"ok": True}

    def get_state(self) -> Dict[str, Any]:
        return self._engine.snapshot()

    def list_history(self) -> List[Dict[str, Any]]:
        return list_history_reports()

    def load_history(self, filename: str) -> Dict[str, Any]:
        try:
            data = load_history_report(filename)
            self._active_history_results = data.get("results") or []
            self._active_history_meta = data.get("meta") or {}
            return {"ok": True, "data": data}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def export_file(self, kind: str, use_history: bool = False) -> Dict[str, Any]:
        if not self._window:
            return {"ok": False, "error": "窗口未就绪"}
        if use_history and self._active_history_results is not None:
            rows = self._active_history_results
            meta = self._active_history_meta or {}
        else:
            st = self._engine.snapshot()
            rows = st.get("results") or []
            meta = {"stage": st.get("stage"), "elapsed_sec": st.get("elapsed_sec")}
        if not rows:
            return {"ok": False, "error": "暂无可导出的检测结果"}

        ts = time.strftime("%Y%m%d_%H%M%S")
        if kind == "html":
            default_name = f"NodeChecker_报告_{ts}.html"
            ft = ("HTML 报告 (*.html)",)
        elif kind == "csv":
            default_name = f"NodeChecker_数据_{ts}.csv"
            ft = ("CSV 表格 (*.csv)",)
        elif kind == "flclash_yaml":
            default_name = f"NodeChecker_FlClash优选组_{ts}.yaml"
            ft = ("YAML 策略组 (*.yaml)",)
        else:
            return {"ok": False, "error": "未知导出格式"}

        try:
            target = self._window.create_file_dialog(
                _save_dialog_const(),
                directory=get_reports_dir(),
                save_filename=default_name,
                file_types=ft,
            )
            if not target:
                return {"ok": False, "cancelled": True}
            out_path = target[0] if isinstance(target, (list, tuple)) else str(target)
            if kind == "html":
                export_html(rows, meta, out_path)
            elif kind == "csv":
                export_csv(rows, out_path)
            else:
                export_flclash_groups(rows, out_path)
            return {"ok": True, "path": out_path}
        except Exception as e:
            return {"ok": False, "error": f"导出失败：{e}"}

    def open_reports_folder(self) -> Dict[str, Any]:
        rdir = get_reports_dir()
        try:
            os.startfile(rdir)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def main() -> None:
    ui_index = os.path.join(get_ui_dir(), "index.html")
    bridge = Bridge()
    window = webview.create_window(
        title=f"{APP_NAME} — 节点 AI 可用性与性能检测",
        url=ui_index,
        js_api=bridge,
        width=1320,
        height=860,
        min_size=(1020, 680),
        text_select=True,
    )
    bridge.set_window(window)
    window.events.closing += bridge.shutdown
    try:
        webview.start(gui="edgechromium", debug=False)
    finally:
        bridge.shutdown()


if __name__ == "__main__":
    main()
