import re
import urllib.request
from typing import Any, Dict

from core.probes_net import UA, make_session, parse_cf_trace

GEMINI_UNSUPPORTED = {"CN", "HK", "MO", "RU", "BY", "IR", "KP", "SY", "CU"}
OPENAI_UNSUPPORTED = {"CN", "HK", "MO", "RU", "BY", "IR", "KP", "SY", "CU", "VE"}
CLAUDE_UNSUPPORTED = {"CN", "HK", "MO", "RU", "BY", "IR", "KP", "SY", "CU", "VE"}

GEMINI_BLOCK_KW = (
    "isn't currently supported",
    "is not available in your country",
    "not available in your country",
    "gemini isn't available",
    "available_regions",
    "13575153",
    "目前尚不支持你所在的国家",
    "不支持您所在的国家",
    "无法在你所在的国家",
)

OPENAI_BLOCK_KW = (
    "unsupported_country_region_territory",
    "unable to load site",
    "not available in your country",
    "openai's services are not available",
    "sorry, you have been blocked",
)

CLAUDE_BLOCK_KW = (
    "app unavailable",
    "not available in your region",
    "not available in your country",
    "request not allowed",
    "claude isn't available",
    "currently unavailable in your",
)

MS_BLOCK_KW = (
    "copilot is not available in your region",
    "not available in your country",
    "unavailable in your region",
    "cn.bing.com",
)


def _res(status: str, label: str, region: str = "", detail: str = "") -> Dict[str, str]:
    return {"status": status, "label": label, "region": region, "detail": detail}


def _is_cf_challenge(status_code: int, headers: Any, body_low: str) -> bool:
    mitigated = str(headers.get("cf-mitigated", "")).lower()
    if mitigated == "challenge":
        return True
    if status_code in (403, 503) and (
        "just a moment" in body_low
        or "cf-browser-verification" in body_low
        or "challenge-platform" in body_low
        or "enable javascript and cookies" in body_low
    ):
        return True
    return False


def _friendly_err(e: Exception) -> str:
    s = str(e).lower()
    if "unexpected_eof" in s or "eof occurred" in s or "ssl" in s:
        return "TLS 握手失败/连接断开"
    if "timed out" in s or "timeout" in s:
        return "请求超时"
    if "connection reset" in s or "remote end closed" in s or "proxy" in s:
        return "代理连接中断"
    return str(e)[:50]


def _extract_yt_gl(port: int) -> str:
    """Use stdlib urllib (avoids urllib3 TLS EOF quirk seen on youtube.com via some proxies)."""
    px = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
    opener.addheaders = [
        ("User-Agent", UA),
        ("Accept-Language", "en-US,en;q=0.9"),
    ]
    for url in ("https://www.youtube.com/premium", "https://www.youtube.com/"):
        try:
            with opener.open(url, timeout=10) as r:
                if r.status != 200:
                    continue
                body = r.read().decode("utf-8", "ignore")
                m = re.findall(r'"GL":"([A-Z]{2})"', body)
                if m:
                    return m[0]
                m2 = re.findall(r'"countryCode":"([A-Z]{2})"', body)
                if m2:
                    return m2[0]
        except Exception:
            continue
    return "?"


def probe_gemini(session, port: int = 0) -> Dict[str, str]:
    gl = _extract_yt_gl(port) if port else "?"

    try:
        with session.get("https://gemini.google.com/app", timeout=12, allow_redirects=True) as r:
            final_url = r.url
            low_url = final_url.lower()
            body = r.text
            low_body = body.lower()
            title_m = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
            title = title_m.group(1).strip() if title_m else ""

            if "google.com/sorry" in low_url:
                return _res("challenge", "风控", gl, "触发 Google /sorry 验证")
            if "support.google.com/gemini" in low_url or "not-supported" in low_url or "13575153" in low_url:
                return _res("blocked", "不支持", gl, f"跳转限制页: {final_url[:60]}")
            if any(kw in low_body for kw in GEMINI_BLOCK_KW):
                return _res("blocked", "不支持", gl, "页面返回地区不支持提示")
            if r.status_code == 200 and "gemini.google.com" in low_url and ("google gemini" in title.lower() or len(body) > 180000):
                if gl in GEMINI_UNSUPPORTED:
                    return _res("risk", "送中/风险", gl, f"页面 200 但 Google GL={gl}")
                return _res("ok", "可用", gl, f"200 / GL={gl or '?'}")
            if r.status_code in (403, 451):
                return _res("blocked", "不支持", gl, f"HTTP {r.status_code}")
            return _res("risk", "异常", gl, f"HTTP {r.status_code} {title[:30]}")
    except Exception as e:
        return _res("error", "超时", gl, _friendly_err(e))


def probe_openai(session) -> Dict[str, str]:
    loc = ""
    try:
        with session.get("https://chatgpt.com/cdn-cgi/trace", timeout=8) as r:
            if r.status_code == 200:
                loc = parse_cf_trace(r.text).get("loc", "")
    except Exception:
        loc = "?"

    api_state = "unknown"
    api_detail = ""
    try:
        with session.get("https://api.openai.com/v1/models", timeout=10) as r:
            low = r.text.lower()
            if r.status_code == 401:
                api_state = "ok"
                api_detail = "API=401(正常)"
            elif r.status_code == 403 and any(kw in low for kw in OPENAI_BLOCK_KW):
                api_state = "blocked"
                api_detail = "API 地区封锁(403)"
            elif _is_cf_challenge(r.status_code, r.headers, low):
                api_state = "challenge"
                api_detail = "API CF盾"
            elif r.status_code == 403:
                api_state = "blocked"
                api_detail = "API 403"
            else:
                api_state = "ok" if r.status_code < 400 else "risk"
                api_detail = f"API={r.status_code}"
    except Exception as e:
        api_state = "error"
        api_detail = f"API超时"

    web_state = "unknown"
    web_detail = ""
    try:
        with session.get("https://chatgpt.com/", timeout=10, allow_redirects=True) as r:
            low = r.text.lower()
            low_url = r.url.lower()
            if "unsupported" in low_url or ("unsupported_country" in low) or ("not available in your country" in low):
                web_state = "blocked"
                web_detail = "Web 地区不支持"
            elif _is_cf_challenge(r.status_code, r.headers, low):
                web_state = "challenge"
                web_detail = "Web CF盾"
            elif r.status_code == 403:
                if "blocked" in low:
                    web_state = "blocked"
                    web_detail = "Web 403封禁"
                else:
                    web_state = "challenge"
                    web_detail = "Web 403风控"
            elif r.status_code == 200:
                web_state = "ok"
                web_detail = "Web=200"
            else:
                web_state = "risk"
                web_detail = f"Web={r.status_code}"
    except Exception:
        web_state = "error"
        web_detail = "Web超时"

    detail = f"{api_detail} · {web_detail}"
    if api_state == "blocked" or web_state == "blocked":
        return _res("blocked", "不支持", loc, detail)
    if api_state == "ok" and web_state == "ok":
        if loc in OPENAI_UNSUPPORTED:
            return _res("risk", "地区风险", loc, f"出口={loc} · {detail}")
        return _res("ok", "可用", loc, detail)
    if api_state == "ok" and web_state == "challenge":
        if loc in OPENAI_UNSUPPORTED:
            return _res("blocked", "不支持", loc, f"出口={loc} · {detail}")
        return _res("risk", "仅API", loc, detail)
    if api_state == "challenge" or web_state == "challenge":
        return _res("challenge", "CF验证", loc, detail)
    if api_state == "error" and web_state == "error":
        return _res("error", "超时", loc, detail)
    return _res("risk", "异常", loc, detail)


def probe_claude(session) -> Dict[str, str]:
    loc = ""
    try:
        with session.get("https://claude.ai/cdn-cgi/trace", timeout=8) as r:
            if r.status_code == 200:
                loc = parse_cf_trace(r.text).get("loc", "")
    except Exception:
        loc = "?"

    api_state = "unknown"
    api_detail = ""
    try:
        with session.post(
            "https://api.anthropic.com/v1/messages",
            json={},
            headers={"Content-Type": "application/json", "anthropic-version": "2023-06-01"},
            timeout=10,
        ) as r:
            low = r.text.lower()
            if r.status_code in (400, 401, 405):
                api_state = "ok"
                api_detail = f"API={r.status_code}(正常)"
            elif r.status_code == 403 and any(kw in low for kw in CLAUDE_BLOCK_KW):
                api_state = "blocked"
                api_detail = "API 地区封锁(403)"
            elif r.status_code == 403:
                api_state = "blocked"
                api_detail = "API 403拒绝"
            elif _is_cf_challenge(r.status_code, r.headers, low):
                api_state = "challenge"
                api_detail = "API CF盾"
            else:
                api_state = "risk"
                api_detail = f"API={r.status_code}"
    except Exception:
        api_state = "error"
        api_detail = "API超时"

    web_state = "unknown"
    web_detail = ""
    try:
        with session.get("https://claude.ai/login", timeout=10, allow_redirects=True) as r:
            low = r.text.lower()
            low_url = r.url.lower()
            if "app-unavailable" in low_url or any(kw in low for kw in CLAUDE_BLOCK_KW):
                web_state = "blocked"
                web_detail = "Web 地区不支持"
            elif _is_cf_challenge(r.status_code, r.headers, low):
                web_state = "challenge"
                web_detail = "Web CF盾"
            elif r.status_code == 403:
                web_state = "challenge"
                web_detail = "Web 403风控"
            elif r.status_code == 200:
                web_state = "ok"
                web_detail = "Web=200"
            else:
                web_state = "risk"
                web_detail = f"Web={r.status_code}"
    except Exception:
        web_state = "error"
        web_detail = "Web超时"

    detail = f"{api_detail} · {web_detail}"
    if api_state == "blocked" or web_state == "blocked":
        return _res("blocked", "不支持", loc, detail)
    if api_state == "ok" and web_state == "ok":
        if loc in CLAUDE_UNSUPPORTED:
            return _res("risk", "地区风险", loc, f"出口={loc} · {detail}")
        return _res("ok", "可用", loc, detail)
    if api_state == "ok" and web_state == "challenge":
        if loc in CLAUDE_UNSUPPORTED:
            return _res("blocked", "不支持", loc, f"出口={loc} · {detail}")
        return _res("risk", "仅API", loc, detail)
    if api_state == "challenge" or web_state == "challenge":
        return _res("challenge", "CF验证", loc, detail)
    if api_state == "error" and web_state == "error":
        return _res("error", "超时", loc, detail)
    return _res("risk", "异常", loc, detail)


def probe_ms_copilot(session) -> Dict[str, str]:
    bing_cn = False
    bing_detail = ""
    try:
        with session.get("https://www.bing.com/", timeout=10, allow_redirects=True) as r:
            if "cn.bing.com" in r.url.lower():
                bing_cn = True
                bing_detail = "Bing跳国区"
            elif r.status_code == 200:
                bing_detail = "Bing国际"
            else:
                bing_detail = f"Bing={r.status_code}"
    except Exception:
        bing_detail = "Bing超时"

    try:
        with session.get("https://copilot.microsoft.com/", timeout=12, allow_redirects=True) as r:
            low_url = r.url.lower()
            low_body = r.text.lower()
            if "cn.bing.com" in low_url:
                return _res("blocked", "跳国区", "CN", f"跳至 cn.bing.com · {bing_detail}")
            if "copilot is not available in your region" in low_body or "unavailable in your region" in low_body:
                return _res("blocked", "不支持", "", f"提示地区不可用 · {bing_detail}")
            if _is_cf_challenge(r.status_code, r.headers, low_body):
                return _res("challenge", "验证", "", f"触发人机验证 · {bing_detail}")
            if r.status_code == 200 and any(h in low_url for h in ("copilot.com", "copilot.microsoft.com", "copilot.cloud.microsoft")):
                if bing_cn:
                    return _res("risk", "送中风险", "CN", f"Copilot 200 但 {bing_detail}")
                return _res("ok", "可用", "", f"200 · {bing_detail}")
            if r.status_code in (403, 451):
                return _res("blocked", "不支持", "", f"HTTP {r.status_code} · {bing_detail}")
            return _res("risk", "异常", "", f"HTTP {r.status_code} · {bing_detail}")
    except Exception as e:
        return _res("error", "超时", "", f"{bing_detail} · {_friendly_err(e)}")


def probe_gh_copilot(session) -> Dict[str, str]:
    api_ok = False
    api_detail = ""
    try:
        with session.get("https://github.com/robots.txt", timeout=10) as r:
            if r.status_code == 200:
                api_ok = True
                api_detail = "GitHub=200"
            elif r.status_code == 451:
                return _res("blocked", "不支持", "", "GitHub HTTP 451")
            elif r.status_code == 403:
                return _res("blocked", "受限", "", "GitHub HTTP 403")
            else:
                api_detail = f"GitHub={r.status_code}"
    except Exception:
        api_detail = "GitHub超时"

    proxy_ok = False
    proxy_detail = ""
    try:
        with session.get("https://copilot-proxy.githubusercontent.com/_ping", timeout=10) as r:
            if r.status_code in (200, 204, 401, 404):
                proxy_ok = True
                proxy_detail = f"Copilot={r.status_code}"
            elif r.status_code == 451:
                return _res("blocked", "不支持", "", "Copilot HTTP 451")
            elif r.status_code == 403:
                return _res("blocked", "受限", "", "Copilot HTTP 403")
            else:
                proxy_detail = f"Copilot={r.status_code}"
    except Exception:
        proxy_detail = "Copilot超时"

    detail = f"{api_detail} · {proxy_detail}"
    if api_ok and proxy_ok:
        return _res("ok", "可用", "", detail)
    if api_ok or proxy_ok:
        return _res("risk", "部分可达", "", detail)
    return _res("error", "超时", "", detail)


def probe_all_ai(port: int, checks: Dict[str, bool]) -> Dict[str, Dict[str, str]]:
    s = make_session(port)
    out: Dict[str, Dict[str, str]] = {}
    try:
        if checks.get("gemini", True):
            out["gemini"] = probe_gemini(s, port=port)
        if checks.get("openai", True):
            out["openai"] = probe_openai(s)
        if checks.get("claude", True):
            out["claude"] = probe_claude(s)
        if checks.get("ms_copilot", True):
            out["ms_copilot"] = probe_ms_copilot(s)
        if checks.get("gh_copilot", True):
            out["gh_copilot"] = probe_gh_copilot(s)
    finally:
        s.close()
    return out
