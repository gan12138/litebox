"""Stage 68 認證層 X-Forwarded-For 右向防偽、限流表抗洪水淘汰與超大 Cookie 前置防護測試。"""
from __future__ import annotations

import time
from types import SimpleNamespace

from app.auth import AuthManager, _MAX_RATE_BUCKETS


def _fake_request(peer: str, headers: dict[str, str] | None = None, scheme: str = "http"):
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    return SimpleNamespace(
        client=SimpleNamespace(host=peer),
        headers=hdrs,
        url=SimpleNamespace(scheme=scheme),
    )


def test_xff_right_to_left_stops_spoofed_leftmost_ip_and_garbage():
    am = AuthManager()

    # 1. 攻擊者自行夾帶偽造最左端 8.8.8.8，Nginx 附加真實客戶端 203.0.113.55 -> 必須取 203.0.113.55
    req_spoof = _fake_request("127.0.0.1", {"x-forwarded-for": "8.8.8.8, 203.0.113.55"})
    assert am.client_ip(req_spoof) == "203.0.113.55"

    # 2. 多層受信任私網代理（Client -> Traefik 10.0.0.2 -> Nginx 172.18.0.5）-> 略過私網代理精準還原 203.0.113.99
    req_multi = _fake_request("172.18.0.5", {"x-forwarded-for": "203.0.113.99, 10.0.0.2, 127.0.0.1"})
    assert am.client_ip(req_multi) == "203.0.113.99"

    # 3. 夾帶 XSS / 非法字串的 X-Forwarded-For 必須被過濾忽略
    req_garbage = _fake_request("127.0.0.1", {"x-forwarded-for": "<script>alert(1)</script>, not-an-ip"})
    assert am.client_ip(req_garbage) == "127.0.0.1"

    # 4. 純內網 LAN 環境（全為私網位址）應安全取最左端合法內網 IP
    req_lan = _fake_request("127.0.0.1", {"x-forwarded-for": "192.168.1.42, 10.0.0.1"})
    assert am.client_ip(req_lan) == "192.168.1.42"

    # 5. 非信任公網直連夾帶 XFF 一律忽略
    req_direct = _fake_request("198.51.100.7", {"x-forwarded-for": "1.2.3.4"})
    assert am.client_ip(req_direct) == "198.51.100.7"


def test_rate_limit_eviction_preserves_active_brute_force_lockout():
    am = AuthManager()
    now = time.time()
    # 先記錄一個真正的暴力破解來源（失敗 9 次，已達鎖定門檻）
    am._failures["203.0.113.200"] = [now - 10] * 9
    # 模擬攻擊者用 600 個單次假 IP 灌爆 _failures 試圖觸發淘汰清掉自己的鎖定紀錄
    for i in range(_MAX_RATE_BUCKETS + 90):
        am._failures[f"198.51.{i // 256}.{i % 256}"] = [now]

    am._prune_window(am._failures, "198.51.9.9", now, 300)
    assert len(am._failures) <= _MAX_RATE_BUCKETS
    # 真正的高頻暴力破解 IP 必須仍被保留，不可被單次洪水擠出！
    assert "203.0.113.200" in am._failures
    assert len(am._failures["203.0.113.200"]) == 9


def test_oversized_cookie_tokens_rejected_before_hmac():
    am = AuthManager()
    huge = "u.1.1.9999999999." + ("a" * 5000) + ".sig"
    assert am.verify_user_token(huge) is None
    assert am.verify_guest_token("g." + ("b" * 1000) + ".sig") is None
