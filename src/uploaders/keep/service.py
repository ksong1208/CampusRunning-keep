#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Keep 直传服务层

把「生成好的 FIT/TCX/GPX」直接 POST 到 Keep 的 /pd/v5/sportlog，
让记录显示为 App 自动生成（而不是「运动数据文件导入」）。

链路：
    load_track(文件)  →  build_payload  →  finalize_v5  →  attach_geo  →  POST
                                        ↑                  ↑
                                    补齐 v5 字段        轨迹加密 + WGS84→GCJ02

坐标系说明（踩过的坑）：
    本项目导出的 FIT 里是 WGS-84（CoordinateCorrector 已经把 GCJ-02 转过去了），
    Keep 地图用 GCJ-02，直传接口又不做转换 —— 所以上传前必须再转回 GCJ-02，
    否则整条轨迹会平移 600 米左右。attach_geo(coord="wgs84_to_gcj02") 负责这件事。
"""

from __future__ import annotations

import csv
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Optional

from .client import KeepClient
from .payload import build_payload, finalize_v5
from .track_parser import load_track


class KeepUploadError(RuntimeError):
    """上传/登录相关错误"""


# ---------------------------------------------------------------- 登录态

def headers_path() -> str:
    """登录态请求头的落地路径"""
    from src.paths import get_config_dir
    return os.path.join(get_config_dir(), "keep", "real_headers.json")


def uploaded_path() -> str:
    """去重记录的本地 CSV"""
    from src.paths import get_config_dir
    return os.path.join(get_config_dir(), "keep", "uploaded.csv")


def has_headers() -> bool:
    return os.path.exists(headers_path())


def load_headers() -> Optional[dict]:
    """读已保存的登录态请求头"""
    if not has_headers():
        return None
    try:
        return json.load(open(headers_path(), encoding="utf-8"))
    except Exception:
        return None


def grab_headers(serial: Optional[str] = None, save: bool = True) -> dict:
    """从已 root 的设备直读登录态（adb，不走抓包）"""
    from . import auth
    h = auth.grab(serial, save=False)
    if save:
        KeepClient.save_headers(h)
    return h


def login_password(mobile: str, password: str) -> dict:
    """返回本次操作的已验证请求头，绝不写入 real_headers.json。"""
    if not isinstance(mobile, str) or len(mobile) != 11 or not mobile.isascii() or not mobile.isdigit():
        raise KeepUploadError("请输入 11 位国内手机号。")
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        raise KeepUploadError("请输入有效的 Keep 密码。")
    try:
        result = KeepClient.login_form(mobile, password)
    except Exception:
        # 不回传网络异常、响应正文或请求参数。
        raise KeepUploadError("无法连接 Keep 或响应异常，请稍后重试。") from None
    if (not isinstance(result, dict) or result.get("ok") is not True
            or result.get("errorCode") not in (None, 0, "0")):
        raise KeepUploadError("Keep 登录失败，请检查账号密码。如需验证，请在官方客户端完成。")
    data = result.get("data")
    if not isinstance(data, dict):
        raise KeepUploadError("登录响应缺少账号信息。")
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    uid = data.get("userId") or user.get("id") or user.get("userId") or data.get("id")
    token = data.get("token") or data.get("accessToken")
    if (not isinstance(token, str) or not 1 <= len(token) <= 8192
            or not all("!" <= c <= "~" for c in token)
            or type(uid) not in (str, int) or not 1 <= len(str(uid)) <= 128
            or not all("!" <= c <= "~" for c in str(uid))):
        raise KeepUploadError("Keep 返回的登录信息不完整或无效。")
    headers = {"Authorization": f"Bearer {token}", "x-user-id": str(uid), "x-is-guest": "N"}
    ok, _ = verify(headers)
    if not ok:
        raise KeepUploadError("未能验证新登录的 Keep 账号，请稍后重试。")
    return headers


def verify(headers: Optional[dict] = None) -> tuple[bool, str]:
    """校验登录态是否可用，返回 (ok, 说明)"""
    h = headers or load_headers()
    if not h:
        return False, "还没有登录态，先点「读取登录态」"
    try:
        client = KeepClient(headers=h)
        data = client.request("GET", "/pd/v3/stats/detail?dateUnit=all&type=running&lastDate=0")
    except Exception as e:  # 网络/证书异常
        return False, f"请求失败：{str(e)[:80]}"
    if not isinstance(data, dict):
        return False, "登录态校验响应异常"
    if data.get("ok") is True and data.get("errorCode") in (None, 0, "0"):
        detail = data.get("data")
        records = detail.get("records") if isinstance(detail, dict) else None
        n = len(records) if isinstance(records, list) else 0
        return True, f"登录态有效，能看到 {n} 天记录"
    return False, f"{data.get('errorCode')} {data.get('text')}"


def token_expiry(headers: Optional[dict] = None) -> Optional[datetime]:
    """从 JWT 里解出过期时间"""
    import base64
    h = headers or load_headers() or {}
    auth = h.get("Authorization") or h.get("authorization") or ""
    tok = auth.split()[-1] if auth else ""
    parts = tok.split(".")
    if len(parts) != 3:
        return None
    try:
        p = parts[1] + "=" * (-len(parts[1]) % 4)
        exp = json.loads(base64.urlsafe_b64decode(p)).get("exp")
        return datetime.fromtimestamp(exp) if exp else None
    except Exception:
        return None


# ---------------------------------------------------------------- 去重记录

def load_uploaded() -> set:
    p = uploaded_path()
    if not os.path.exists(p):
        return set()
    out = set()
    try:
        with open(p, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("key"):
                    out.add(row["key"])
    except Exception:
        pass
    return out


def _append_uploaded(key: str, filename: str, ok: bool, code: Any, text: str) -> None:
    p = uploaded_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    new = not os.path.exists(p)
    with open(p, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "key", "file", "ok", "code", "text"])
        w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), key, filename,
                    ok, code, text])


def dedupe_key(track, filename: str) -> str:
    return (f"{datetime.fromtimestamp(track.start_ts).strftime('%Y-%m-%d')}"
            f"|{filename}|{int(track.distance)}")


# ---------------------------------------------------------------- 上传

@dataclass
class UploadResult:
    file: str
    date: str
    distance_km: float
    ok: bool
    code: Any = 0
    text: str = ""
    skipped: bool = False
    log_id: str = ""


@dataclass
class UploadBatch:
    results: list[UploadResult] = field(default_factory=list)

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.ok)

    @property
    def fail_count(self) -> int:
        return sum(1 for r in self.results if not r.ok and not r.skipped)

    def to_dict(self) -> dict:
        return {
            "ok": self.fail_count == 0 and self.ok_count > 0,
            "okCount": self.ok_count,
            "failCount": self.fail_count,
            "items": [
                {"file": r.file, "date": r.date, "distanceKm": r.distance_km,
                 "ok": r.ok, "code": r.code, "text": r.text,
                 "skipped": r.skipped, "logId": r.log_id}
                for r in self.results
            ],
        }


def build_body(path: str, headers: Optional[dict] = None,
               weight_kg: float = 65.0, with_map: bool = True) -> dict:
    """把轨迹文件构造成 /pd/v5/sportlog 的请求体（不联网，供预览/自检）"""
    h = headers or load_headers() or {}
    track = load_track(path)
    body = build_payload(
        track,
        user_weight=weight_kg,
        device_model=h.get("x-model") or "23117RK66C",
        manufacturer=h.get("x-manufacturer") or "Redmi",
    )
    body = finalize_v5(body, track, h.get("x-user-id") or "")
    if with_map:
        from .geo_encrypt import attach_geo
        body = attach_geo(body, track, weight_kg=weight_kg,
                          coord="wgs84_to_gcj02")
    return body


def upload_files(paths: list[str], headers: Optional[dict] = None, *,
                 weight_kg: float = 65.0, with_map: bool = True,
                 dedupe: bool = True, delay: float = 0.0,
                 on_log: Optional[Callable[[str, str], None]] = None) -> UploadBatch:
    """逐个上传轨迹文件

    Args:
        paths: 轨迹文件路径（.fit/.tcx/.gpx，或 .zip 由调用方先解包）
        headers: 登录态请求头，缺省读 config/keep/real_headers.json
        weight_kg: 体重，用于卡路里
        with_map: 是否带地图轨迹（关掉就没地图，也没爬升以外的位置信息）
        dedupe: 同一 日期+文件名+距离 是否跳过
        delay: 每条之间的间隔秒数
        on_log: 日志回调 (消息, 级别)
    """
    def log(msg: str, level: str = "info") -> None:
        if on_log:
            on_log(msg, level)

    h = headers or load_headers()
    if not h:
        raise KeepUploadError("请先登录 Keep 或读取已有登录态")

    client = KeepClient(headers=h)
    batch = UploadBatch()
    done = load_uploaded() if dedupe else set()

    for i, path in enumerate(paths):
        name = os.path.basename(path)
        if not os.path.exists(path):
            batch.results.append(UploadResult(name, "", 0.0, False, -1, "文件不存在"))
            log(f"[×] {name}：文件不存在", "error")
            continue

        try:
            track = load_track(path)
        except Exception as e:
            batch.results.append(UploadResult(name, "", 0.0, False, -1, f"解析失败：{e}"))
            log(f"[×] {name}：解析失败 {str(e)[:60]}", "error")
            continue

        day = datetime.fromtimestamp(track.start_ts).strftime("%Y-%m-%d")
        km = round(track.distance / 1000.0, 2)
        key = dedupe_key(track, name)

        if dedupe and key in done:
            batch.results.append(UploadResult(name, day, km, True, 0, "已上传，跳过",
                                              skipped=True))
            log(f"[–] {name}：已上传过，跳过", "muted")
            continue

        try:
            body = build_body(path, headers=h, weight_kg=weight_kg, with_map=with_map)
            resp = client.upload_sportlog(body)
        except Exception as e:
            batch.results.append(UploadResult(name, day, km, False, -1, str(e)[:120]))
            log(f"[×] {name}：上传异常 {str(e)[:80]}", "error")
            continue

        ok = bool(resp.get("ok"))
        code = resp.get("errorCode") or resp.get("code") or 0
        text = resp.get("text") or resp.get("message") or ""
        log_id = str(((resp.get("data") or {}) if isinstance(resp.get("data"), dict)
                      else {}).get("id") or "")

        batch.results.append(UploadResult(name, day, km, ok, code, text, False, log_id))
        _append_uploaded(key, name, ok, code, text)
        if ok:
            done.add(key)
            log(f"[√] {name}  {day}  {km} km  → 已写入 Keep", "success")
        else:
            log(f"[×] {name}  {day}  {km} km  → {code} {text}", "error")

        if delay and i < len(paths) - 1:
            time.sleep(delay)

    return batch


def status() -> dict:
    """给前端的登录态概览"""
    h = load_headers()
    if not h:
        return {"authed": False, "message": "未配置登录态",
                "user": "", "expires": ""}
    try:
        p = h.get("Authorization", "").split()[-1].split(".")
        import base64
        payload = json.loads(base64.urlsafe_b64decode(p[1] + "=" * (-len(p[1]) % 4)))
        user = payload.get("username") or payload.get("_id") or ""
        exp = datetime.fromtimestamp(payload.get("exp", 0)).strftime("%Y-%m-%d")
        return {"authed": True, "message": "已配置登录态", "user": user,
                "expires": exp, "device": h.get("x-model", "")}
    except Exception:
        return {"authed": True, "message": "已配置登录态", "user": "", "expires": ""}
