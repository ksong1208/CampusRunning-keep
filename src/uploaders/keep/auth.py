# -*- coding: utf-8 -*-
"""device_auth.py —— 直接从已 root 的设备（MuMu / 真机 root）读出 Keep 登录态

为什么不用 mitmproxy：
    抓包方案要在本机跑 mitmdump、生成 CA、把 CA 塞进系统证书区、再走代理，
    换台电脑就得重来一遍，而且对方机器往往连 Python 都没有 —— 这就是
    「没有 C:\\Users\\xxx/.mitmproxy/mitmproxy-ca-cert.pem」那个报错的由来。

实际上 Keep 把长效 JWT 明文存在 App 私有目录里：
    /data/data/com.gotokeep.keep/files/mmkv/user_info      ← MMKV，明文可 grep
    /data/data/com.gotokeep.keep/shared_prefs/*.xml        ← device-id 也在这里
有 root 就能直接读出来，零依赖、五秒完成，不装证书、不改代理、不需要 Keep 在前台。

用法：
    python device_auth.py                 # 读出来并写 real_headers.json
    python device_auth.py --serial 127.0.0.1:16384
    python device_auth.py --check         # 读出后联网校验 token 是否可用
    python device_auth.py --no-save       # 只看不写
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _data_dir() -> str:
    """登录态落地目录：config/keep/"""
    try:
        from src.paths import get_config_dir
        d = os.path.join(get_config_dir(), "keep")
    except Exception:
        d = HERE
    os.makedirs(d, exist_ok=True)
    return d
PKG = "com.gotokeep.keep"
MMKV_USER = f"/data/data/{PKG}/files/mmkv/user_info"
PREFS_DIR = f"/data/data/{PKG}/shared_prefs"
OUT = os.path.join(_data_dir(), "real_headers.json")
DEV_CACHE = os.path.join(_data_dir(), "device_id.txt")

JWT_RE = re.compile(rb"eyJ[A-Za-z0-9_\-]{5,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
DEV_RE = re.compile(rb"kpbw[a-z0-9]{30,60}")

# 抓包里那些和账号/设备无关的固定头，直接内嵌，免得依赖模板文件
DEFAULT_HEADERS = {
    "x-encrypt-code": "20240725.2",
    "x-is-guest": "N",
    "x-mock": "false",
    "x-is-support-64-bit": "true",
    "x-exp-info": ('{"inSearchMiddleExp":true,"courseInfoExpGroup":"C","inSportTabNewStyleExp":true,'
                   '"inApp90FrameworkExp":true,"inFilterV2Exp":true,"inActivityRefactorExp":true,'
                   '"searchMiddleExpGroup":"E","inApp91FrameworkExp":true,'
                   '"personalizedCourseLabelExpGroup":"A","shareExpGroup":"C"}'),
    "x-locale": "zh-Hans-CN",
    "x-app-platform": "keepapp",
    "x-connection-type": "2",
    "x-channel": "keep_homepage___default",
    "x-ai-coach-id": "6881f1b07dc86f0001f13130",
    "x-is-new-device": "true",
    "x-os": "Android",
    "x-keep-timezone": "Asia/Shanghai",
}


# ---------------------------------------------------------------- adb

def adb_exe() -> str:
    """找 adb：项目内置 → PATH → 模拟器自带 → Android SDK"""
    import shutil

    env = os.environ.get("ADB")
    if env and os.path.exists(env):
        return env

    # 项目根目录下的 platform-tools（可选放置）
    root = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
    candidates = [
        os.path.join(root, "platform-tools", "adb.exe"),
        os.path.join(HERE, "platform-tools", "adb.exe"),
        os.path.join(HERE, "adb.exe"),
    ]
    # frozen 打包后：exe 同级 / _internal 里各放一份都可能
    try:
        from src.paths import get_project_root, get_resource_root
        for base in (get_project_root(), get_resource_root()):
            candidates.insert(0, os.path.join(base, "platform-tools", "adb.exe"))
            candidates.insert(1, os.path.join(base, "adb.exe"))
    except Exception:
        pass
    for p in candidates:
        if p and os.path.exists(p):
            return p

    which = shutil.which("adb")
    if which:
        return which

    # 常见模拟器 / SDK 路径（Windows）
    local = os.environ.get("LOCALAPPDATA", "")
    program = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    guesses = [
        os.path.join(local, "Android", "Sdk", "platform-tools", "adb.exe"),
        os.path.join(local, "MuMu", "emulator", "adb.exe"),
        os.path.join(program, "Netease", "MuMuPlayer-12.0", "shell", "adb.exe"),
        os.path.join(program, "Netease", "MuMu Player 12", "shell", "adb.exe"),
        os.path.join(program_x86, "Netease", "MuMuPlayer-12.0", "shell", "adb.exe"),
        os.path.join(program, "LDPlayer", "LDPlayer9", "adb.exe"),
        os.path.join(program_x86, "Nox", "bin", "nox_adb.exe"),
    ]
    for p in guesses:
        if p and os.path.exists(p):
            return p

    raise RuntimeError(
        "找不到 adb。三种办法任选一种：\n"
        "  1. 把 platform-tools 目录放到项目根目录（里面有 adb.exe）\n"
        "  2. 把 adb 所在目录加进 PATH\n"
        "  3. 设置环境变量 ADB 指向 adb.exe 的完整路径")


def adb(args, serial=None, timeout=40, binary=False):
    cmd = [adb_exe()]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if binary:
        return r.stdout
    try:
        return r.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def connect(serial: str | None = None) -> str:
    """连上模拟器/真机，返回 serial"""
    cands = [serial] if serial else ["127.0.0.1:16384", "127.0.0.1:7555", "127.0.0.1:5555"]
    for c in cands:
        if not c:
            continue
        adb(["connect", c], timeout=10)
    if serial:
        return serial
    for line in adb(["devices"]).splitlines()[1:]:
        if "\tdevice" in line:
            return line.split("\t")[0].strip()
    raise RuntimeError("没检测到设备：先启动 MuMu 模拟器并打开 ADB 调试")


def is_root(serial: str) -> bool:
    return "uid=0" in adb(["shell", "id"], serial=serial, timeout=15)


def ensure_root(serial: str) -> None:
    if is_root(serial):
        return
    adb(["root"], serial=serial, timeout=20)
    time.sleep(2)
    if not is_root(serial):
        raise RuntimeError(
            "设备没有 root 权限，读不到 App 私有目录。\n"
            "  · MuMu：设置 → 其他 → 打开 ROOT 权限，然后重启模拟器\n"
            "  · 真机：需要 root（Magisk）；没 root 就改用手动填 token")


# ---------------------------------------------------------------- 读数据

def read_token(serial: str) -> tuple[str, dict]:
    """从 MMKV 里抠出长效 JWT，返回 (token, payload)"""
    raw = adb(["exec-out", f"cat {MMKV_USER}"], serial=serial, binary=True, timeout=30)
    if not raw:
        raise RuntimeError(f"读不到 {MMKV_USER}（可能 Keep 未登录过）")

    best = None
    for m in JWT_RE.finditer(raw):
        tok = m.group(0).decode()
        try:
            p = tok.split(".")[1]
            p += "=" * (-len(p) % 4)
            payload = json.loads(base64.urlsafe_b64decode(p))
        except Exception:
            continue
        # Authorization 用的那个是带 _id 的；只有 uid 的 24h token 不能调 API
        if "_id" in payload:
            best = (tok, payload)
            break
    if not best:
        raise RuntimeError("MMKV 里没找到长效 JWT：确认 Keep 已登录，并重启一次 App")
    return best


def read_device_id(serial: str, required: bool = False) -> str:
    """尽力读真实的 x-device-id。

    实测（2026-11-30）：服务端**不校验**这个头 —— 随便填、留空、甚至整个头删掉，
    /pd/v3/stats/detail 都正常返回。所以这里只做“能读到就用真实的”，读不到就
    用一个本地缓存的固定值，绝不让它把整个取登录态流程卡死。
    """
    cmds = (
        f"grep -rhoE 'kpbw[a-z0-9]{{30,60}}' {PREFS_DIR} 2>/dev/null | head -1",
        f"grep -rho 'kpbw[a-z0-9]' {PREFS_DIR} 2>/dev/null | head -1",
        f"grep -rl 'kpbw' {PREFS_DIR} 2>/dev/null | head -3",
    )
    for cmd in cmds:
        try:
            out = adb(["shell", cmd], serial=serial, timeout=25)
        except Exception:
            continue
        m = re.search(r"kpbw[a-z0-9]{30,60}", out or "")
        if m:
            return _remember(m.group(0))

    # 兜底 1：整个 prefs 目录打包拉回来本地找（不依赖设备端 grep 的参数支持）
    try:
        raw = adb(["exec-out", f"tar -cf - {PREFS_DIR} 2>/dev/null"],
                  serial=serial, binary=True, timeout=60)
        m = DEV_RE.search(raw or b"")
        if m:
            return _remember(m.group(0).decode())
    except Exception:
        pass

    # 兜底 2：App 的日志库/mmkv 里也出现过 device-id
    try:
        raw = adb(["exec-out", f"cat {MMKV_USER} /data/data/{PKG}/databases/logger_database.db "
                               "2>/dev/null"], serial=serial, binary=True, timeout=40)
        m = DEV_RE.search(raw or b"")
        if m:
            return _remember(m.group(0).decode())
    except Exception:
        pass

    if required:
        raise RuntimeError("没找到 device-id（x-device-id）")
    return _cached_or_new()


def _remember(dev: str) -> str:
    try:
        open(DEV_CACHE, "w", encoding="utf-8").write(dev)
    except Exception:
        pass
    return dev


def _cached_or_new() -> str:
    """真实值读不到时，用本地缓存的固定值；没有就生成一次并记下来

    服务端不校验这个头，但同一账号每次都换值容易触发风控，所以缓存住。
    """
    if os.path.exists(DEV_CACHE):
        v = open(DEV_CACHE, encoding="utf-8").read().strip()
        if v:
            return v
    import random
    import string
    v = "kpbw" + "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(38))
    try:
        open(DEV_CACHE, "w", encoding="utf-8").write(v)
    except Exception:
        pass
    return v


def read_props(serial: str) -> dict:
    def gp(k: str) -> str:
        return adb(["shell", f"getprop {k}"], serial=serial, timeout=15).strip() or ""

    vname, vcode = "", ""
    dump = adb(["shell", f"dumpsys package {PKG}"], serial=serial, timeout=40)
    m = re.search(r"versionName=(\S+)", dump)
    if m:
        vname = m.group(1)
    m = re.search(r"versionCode=(\d+)", dump)
    if m:
        vcode = m.group(1)

    size = (adb(["shell", "wm size"], serial=serial, timeout=15) or "").strip()
    dens = (adb(["shell", "wm density"], serial=serial, timeout=15) or "").strip()
    w = h = 0
    m = re.search(r"(\d+)x(\d+)", size.splitlines()[-1] if size else "")
    if m:
        w, h = int(m.group(1)), int(m.group(2))
    dpi = 0
    m = re.search(r"(\d+)", dens.splitlines()[-1] if dens else "")
    if m:
        dpi = int(m.group(1))
    w_dp = int(round(w * 160.0 / dpi)) if (w and dpi) else 0
    h_dp = int(round(h * 160.0 / dpi)) if (h and dpi) else 0

    return {
        "model": gp("ro.product.model") or "23117RK66C",
        "manufacturer": gp("ro.product.manufacturer") or "Redmi",
        "os_version": gp("ro.build.version.release") or "15",
        "version_name": vname or "9.1.140",
        "version_code": vcode or "50296",
        "screen_w": w_dp,
        "screen_h": h_dp,
        "tz": gp("persist.sys.timezone") or "Asia/Shanghai",
    }


def build_headers(serial: str, token: str | None = None) -> dict:
    serial = serial or connect()
    ensure_root(serial)
    if not token:
        token, payload = read_token(serial)
    else:
        payload = {}
    uid = payload.get("_id") or ""

    dev = read_device_id(serial)
    p = read_props(serial)
    now = int(time.time() * 1000)

    h = dict(DEFAULT_HEADERS)
    h.update({
        "x-device-id": dev,
        "user-agent": ("Keep+%s%%2FAndroid+%s-%s+%s+%s"
                       % (p["version_name"], p["os_version"], p["version_code"],
                          p["manufacturer"], p["model"])),
        "x-version-name": p["version_name"],
        "x-version-code": p["version_code"],
        "x-model": p["model"],
        "x-manufacturer": p["manufacturer"],
        "x-os-version": p["os_version"],
        "x-keep-timezone": p["tz"],
        "x-timestamp": str(now),
        "x-session-id": f"{uid}_{now}",
        "Authorization": f"Bearer {token}",
    })
    if uid:
        h["x-user-id"] = uid
    if p["screen_w"]:
        h["x-screen-width"] = str(p["screen_w"])
        h["x-screen-height"] = str(p["screen_h"])
    return h


# ---------------------------------------------------------------- 入口

def grab(serial: str | None = None, save: bool = True) -> dict:
    s = connect(serial)
    h = build_headers(s)
    if save:
        json.dump(h, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return h


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial")
    ap.add_argument("--check", action="store_true", help="联网校验 token 是否可用")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()

    try:
        h = grab(a.serial, save=not a.no_save)
    except Exception as e:
        print(f"[×] {e}")
        sys.exit(1)

    tok = h.get("Authorization", "")[7:]
    try:
        p = tok.split(".")[1]
        p += "=" * (-len(p) % 4)
        payload = json.loads(base64.urlsafe_b64decode(p))
    except Exception:
        payload = {}

    print(f"[√] device      {h.get('x-model')} / {h.get('x-manufacturer')} / Android {h.get('x-os-version')}")
    print(f"    device-id   {h.get('x-device-id')}")
    print(f"    user-id     {h.get('x-user-id')}")
    print(f"    token 长度  {len(tok)}  过期 {time.strftime('%Y-%m-%d', time.localtime(payload.get('exp', 0)))}")
    print(f"    workspace   {OUT if not a.no_save else '(未写入)'}")

    if a.check:
        try:
            from token_auto import verify
            ok, msg = verify(h)
            print(f"[{'√' if ok else '×'}] 校验       {msg}")
        except Exception as e:
            print(f"[?] 校验跳过：{e}")


if __name__ == "__main__":
    main()
