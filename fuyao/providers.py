# -*- coding: utf-8 -*-
"""模型供应商适配器。

国产优先：DeepSeek、豆包（火山引擎）、通义千问、Moonshot Kimi、智谱 GLM、
百川、百度文心、腾讯混元、讯飞星火；同时兼容任意 OpenAI-compatible 接口、
本地 Ollama / LM Studio，以及不联网的内置 Demo。

全部只用标准库 urllib；不安装任何第三方 SDK。

接口地址处理是这里最容易出错的地方：不同厂商的 OpenAI 兼容前缀各不相同
（`/v1`、`/api/v3`、`/api/paas/v4`、`/compatible-mode/v1`）。统一由
`_endpoint()` 判断，避免出现 `/v1/v1/chat/completions` 这类拼接错误。
"""

from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .config import resolve_api_key
from .types import Command
from .util import redact

DEFAULT_TIMEOUT = 90
RETRY_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class ProviderCancelled(ProviderError):
    """用户在请求过程中按下了停止。"""


@dataclass
class ChatMessage:
    role: str
    content: str
    images: List[str] = field(default_factory=list)  # data URLs

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"role": self.role, "content": self.content}
        if self.images:
            data["content"] = [
                {"type": "text", "text": self.content},
                *[{"type": "image_url", "image_url": {"url": img}} for img in self.images],
            ]
        return data


@dataclass
class ProviderInfo:
    id: str
    name: str
    base_url: str
    model: str
    vision: bool = True
    key_env: str = ""


def _endpoint(base: str, leaf: str) -> str:
    """把 OpenAI 兼容叶子路径拼到 base_url 上，保证只出现一次版本段。

    >>> _endpoint("https://api.deepseek.com/v1", "chat/completions")
    'https://api.deepseek.com/v1/chat/completions'
    >>> _endpoint("https://ark.cn-beijing.volces.com/api/v3", "chat/completions")
    'https://ark.cn-beijing.volces.com/api/v3/chat/completions'
    >>> _endpoint("https://gateway.example.com", "chat/completions")
    'https://gateway.example.com/v1/chat/completions'
    """
    base = (base or "").strip().rstrip("/")
    leaf = (leaf or "").lstrip("/")
    if not base:
        return ""
    if not leaf:
        return base
    if base.endswith("/" + leaf):
        return base
    tail = base.rsplit("/", 1)[-1].lower()
    if re.match(r"^v\d+$", tail):
        return base + "/" + leaf
    return base + "/v1/" + leaf


def _build_opener(cfg: Optional[Dict[str, Any]]) -> urllib.request.OpenerDirector:
    """HTTPS 校验使用系统证书；支持 http(s):// 与 socks5(h):// 代理。

    说明：标准库 urllib 的 ProxyHandler 只认识 HTTP CONNECT，遇到 socks5://
    会把整条 URL 当 HTTP 代理请求而失败。真正的 SOCKS5 握手在 ``proxy.py``
    里用标准库 socket 实现，这里只需把配置传进去。
    """
    proxy_url = str((cfg or {}).get("proxy") or "").strip()
    from .proxy import build_opener as _proxy_opener

    return _proxy_opener(proxy_url)


def _cancel_requested(cancel: Optional[Callable[[], bool]]) -> bool:
    try:
        return bool(cancel and cancel())
    except Exception:
        return False


def _open(req: urllib.request.Request, timeout: float,
          cfg: Optional[Dict[str, Any]]):
    from .proxy import ProxyConfigError

    try:
        opener = _build_opener(cfg)
    except ProxyConfigError as exc:
        # 代理地址写错是配置问题，不该按网络抖动重试 2 次
        raise ProviderError("代理地址配置有误：%s" % redact(str(exc)), status=0)
    return opener.open(req, timeout=timeout)


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str],
               timeout: float, cfg: Optional[Dict[str, Any]] = None,
               retries: int = 2,
               cancel: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    attempt = 0
    while True:
        if _cancel_requested(cancel):
            raise ProviderCancelled("已取消模型请求")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with _open(req, timeout, cfg) as resp:
                body = resp.read()
                text = body.decode("utf-8", "replace")
                try:
                    return json.loads(text)
                except ValueError:
                    raise ProviderError("供应商返回非 JSON：%s" % redact(text[:1000]))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:
                body = b""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            message = "供应商 HTTP %d：%s" % (
                exc.code, redact(body.decode("utf-8", "replace")[:1000]))
            if exc.code in RETRY_STATUS and attempt < retries:
                attempt += 1
                _backoff(attempt, cancel)
                continue
            raise ProviderError(message, status=exc.code)
        except ProviderError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < retries and not _cancel_requested(cancel):
                attempt += 1
                _backoff(attempt, cancel)
                continue
            raise ProviderError("供应商请求失败：%s" % redact(str(exc)))
        except Exception as exc:
            raise ProviderError("供应商请求失败：%s" % redact(str(exc)))


def _get_json(url: str, headers: Dict[str, str], timeout: float,
              cfg: Optional[Dict[str, Any]] = None, retries: int = 1,
              cancel: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    attempt = 0
    while True:
        if _cancel_requested(cancel):
            raise ProviderCancelled("已取消模型请求")
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with _open(req, timeout, cfg) as resp:
                text = resp.read().decode("utf-8", "replace")
            try:
                return json.loads(text)
            except ValueError:
                raise ProviderError("供应商返回非 JSON：%s" % redact(text[:500]))
        except urllib.error.HTTPError as exc:
            try:
                exc.close()
            except Exception:
                pass
            if exc.code in RETRY_STATUS and attempt < retries:
                attempt += 1
                _backoff(attempt, cancel)
                continue
            raise ProviderError("供应商 HTTP %d" % exc.code, status=exc.code)
        except ProviderError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < retries and not _cancel_requested(cancel):
                attempt += 1
                _backoff(attempt, cancel)
                continue
            raise ProviderError("供应商请求失败：%s" % redact(str(exc)))


def _backoff(attempt: int, cancel: Optional[Callable[[], bool]]) -> None:
    delay = min(4.0, 0.5 * (2 ** (attempt - 1)))
    end = time.time() + delay
    while time.time() < end:
        if _cancel_requested(cancel):
            raise ProviderCancelled("已取消模型请求")
        time.sleep(min(0.1, max(0.0, end - time.time())))


class BaseProvider:
    def __init__(self, info: ProviderInfo, cfg: Dict[str, Any]) -> None:
        self.info = info
        self.cfg = cfg
        self.timeout = float(cfg.get("timeout", DEFAULT_TIMEOUT))
        self.last_usage: Dict[str, Any] = {}
        # 由 Brain 在每轮请求前注入，用于在流式读取过程中及时停止
        self.cancel_check: Optional[Callable[[], bool]] = None

    def chat(self, messages: List[ChatMessage], temperature: float = 0.1,
             max_tokens: int = 900, stream: bool = False,
             on_chunk: Optional[Callable[[str], None]] = None) -> str:
        raise NotImplementedError

    def list_models(self) -> List[str]:
        url = _endpoint(self.info.base_url, "models")
        if not url:
            raise ProviderError("未配置接口地址，无法获取模型列表")
        result = _get_json(url, self._headers(), min(self.timeout, 30),
                           cfg=self.cfg, retries=1, cancel=self.cancel_check)
        rows = result.get("data")
        models: List[str] = []
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("id"):
                    models.append(str(row["id"]))
                elif isinstance(row, str):
                    models.append(row)
        models.sort()
        return models

    def key_status(self) -> Dict[str, Any]:
        return {"id": self.info.id, "set": bool(self.api_key()), "masked": self._mask()}

    def api_key(self) -> str:
        return resolve_api_key(self.cfg, self.info.id)

    def _mask(self) -> str:
        key = self.api_key()
        if not key:
            return ""
        if len(key) <= 8:
            return "****"
        return key[:4] + "…" + key[-4:]

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        key = self.api_key()
        if key:
            headers["Authorization"] = "Bearer %s" % key
        for k, v in (self.cfg.get("headers") or {}).items():
            headers[k] = v
        return headers

    def _chat_completions(self, messages: List[ChatMessage], temperature: float,
                          max_tokens: int, stream: bool,
                          on_chunk: Optional[Callable[[str], None]]) -> str:
        url = _endpoint(self.info.base_url, "chat/completions")
        if not url:
            raise ProviderError("未配置接口地址，请在「设置 → 模型」填写 base_url")
        payload: Dict[str, Any] = {
            "model": self.info.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if stream and on_chunk is not None:
            if bool(self.cfg.get("stream_usage", False)):
                payload["stream_options"] = {"include_usage": True}
            return self._stream(url, payload, on_chunk)
        result = _post_json(url, payload, self._headers(), self.timeout,
                            cfg=self.cfg, cancel=self.cancel_check)
        usage = result.get("usage")
        if isinstance(usage, dict):
            self.last_usage = usage
        try:
            return result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("供应商返回格式异常：%s" % redact(str(result)[:500]))

    def _stream(self, url: str, payload: Dict[str, Any],
                on_chunk: Callable[[str], None]) -> str:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._headers(), method="POST")
        collected: List[str] = []
        try:
            with _open(req, self.timeout, self.cfg) as resp:
                for raw_line in resp:
                    if _cancel_requested(self.cancel_check):
                        raise ProviderCancelled("已取消模型请求")
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    payload_text = line[5:].strip()
                    if payload_text == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload_text)
                    except ValueError:
                        continue
                    usage = chunk.get("usage")
                    if isinstance(usage, dict) and usage:
                        self.last_usage = usage
                    try:
                        delta = chunk["choices"][0]["delta"]
                    except (KeyError, IndexError, TypeError):
                        continue
                    content = delta.get("content")
                    if content:
                        collected.append(content)
                        on_chunk(content)
        except ProviderCancelled:
            raise
        except ProviderError:
            raise
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:
                body = b""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            raise ProviderError("流式请求 HTTP %d：%s" % (
                exc.code, redact(body.decode("utf-8", "replace")[:1000])), status=exc.code)
        except Exception as exc:
            raise ProviderError("流式请求失败：%s" % redact(str(exc)))
        return "".join(collected)


class DeepSeekProvider(BaseProvider):
    def chat(self, messages, temperature=0.1, max_tokens=900, stream=False,
             on_chunk=None):
        return self._chat_completions(messages, temperature, max_tokens, stream, on_chunk)


class OpenAICompatibleProvider(BaseProvider):
    """适配豆包、通义、Moonshot、智谱、百川、文心、混元、星火等任意
    OpenAI-compatible 接口，以及本地 Ollama / LM Studio。"""


class DemoProvider(BaseProvider):
    """内置离线演示：不联网、无密钥。按固定脚本回复常见任务，用于首次上手
    和离线环境验证。"""

    SCRIPTS = [
        ("打开微信", [
            'open "微信"',
            'wait 1500',
            'click 620 420',
        ]),
        ("搜索", [
            'press cmd+f',
            'wait 300',
            'type "联系人"',
            'press return',
        ]),
        ("向下滚动", [
            'scroll 640 360 0 400',
        ]),
        ("输入文本", [
            'type "你好，这是扶摇演示模式"',
            'press return',
        ]),
    ]

    def chat(self, messages, temperature=0.1, max_tokens=900, stream=False,
             on_chunk=None):
        user_text = ""
        for m in reversed(messages):
            if m.role == "user":
                user_text = m.content
                break
        commands = self._script_for(user_text)
        reply = "\n".join(commands + ['done "演示模式：以上为规划步骤，真实环境请切换到有模型的供应商。"'])
        if stream and on_chunk:
            for ch in reply:
                on_chunk(ch)
            return reply
        return reply

    def list_models(self) -> List[str]:
        return ["demo"]

    def _script_for(self, text: str) -> List[str]:
        t = text.lower()
        if "微信" in t or "wechat" in t:
            return self.SCRIPTS[0][1]
        if "搜索" in t or "search" in t:
            return self.SCRIPTS[1][1]
        if "滚动" in t or "scroll" in t:
            return self.SCRIPTS[2][1]
        if "输入" in t or "type" in t or "打字" in t:
            return self.SCRIPTS[3][1]
        return [
            'say "收到，我是扶摇内置演示助手。当前未配置模型供应商，请在设置里填入 DeepSeek/通义千问/豆包等 API Key，或保持演示模式体验。"',
            'wait 800',
            'done "演示模式已就绪，请配置模型后再开始真实任务。"',
        ]


def build_provider(cfg: Dict[str, Any]) -> BaseProvider:
    prov = cfg.get("provider", {})
    pid = prov.get("id", "demo").lower()
    info = ProviderInfo(
        id=pid,
        name=prov.get("name", pid),
        base_url=prov.get("base_url", ""),
        model=prov.get("model", "demo"),
        vision=bool(prov.get("vision", True)),
        key_env=prov.get("key_env", ""),
    )
    if pid == "deepseek":
        info.base_url = prov.get("base_url") or "https://api.deepseek.com/v1"
        info.model = prov.get("model") or "deepseek-chat"
        return DeepSeekProvider(info, prov)
    if pid == "demo":
        return DemoProvider(info, prov)
    if pid == "openai":
        info.base_url = prov.get("base_url") or "https://api.openai.com/v1"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("doubao", "ark", "volcengine"):
        info.base_url = prov.get("base_url") or "https://ark.cn-beijing.volces.com/api/v3"
        info.model = prov.get("model") or "ep-xxx"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("qwen", "tongyi", "dashscope"):
        info.base_url = prov.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        info.model = prov.get("model") or "qwen-turbo"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("moonshot", "kimi"):
        info.base_url = prov.get("base_url") or "https://api.moonshot.cn/v1"
        info.model = prov.get("model") or "moonshot-v1-8k"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("zhipu", "glm"):
        info.base_url = prov.get("base_url") or "https://open.bigmodel.cn/api/paas/v4"
        info.model = prov.get("model") or "glm-4"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("baichuan",):
        info.base_url = prov.get("base_url") or "https://api.baichuan-ai.com/v1"
        info.model = prov.get("model") or "Baichuan4"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("ernie", "wenxin", "baidu"):
        # 千帆 v2 提供 OpenAI 兼容接口，Bearer API Key 直接鉴权
        info.base_url = prov.get("base_url") or "https://qianfan.baidubce.com/v2"
        info.model = prov.get("model") or "ernie-4.0-8k"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("hunyuan", "tencent"):
        info.base_url = prov.get("base_url") or "https://api.hunyuan.cloud.tencent.com/v1"
        info.model = prov.get("model") or "hunyuan-turbos-latest"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("xinghuo", "iflytek"):
        info.base_url = prov.get("base_url") or "https://spark-api-open.xf-yun.com/v1"
        info.model = prov.get("model") or "generalv3.5"
        return OpenAICompatibleProvider(info, prov)
    if pid in ("ollama", "lmstudio", "local"):
        info.base_url = prov.get("base_url") or "http://127.0.0.1:11434/v1"
        info.model = prov.get("model") or "llama3"
        return OpenAICompatibleProvider(info, prov)
    # 自定义 OpenAI-compatible
    if prov.get("base_url"):
        return OpenAICompatibleProvider(info, prov)
    return DemoProvider(info, prov)


def available_providers() -> List[ProviderInfo]:
    return [
        ProviderInfo("demo", "内置演示（离线，无需密钥）", "", "demo", vision=False),
        ProviderInfo("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
        ProviderInfo("doubao", "豆包（火山引擎 Ark）", "https://ark.cn-beijing.volces.com/api/v3", "ep-xxx"),
        ProviderInfo("qwen", "通义千问（阿里云 DashScope）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-turbo"),
        ProviderInfo("moonshot", "Moonshot Kimi", "https://api.moonshot.cn/v1", "moonshot-v1-8k"),
        ProviderInfo("zhipu", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-4"),
        ProviderInfo("baichuan", "百川大模型", "https://api.baichuan-ai.com/v1", "Baichuan4"),
        ProviderInfo("ernie", "百度文心 ERNIE", "https://qianfan.baidubce.com/v2", "ernie-4.0-8k"),
        ProviderInfo("hunyuan", "腾讯混元", "https://api.hunyuan.cloud.tencent.com/v1", "hunyuan-turbos-latest"),
        ProviderInfo("xinghuo", "讯飞星火", "https://spark-api-open.xf-yun.com/v1", "generalv3.5"),
        ProviderInfo("openai", "OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
        ProviderInfo("ollama", "本地 Ollama", "http://127.0.0.1:11434/v1", "llama3"),
        ProviderInfo("lmstudio", "本地 LM Studio", "http://127.0.0.1:1234/v1", "local-model"),
        ProviderInfo("custom", "自定义 OpenAI-compatible", "", ""),
    ]
