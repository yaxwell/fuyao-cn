# -*- coding: utf-8 -*-
"""纯标准库网络代理：HTTP(S) 代理 + 真正的 SOCKS5 客户端。

为什么自己写 SOCKS5：urllib 的 `ProxyHandler` 只会说 HTTP CONNECT，
配置 `socks5://` 时它会把整个 URL 当成 HTTP 代理去请求，结果是神秘超时。
这里用 80 行标准库实现 RFC 1928 / RFC 1929：

- 支持 `socks5://` 与 `socks5h://`（目标域名一律交给代理解析，避免本机 DNS 污染）；
- 支持 `socks5://用户:密码@主机:端口` 用户名密码认证；
- 支持 `http://` 代理（HTTPS 目标由 urllib 走 CONNECT 隧道）；
- `https://` 代理需要 TLS-to-proxy，标准库不支持，直接给出明确报错而不是静默降级。
- 不引入任何第三方依赖，Python 3.8+ 可用。
"""

from __future__ import annotations

import functools
import http.client
import ipaddress
import socket
import ssl
import struct
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

SUPPORTED_SCHEMES = ("http", "socks5", "socks5h")

_REPLY_ERRORS = {
    1: "SOCKS5 代理服务器内部错误",
    2: "SOCKS5 代理规则不允许连接",
    3: "SOCKS5 代理网络不可达",
    4: "SOCKS5 代理无法连接到目标主机",
    5: "SOCKS5 代理连接被目标拒绝",
    6: "SOCKS5 代理连接超时",
    7: "SOCKS5 代理不支持该命令",
    8: "SOCKS5 代理不支持该地址类型",
}


class ProxyError(OSError):
    """SOCKS5 握手/连接失败（作为 OSError 会被 urllib 包装成 URLError，可重试）。"""


class ProxyConfigError(ProxyError):
    """代理地址本身不合法（协议/主机/端口），重试没有意义，应立即报给用户。"""


def parse_proxy(url: str) -> Optional[Dict[str, Any]]:
    """解析代理地址；空字符串返回 None。格式非法时抛 ProxyConfigError。"""
    url = (url or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "http://" + url
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in SUPPORTED_SCHEMES:
        raise ProxyConfigError(
            "不支持的代理协议：%s（支持 http://、socks5://、socks5h://）" % scheme
        )
    if scheme == "https":
        raise ProxyConfigError(
            "不支持 https:// 代理（标准库只能与 HTTP 代理明文握手），请改用 http://")
    if not parts.hostname:
        raise ProxyConfigError("代理地址缺少主机名：%s" % url)
    try:
        port = parts.port
    except ValueError:
        raise ProxyConfigError("代理端口无效：%s" % url)
    if port is None:
        port = 1080 if scheme.startswith("socks5") else 8080
    return {
        "scheme": scheme,
        "host": parts.hostname,
        "port": int(port),
        "username": urllib.parse.unquote(parts.username or ""),
        "password": urllib.parse.unquote(parts.password or ""),
    }


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    buf = b""
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise ProxyError("SOCKS5 代理提前关闭了连接")
        buf += chunk
    return buf


def _encode_target(host: str) -> bytes:
    target = (host or "").strip().strip("[]")
    try:
        ip = ipaddress.ip_address(target)
        return (b"\x01" if ip.version == 4 else b"\x04") + ip.packed
    except ValueError:
        pass
    try:
        raw = target.encode("idna")
    except UnicodeError:
        raw = target.encode("utf-8")
    if not raw or len(raw) > 255:
        raise ProxyError("目标主机名过长，无法通过 SOCKS5 解析：%s" % host)
    return b"\x03" + bytes([len(raw)]) + raw


def socks5_connect(spec: Dict[str, Any], host: str, port: int,
                   timeout: Optional[float] = None) -> socket.socket:
    """经 SOCKS5 代理连接 host:port，返回已建立隧道（未 TLS）的 socket。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if timeout:
        sock.settimeout(timeout)
    try:
        try:
            sock.connect((spec["host"], int(spec["port"])))
        except OSError as exc:
            raise ProxyError("无法连接 SOCKS5 代理 %s:%s（%s）" % (
                spec["host"], spec["port"], exc))
        user = spec.get("username") or ""
        password = spec.get("password") or ""
        methods = b"\x00\x02" if (user or password) else b"\x00"
        sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
        ver, method = _recv_exact(sock, 2)
        if ver != 5:
            raise ProxyError("对方不是 SOCKS5 代理（版本号 %d）" % ver)
        if method == 0x02:
            if not (user or password):
                raise ProxyError("SOCKS5 代理要求用户名密码，请用 socks5://用户:密码@主机:端口")
            ub = user.encode("utf-8")
            pb = password.encode("utf-8")
            if len(ub) > 255 or len(pb) > 255:
                raise ProxyError("SOCKS5 用户名或密码过长")
            sock.sendall(b"\x01" + bytes([len(ub)]) + ub + bytes([len(pb)]) + pb)
            _aver, status = _recv_exact(sock, 2)
            if status != 0:
                raise ProxyError("SOCKS5 用户名密码认证失败")
        elif method != 0x00:
            raise ProxyError("SOCKS5 代理拒绝了所有认证方式")
        sock.sendall(b"\x05\x01\x00" + _encode_target(host) + struct.pack("!H", int(port)))
        head = _recv_exact(sock, 4)
        if head[0] != 5:
            raise ProxyError("SOCKS5 代理响应格式异常")
        if head[1] != 0:
            raise ProxyError(_REPLY_ERRORS.get(head[1], "SOCKS5 代理连接失败（代码 %d）" % head[1]))
        atyp = head[3]
        if atyp == 1:
            _recv_exact(sock, 4 + 2)
        elif atyp == 4:
            _recv_exact(sock, 16 + 2)
        elif atyp == 3:
            length = _recv_exact(sock, 1)[0]
            _recv_exact(sock, length + 2)
        else:
            raise ProxyError("SOCKS5 代理返回了未知地址类型")
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


class _SocksHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args: Any, proxy: Optional[Dict[str, Any]] = None, **kwargs: Any) -> None:
        self._socks_proxy = proxy or {}
        super().__init__(*args, **kwargs)

    def connect(self) -> None:
        self.sock = socks5_connect(self._socks_proxy, self.host, int(self.port), self.timeout)


class _SocksHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args: Any, proxy: Optional[Dict[str, Any]] = None, **kwargs: Any) -> None:
        self._socks_proxy = proxy or {}
        super().__init__(*args, **kwargs)

    def connect(self) -> None:
        raw = socks5_connect(self._socks_proxy, self.host, int(self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _SocksHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, spec: Dict[str, Any]) -> None:
        super().__init__()
        self._spec = spec

    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(functools.partial(_SocksHTTPConnection, proxy=self._spec), req)


class _SocksHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, spec: Dict[str, Any], context: ssl.SSLContext) -> None:
        super().__init__(context=context)
        self._spec = spec

    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(
            functools.partial(_SocksHTTPSConnection, proxy=self._spec, context=self._context),
            req,
        )


def build_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    """按代理地址构建 urllib opener；空代理 = 直连（沿用系统代理环境变量）。"""
    context = ssl.create_default_context()
    spec = parse_proxy(proxy_url)
    if spec is None:
        return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))
    if spec["scheme"] == "http":
        handlers = [
            urllib.request.HTTPSHandler(context=context),
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}),
        ]
        return urllib.request.build_opener(*handlers)
    handlers = [
        urllib.request.ProxyHandler({}),
        _SocksHTTPHandler(spec),
        _SocksHTTPSHandler(spec, context),
    ]
    return urllib.request.build_opener(*handlers)
