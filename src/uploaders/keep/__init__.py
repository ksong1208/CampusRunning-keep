#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Keep 直传子模块

把生成好的轨迹文件直接写入 Keep 账号（/pd/v5/sportlog），
记录在 Keep 里显示为「App 自动生成」，带地图、配速、步频、爬升。

对外只需要 service 层：
    from src.uploaders.keep import service
    service.grab_headers()            # adb 直读登录态
    service.upload_files([...])       # 批量上传
"""

from .service import (  # noqa: F401
    KeepUploadError,
    UploadBatch,
    UploadResult,
    build_body,
    dedupe_key,
    grab_headers,
    has_headers,
    load_headers,
    load_uploaded,
    status,
    token_expiry,
    upload_files,
    verify,
)

__all__ = [
    "KeepUploadError", "UploadBatch", "UploadResult",
    "build_body", "dedupe_key", "grab_headers", "has_headers",
    "load_headers", "load_uploaded", "status", "token_expiry",
    "upload_files", "verify",
]
