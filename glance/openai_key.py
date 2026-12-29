# -*- coding: utf-8 -*-
"""OpenAI 密钥由当前 Windows 用户的 DPAPI 保护，独立于 config.json。"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

from .paths import DATA
from .openai_translation import DEFAULT_BASE, normalize_base

_KEY_FILE = DATA / "openai.key"
_CRYPTPROTECT_UI_FORBIDDEN = 1


class KeyStorageError(Exception):
    """可直接显示给用户的提示，不包含密钥或底层异常。"""


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise KeyStorageError("请在 Windows 上使用本机密钥存储。")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    blob_ptr = ctypes.POINTER(_Blob)
    fn.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, blob_ptr]
    fn.restype = wintypes.BOOL
    buf = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.addressof(buf))
    result = _Blob()
    try:
        # 不使用 CRYPTPROTECT_LOCAL_MACHINE，不弹系统输入框。
        if not fn(ctypes.byref(source), None, None, None, None,
                  _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.memset(buf, 0, len(buf))
        if result.pbData:
            ctypes.memset(result.pbData, 0, result.cbData)
            free(result.pbData)


def _path(base_url: str):
    base_url = normalize_base(base_url)
    if base_url == DEFAULT_BASE:
        return _KEY_FILE  # 旧版官方密钥不迁移，不回填到兼容地址
    suffix = hashlib.sha256(base_url.encode("utf-8")).hexdigest()
    return _KEY_FILE.with_name(f"openai-{suffix}.key")


def has_key(base_url: str = DEFAULT_BASE) -> bool:
    return _path(base_url).is_file()


def load_key(base_url: str = DEFAULT_BASE) -> str:
    try:
        encrypted = _path(base_url).read_bytes()
    except FileNotFoundError:
        return ""
    except OSError:
        raise KeyStorageError("无法读取 OpenAI 密钥，请检查数据目录权限。") from None
    try:
        return _dpapi(encrypted, protect=False).decode("utf-8")
    except (OSError, UnicodeError):
        raise KeyStorageError("无法解密 OpenAI 密钥，请在当前 Windows 账号下重新填写。") from None


def save_key(key: str, base_url: str = DEFAULT_BASE) -> None:
    if not isinstance(key, str) or not key.strip():
        raise KeyStorageError("请先填写 OpenAI 密钥。")
    temp = None
    try:
        encrypted = _dpapi(key.strip().encode("utf-8"), protect=True)
        _KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=_KEY_FILE.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(_path(base_url))
    except (OSError, UnicodeError):
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        raise KeyStorageError("无法保存 OpenAI 密钥，请检查 Windows 账号和数据目录权限。") from None


def clear_key(base_url: str = DEFAULT_BASE) -> None:
    try:
        _path(base_url).unlink(missing_ok=True)
    except OSError:
        raise KeyStorageError("无法清除 OpenAI 密钥，请检查数据目录权限。") from None
