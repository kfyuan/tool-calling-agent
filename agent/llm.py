"""LLM 客户端：可切换后端（云端 API / 本地 LLaMA-Factory）。

默认走 DeepSeek 官方 API。想做「本地微调模型跑 Agent」的演示时，
用 llamafactory-cli api 起一个 OpenAI 兼容服务，然后：
    set LF_BACKEND=local
    set LF_BASE_URL=http://127.0.0.1:8000/v1
    set LF_MODEL=qwen2.5-1.5b-instruct
"""
import os

from openai import OpenAI

_DEFAULTS = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",
    },
    "local": {
        "base_url": "http://127.0.0.1:8000/v1",
        "key_env": "LOCAL_API_KEY",
        "model": "qwen2.5-1.5b-instruct",
    },
}


class LLM(object):
    def __init__(self, backend=None, base_url=None, api_key=None, model=None):
        backend = (backend or os.environ.get("LF_BACKEND") or "deepseek").lower()
        if backend not in _DEFAULTS:
            raise ValueError("未知后端 %r，可选 %s" % (backend, list(_DEFAULTS)))

        cfg = _DEFAULTS[backend]
        self.backend = backend
        self.base_url = base_url or os.environ.get("LF_BASE_URL") or cfg["base_url"]
        self.model = model or os.environ.get("LF_MODEL") or cfg["model"]
        self.api_key = (
            api_key
            or os.environ.get("LF_API_KEY")
            or os.environ.get(cfg["key_env"])
            or "EMPTY"  # 本地服务通常不校验
        )
        self.client = OpenAI(base_url=self.base_url, api_key=self.api_key, timeout=120.0)

    def chat(self, messages, tools=None, temperature=0.0, **kwargs):
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        payload.update(kwargs)
        return self.client.chat.completions.create(**payload)

    def complete(self, messages, temperature=0.0):
        """纯文本补全（不挂工具），给闸门和最终回答用。"""
        resp = self.chat(messages, tools=None, temperature=temperature)
        return resp.choices[0].message.content or ""

    def __repr__(self):
        return "LLM(backend=%s, model=%s, base_url=%s)" % (
            self.backend,
            self.model,
            self.base_url,
        )
