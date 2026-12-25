#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Keep 9.1.140 (com.gotokeep.keep, versionCode 50296) 客户端骨架
=============================================================
覆盖：
  1) 请求签名 sign  = MD5(body + url + SECRET) + native_tail(8)
  2) 请求体 AES-128-CBC / Base64 加密（登录类接口）
  3) 短信登录 / 密码登录
  4) 运动日志上传 /pd/v5/sportlog（"Keep App 自动生成" 的入口）
  5) 运动数据列表 /pd/v3/stats/detail

依赖: pip install requests pycryptodome

⚠ 关键说明
  - SECRET / x-encrypt-code / 头全集 与 App 版本强绑定。9.1.140 的 SECRET 已不是
    2023 年公开分析中的 vQiLcJhbGcioijIUzI1NiJ9，服务端会直接返回
    errorCode=100059「非法的请求」。首次使用请先用 hook_keep.js 抓一条真实请求，
    把 HEADERS_TEMPLATE / SIGN_SECRET 填成实测值（见 ANALYSIS.md 第 5 节）。
  - 数据类接口（/pd/**）只校验 Authorization: Bearer <token>，不需要 sign。
    因此最省事的落地方式是：抓一次 token/refreshToken，之后长期复用。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import string
import time
import uuid
from typing import Any, Dict, Optional

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

# ----------------------------------------------------------------------------
# 1. 常量区（版本相关，抓包后按实测值覆盖）
# ----------------------------------------------------------------------------
BASE_URL = "https://api.gotokeep.com"

# 2023 版签名盐（v7.x 有效；9.1.140 实测失效，保留作为算法参照）
SIGN_SECRET = os.environ.get("KEEP_SIGN_SECRET", "vQiLcJhbGcioijIUzI1NiJ9")

# 请求体 AES 参数：CrypLib.getCrypKey("Pl*Rxe76fx'fWWqR") -> 34dc37960e8b651a -> 每字符 +2
AES_KEY_HASH = os.environ.get("KEEP_AES_HASH", "34dc37960e8b651a")
AES_KEY = "".join(chr(ord(c) + 2) for c in AES_KEY_HASH)   # 56fe59;82g:d873c
AES_IV = os.environ.get("KEEP_AES_IV", "2346892432920300")

APP_VERSION = "9.1.140"
APP_BUILD = "50296"
ENCRYPT_CODE = os.environ.get("KEEP_ENCRYPT_CODE", "20240725.2")  # 版本相关

# 设备指纹：32 位十六进制，App 用 MD5(若干设备字段) 生成；可自定义但需前后一致
DEVICE_ID = os.environ.get(
    "KEEP_DEVICE_ID", hashlib.md5(b"workbuddy-keep-fixture").hexdigest()
)

UA = (
    "Mozilla/5.0 (Linux; Android 13; SM-PIXEL Build/TQ3A.230901) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/119.0 Mobile Safari/537.36;"
    f"Keep/{APP_VERSION} (Android 13; Scale/2.75)"
)

HEADERS_TEMPLATE = {
    "Content-Type": "application/json; charset=UTF-8",
    "User-Agent": UA,
    "x-encrypt-code": ENCRYPT_CODE,
    "x-app-platform": "keepapp",
    "x-locale": "zh-Hans-CN",
    "x-screen-width": "411",
    "x-carrier": "0",
    "x-is-support-64-bit": "true",
    "x-is-new-device": "true",
    "x-mock": "false",
}


# ----------------------------------------------------------------------------
# 2. 签名：MD5(body + url + secret) + 8 位原生尾巴
# ----------------------------------------------------------------------------
def native_tail(buf: bytearray) -> str:
    """
    libcryp.so Java_com_gotokeep_keep_common_utils_CrypLib_getEncryptDeviceId 中的
    getTail 逻辑复刻：输入 40 字节缓冲（前 32 字节为 md5 十六进制），
    在第 32..39 字节写入 8 位校验尾巴。

    已用公开样本验证：
        "3bb776e25f1f4f7334f706d723adae79" -> "e26a6a56"
    """
    v2 = 0
    for index in range(0, -8, -1):
        s = 0
        for i in range(4):
            value = buf[index + 7 + i * 8]
            v1 = value - 0x30                      # '0'
            if v1 > 9:                             # 不是数字
                if value - 0x61 > 5:               # 不是 a-f
                    if value - 0x41 >= 6:          # 不是 A-F
                        v1 = 0
                    else:
                        v1 = value - 0x37          # 'A' -> 10
                else:
                    v1 = value - 0x57              # 'a' -> 10
            s += v1
        s += v2
        a = s + 0x3A1
        q = a if a >= 0 else (s + 0x3B0)
        v2 = q >> 4
        r = a - (q & 0xFFFFFFF0)
        buf[32 + index + 7] = (0x57 + r) if r >= 10 else (0x30 + r)
    return buf[32:40].decode()


def make_sign(body: str, url: str, secret: str = SIGN_SECRET) -> str:
    msg = (body or "") + "" + (url or "") + secret
    h = hashlib.md5(msg.encode("utf-8")).hexdigest()
    buf = bytearray(40)
    buf[:32] = h.encode("ascii")
    return h + native_tail(buf)


# ----------------------------------------------------------------------------
# 3. 请求体加解密
# ----------------------------------------------------------------------------
def aes_encrypt(plain: str, key: str = AES_KEY, iv: str = AES_IV) -> str:
    cipher = AES.new(key.encode(), AES.MODE_CBC, iv.encode())
    return base64.b64encode(cipher.encrypt(pad(plain.encode("utf-8"), 16))).decode()


def aes_decrypt(b64: str, key: str = AES_KEY, iv: str = AES_IV) -> str:
    cipher = AES.new(key.encode(), AES.MODE_CBC, iv.encode())
    return unpad(cipher.decrypt(base64.b64decode(b64)), 16).decode("utf-8")


# ----------------------------------------------------------------------------
# 4. 客户端
# ----------------------------------------------------------------------------
class KeepClient:
    """Keep 客户端。

    两种工作模式：
      A. 真实头模式（推荐）：目录下存在 real_headers.json（mitmproxy 抓到的原始请求头），
         请求时整份照搬，只刷新 x-timestamp / x-session-id。实测 /pd/** 全部 200。
      B. 复刻头模式：自己拼 HEADERS_TEMPLATE + sign。9.1.140 上会被服务端拒（100059/100010），
         保留仅作算法参考。
    """

    @staticmethod
    def _data_dir() -> str:
        """可写配置目录（源码=仓库 config，frozen=exe 旁 config）"""
        from src.paths import get_config_dir
        return os.path.join(get_config_dir(), "keep")

    def __init__(self, token: Optional[str] = None, device_id: str = DEVICE_ID,
                 headers: Optional[Dict[str, str]] = None):
        os.makedirs(self._data_dir(), exist_ok=True)
        self.s = requests.Session()
        self.device_id = device_id
        self.token = token or os.environ.get("KEEP_TOKEN")
        self.user_id: Optional[str] = None
        self.real = self._normalize(headers) if headers else self._load_real_headers()
        if self.real:
            actor = self.real.get("Authorization") or self.real.get("authorization", "")
            # Explicit account headers take precedence over an ambient KEEP_TOKEN.
            if actor.lower().startswith("bearer ") and not token and (headers is not None or not self.token):
                self.token = actor.split(" ", 1)[1].strip()
            self.user_id = self.real.get("x-user-id")
            self.device_id = self.real.get("x-device-id", device_id)

    @classmethod
    def _headers_file(cls) -> str:
        return os.path.join(cls._data_dir(), "real_headers.json")

    @staticmethod
    def _normalize(raw: Dict[str, str]) -> Dict[str, str]:
        """把一份请求头归一：去掉逐跳头、键名统一小写（Authorization 保留原样）"""
        raw = dict(raw)
        for k in ("Host", "Connection", "Accept-Encoding", "Content-Length",
                  "content-length", "Transfer-Encoding"):
            raw.pop(k, None)
        low: Dict[str, str] = {}
        for k, v in raw.items():
            kl = k.lower()
            if kl == "authorization":
                low["Authorization"] = v
            else:
                low[kl] = v
        return low

    @classmethod
    def _load_real_headers(cls) -> Optional[Dict[str, str]]:
        path = cls._headers_file()
        if not os.path.exists(path):
            return None
        try:
            raw = json.load(open(path, encoding="utf-8"))
        except Exception:
            return None
        return cls._normalize(raw)

    @classmethod
    def save_headers(cls, headers: Dict[str, str]) -> str:
        """把登录态请求头写进 config/keep/real_headers.json"""
        path = cls._headers_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(headers, open(path, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        return path

    # ---- 基础请求 --------------------------------------------------------
    def _headers(self, body: str, url: str, auth: bool = True) -> Dict[str, str]:
        if self.real:
            h = dict(self.real)
            h["x-timestamp"] = str(int(time.time() * 1000))
            uid = self.user_id or ""
            h["x-session-id"] = f"{uid}_{int(time.time() * 1000)}"
            if auth and self.token:
                h["Authorization"] = f"Bearer {self.token}"
            return h
        h = dict(HEADERS_TEMPLATE)
        h["x-timestamp"] = str(int(time.time() * 1000))
        h["sign"] = make_sign(body, url)
        if auth and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def request(self, method: str, path: str, payload: Any = None,
                auth: bool = True, encrypt_body: bool = False,
                timeout: int = 20) -> Dict[str, Any]:
        url = BASE_URL + path
        if payload is None:
            body = ""
        elif isinstance(payload, str):
            body = payload
        else:
            body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        if encrypt_body and body:
            body = aes_encrypt(body)

        headers = self._headers(body, url, auth=auth)
        # 真实头是从 GET 请求抓的，没有 Content-Type；POST 必须显式补上，
        # 否则 requests 会发 application/octet-stream，服务端 100100 拒收
        if body:
            if not any(k.lower() == "content-type" for k in headers):
                headers["Content-Type"] = "application/json; charset=utf-8"
        resp = self.s.request(method, url, data=body.encode() if body else None,
                              headers=headers, timeout=timeout)
        try:
            return resp.json()
        except Exception:
            return {"ok": False, "errorCode": resp.status_code, "text": resp.text[:300]}

    # ---- 登录通道 --------------------------------------------------------
    def login_sms(self, mobile: str, sms_code: str, country_code: str = "86") -> Dict[str, Any]:
        """POST /account/v3/login/sms —— 短信验证码登录（body 需 AES 加密）"""
        payload = {
            "mobile": mobile,
            "smsCode": sms_code,
            "countrycode": country_code,
            "androidId": self.device_id,
        }
        return self._after_login(self.request("POST", "/account/v3/login/sms",
                                              payload, auth=False, encrypt_body=True))

    @staticmethod
    def login_form(mobile: str, password: str) -> dict:
        """独立的手机号表单登录，不加载已有账号、设备配置或代理凭据。"""
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(
                BASE_URL + "/v1.1/users/login",
                data={"mobile": mobile, "password": password},
                timeout=(5, 20), allow_redirects=False,
            )
            if response.status_code != 200:
                return {}
            return response.json()

    def login_password(self, mobile: str, password: str, country_code: str = "86") -> Dict[str, Any]:
        """POST /account/v4/login/password —— 账号密码登录"""
        payload = {
            "androidId": self.device_id,
            "countrycode": country_code,
            "countrywame": "CHN",     # App 里确实是这个拼写
            "mobile": mobile,
            "password": password,
        }
        return self._after_login(self.request("POST", "/account/v4/login/password",
                                              payload, auth=False, encrypt_body=True))

    def send_sms(self, mobile: str, country_code: str = "86") -> Dict[str, Any]:
        """POST /account/v2/sms —— 下发验证码（会真实发送短信）"""
        payload = {"mobile": mobile, "countrycode": country_code,
                   "androidId": self.device_id}
        return self.request("POST", "/account/v2/sms", payload, auth=False, encrypt_body=True)

    def _after_login(self, r: Dict[str, Any]) -> Dict[str, Any]:
        data = r.get("data") or {}
        if isinstance(data, dict):
            self.token = data.get("token") or data.get("accessToken") or self.token
            self.user_id = data.get("userId") or data.get("id")
            if isinstance(data.get("user"), dict):
                self.user_id = data["user"].get("id", self.user_id)
        return r

    def refresh(self) -> Dict[str, Any]:
        """POST /account/v2/token/refresh 之类的续期入口按抓包结果填 path"""
        return self.request("POST", "/account/v5/carry/info", {"refreshToken": self.token})

    # ---- 运动数据通道 ----------------------------------------------------
    def list_stats(self, sport_type: str = "running", last_date: int = 0,
                   date_unit: str = "all") -> Dict[str, Any]:
        """GET /pd/v3/stats/detail —— 运动记录列表（records[].logs[].stats）"""
        path = (f"/pd/v3/stats/detail?dateUnit={date_unit}"
                f"&type={sport_type}&lastDate={last_date}")
        return self.request("GET", path)

    def upload_sportlog(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        POST /pd/v5/sportlog —— 运动日志主上传通道。
        走这里上传的记录，服务端来源标记 = App 自身生成（界面显示 "Keep App 自动生成"）。
        """
        return self.request("POST", "/pd/v5/sportlog", payload)

    def exit_sportlog(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/pd/v5/sportlog/exit", payload)

    def modify_sportlog(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/pd/v5/sport-log/modify", payload)

    def check_runninglog(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/pd/v3/runninglogs/check", payload)

    # ---- 日志卡片标签 / 运动数据同步页（H5 BFF） --------------------------
    def trace_log_label(self, log_id: str) -> Dict[str, Any]:
        """GET /minnow-webapp/v1/trace/logLabel —— 卡片来源标签（"Keep App 自动生成"等）"""
        return self.request("GET", f"/minnow-webapp/v1/trace/logLabel?logId={log_id}")

    def sportlog_detail(self, log_id: str) -> Dict[str, Any]:
        return self.request("GET", f"/minnow-webapp/v2/sportlog/{log_id}")


# ----------------------------------------------------------------------------
# 5. 运动日志上传体模板（字段名取自 9.1.140 字符串池，值需按真实记录对齐）
# ----------------------------------------------------------------------------
def build_sportlog_payload(*, sport_type: str = "running",
                           start_ms: int, duration_sec: int,
                           distance_m: int, calorie: int,
                           device_model: str = "SM-PIXEL",
                           manufacturer: str = "samsung") -> Dict[str, Any]:
    """
    最小可用骨架。字段对齐顺序：
      sportType / startTime / duration / distance / calorie / vendor{...}
    其余字段（segments、schema、extendInfo 等）建议直接复用 hook 到的真实 body，
    否则容易被服务端判为异常数据（isDoubtful）。
    """
    end_ms = start_ms + duration_sec * 1000
    return {
        "sportType": sport_type,
        "startTime": start_ms,
        "endTime": end_ms,
        "duration": duration_sec,
        "distance": distance_m,
        "calorie": calorie,
        "timeZone": "Asia/Shanghai",
        "deviceType": "android",
        "appVersion": APP_VERSION,
        "uploadTime": int(time.time() * 1000),
        "vendor": {
            "source": "keep",                 # ← 关键：来源标记，App 自身取值
            "manufacturer": manufacturer,
            "deviceModel": device_model,
            "genre": "phone",
            "vendorRecordId": str(uuid.uuid4()),
        },
    }


# ----------------------------------------------------------------------------
# 6. CLI
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Keep 9.1.140 API client (fixture)")
    ap.add_argument("--token", default=None, help="已有 Bearer token")
    ap.add_argument("--sms", nargs=2, metavar=("MOBILE", "CODE"), help="短信登录")
    ap.add_argument("--pwd", nargs=2, metavar=("MOBILE", "PASSWORD"), help="密码登录")
    ap.add_argument("--stats", action="store_true", help="拉取跑步记录")
    ap.add_argument("--selftest", action="store_true", help="离线算法自检")
    args = ap.parse_args()

    if args.selftest:
        buf = bytearray(40)
        buf[:32] = b"3bb776e25f1f4f7334f706d723adae79"
        print("native_tail sample :", native_tail(buf), "(expect e26a6a56)")
        body = '{"androidId":"14c5efodfe4e773f"}'
        print("aes roundtrip      :", aes_decrypt(aes_encrypt(body)) == body)
        print("sign(body,url)     :", make_sign('{"a":1}', BASE_URL + "/pd/v5/sportlog"))
        raise SystemExit(0)

    c = KeepClient(token=args.token)
    if args.sms:
        print(json.dumps(c.login_sms(*args.sms), ensure_ascii=False, indent=2))
        print("TOKEN =", c.token)
    if args.pwd:
        print(json.dumps(c.login_password(*args.pwd), ensure_ascii=False, indent=2))
        print("TOKEN =", c.token)
    if args.stats:
        print(json.dumps(c.list_stats(), ensure_ascii=False)[:2000])
