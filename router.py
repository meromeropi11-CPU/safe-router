#!/usr/bin/env python3
"""Safe Router - a small, local-only, OpenAI-compatible AI router.

Design rules (the opposite of the risky defaults we found in 9Router):
  * Binds to 127.0.0.1 only. There is no LAN/internet mode.
  * A local API token is always required (models list included).
  * Official API keys only, read from environment variables.
    No subscription OAuth reuse, no multi-account rotation.
  * No telemetry, no cloud sync, no external assets in the dashboard.
  * Prompt/response content is never logged. Usage log keeps metadata only.
  * Zero dependencies: Python 3.10+ standard library only.

Usage:
  python router.py            # serve on http://127.0.0.1:20129
  python router.py token      # print the local API token
  python router.py check      # validate config and show key presence
  python router.py init       # write a starter config.json
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "0.2.0"
# Pro license verification key (public half only; the private key never ships).
LICENSE_PUBLIC_MODULUS_HEX = "8804DF9D4F57AC972F6CA7E3C27B7261D38178B6B99BB73E221114583E983D5C56855CA87E02B1C511A83E016D941DA458214BE95EE043400019EE4C7EEB0A4C931C966ADF8216CA81CC6B9015303AC6E75BF81E5F6FB7C723C8747C04748F2985C0A3878C132CE0BE3CA5244160EE626A9F0E967D4BC3931251D1BA8C35A0F2661390A236FCF5358D55E4DDE255DE84DEC654D330BBEB2FBB47D80A39DAA8EAC549FF890F31FBC07E1C2CF70C349C9630598C32E265E91B799C32B2713167590430093F665402C361FB1A309073F5DEE57EE2454BBDA490F2AFD03D5904F2136331C830F08747F3BED0D2F60581F2EF733845EC9C382ECD00104053E506E727"
LICENSE_PUBLIC_EXPONENT = 65537
SUPPORT_URL = "https://coconala.com/users/6422582"
HOST = "127.0.0.1"  # fixed on purpose
DEFAULT_PORT = 20129
MAX_BODY_BYTES = 10 * 1024 * 1024
BLOCKED_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata"}

DEFAULT_CONFIG = {
    "providers": [
        {
            "id": "gemini",
            "name": "Gemini (Google AI Studio API key)",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "api_key_env": "GEMINI_API_KEY",
            "enabled": True,
            "models": ["gemini-3-flash-preview", "gemini-2.5-flash"],
        },
        {
            "id": "groq",
            "name": "Groq",
            "base_url": "https://api.groq.com/openai/v1",
            "api_key_env": "GROQ_API_KEY",
            "enabled": True,
            "models": [],
        },
        {
            "id": "openrouter",
            "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key_env": "OPENROUTER_API_KEY",
            "enabled": True,
            "models": [],
        },
        {
            "id": "cerebras",
            "name": "Cerebras",
            "base_url": "https://api.cerebras.ai/v1",
            "api_key_env": "CEREBRAS_API_KEY",
            "enabled": True,
            "models": [],
        },
        {
            "id": "ollama",
            "name": "Ollama (local)",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key_env": None,
            "enabled": True,
            "models": [],
        },
        {
            "id": "lmstudio",
            "name": "LM Studio (local)",
            "base_url": "http://127.0.0.1:1234/v1",
            "api_key_env": None,
            "enabled": True,
            "models": [],
        },
    ],
    "combos": {
        "free-auto": ["gemini/gemini-3-flash-preview", "ollama/llama3.1"]
    },
    "upstream_timeout_seconds": 120,
    "cooldown_seconds_on_429": 60,
}


def is_loopback_host(hostname: str) -> bool:
    if hostname in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def validate_base_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"invalid base_url: {url!r}")
    host = parsed.hostname.lower()
    if host in BLOCKED_HOSTS:
        raise ValueError(f"blocked base_url host: {host}")
    if parsed.scheme == "http" and not is_loopback_host(host):
        raise ValueError(
            f"http base_url is only allowed for loopback providers: {url!r} "
            "(API keys must not travel over plain http)"
        )
    return url.rstrip("/")


class Config:
    def __init__(self, raw: dict):
        self.providers: dict[str, dict] = {}
        for entry in raw.get("providers", []):
            pid = str(entry["id"]).strip()
            if not pid or "/" in pid:
                raise ValueError(f"invalid provider id: {pid!r}")
            if pid in self.providers:
                raise ValueError(f"duplicate provider id: {pid}")
            provider = {
                "id": pid,
                "name": entry.get("name") or pid,
                "base_url": validate_base_url(str(entry["base_url"])),
                "api_key_env": entry.get("api_key_env") or None,
                "enabled": bool(entry.get("enabled", True)),
                "models": [str(m) for m in entry.get("models", [])],
            }
            self.providers[pid] = provider
        self.combos: dict[str, list[str]] = {}
        for name, routes in (raw.get("combos") or {}).items():
            routes = [str(r) for r in routes]
            for route in routes:
                self._split_route(route)  # validate format early
            self.combos[str(name)] = routes
        self.timeout = float(raw.get("upstream_timeout_seconds", 120))
        self.cooldown = float(raw.get("cooldown_seconds_on_429", 60))

    @staticmethod
    def _split_route(route: str) -> tuple[str, str]:
        if "/" not in route:
            raise ValueError(f"route must look like provider/model: {route!r}")
        provider_id, model = route.split("/", 1)
        if not provider_id or not model:
            raise ValueError(f"route must look like provider/model: {route!r}")
        return provider_id, model

    def resolve(self, model: str) -> list[tuple[dict, str]]:
        """Return [(provider, upstream_model), ...] in fallback order."""
        if model in self.combos:
            routes = self.combos[model]
        else:
            routes = [model]
        resolved = []
        for route in routes:
            provider_id, upstream_model = self._split_route(route)
            provider = self.providers.get(provider_id)
            if provider is None:
                raise LookupError(f"unknown provider: {provider_id}")
            resolved.append((provider, upstream_model))
        return resolved

    def api_key_for(self, provider: dict) -> str | None:
        env_name = provider.get("api_key_env")
        if not env_name:
            return None
        return os.environ.get(env_name) or None

    def provider_ready(self, provider: dict) -> tuple[bool, str]:
        if not provider["enabled"]:
            return False, "disabled"
        if provider.get("api_key_env") and not self.api_key_for(provider):
            return False, f"missing env {provider['api_key_env']}"
        return True, "ready"


def load_config(path: Path) -> Config:
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        raw = DEFAULT_CONFIG
    return Config(raw)


def get_or_create_token(data_dir: Path) -> str:
    env_token = os.environ.get("SAFE_ROUTER_TOKEN")
    if env_token:
        return env_token
    data_dir.mkdir(parents=True, exist_ok=True)
    token_path = data_dir / "token.txt"
    if token_path.exists():
        token = token_path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = "sr-" + secrets.token_urlsafe(32)
    token_path.write_text(token + "\n", encoding="utf-8")
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    print(f"[safe-router] created local API token at {token_path}")
    print("[safe-router] run `python router.py token` to display it")
    return token


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify_license(key_text: str) -> dict | None:
    """Verify an offline Pro license: base64url(payload).base64url(signature).

    Signature is RSA PKCS#1 v1.5 with SHA-256 over the payload bytes.
    Returns the payload dict when valid and unexpired, else None.
    """
    try:
        payload_b64, signature_b64 = key_text.strip().split(".", 1)
        payload = _b64url_decode(payload_b64)
        signature = _b64url_decode(signature_b64)
        modulus = int(LICENSE_PUBLIC_MODULUS_HEX, 16)
        key_bytes = (modulus.bit_length() + 7) // 8
        if len(signature) != key_bytes:
            return None
        encoded = pow(int.from_bytes(signature, "big"),
                      LICENSE_PUBLIC_EXPONENT, modulus).to_bytes(key_bytes, "big")
        digest_info = bytes.fromhex("3031300d060960864801650304020105000420")
        expected_tail = digest_info + hashlib.sha256(payload).digest()
        if not encoded.startswith(b"\x00\x01"):
            return None
        separator = encoded.find(b"\x00", 2)
        if separator < 0 or encoded[separator + 1:] != expected_tail:
            return None
        if any(byte != 0xFF for byte in encoded[2:separator]):
            return None
        data = json.loads(payload)
        if data.get("plan") != "pro":
            return None
        expires = data.get("exp")
        if expires is not None and float(expires) < time.time():
            return None
        return data
    except Exception:
        return None


class LicenseManager:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "license.txt"
        self._payload: dict | None = None
        if self.path.exists():
            self._payload = verify_license(
                self.path.read_text(encoding="utf-8", errors="replace"))

    @property
    def is_pro(self) -> bool:
        if self._payload is None:
            return False
        expires = self._payload.get("exp")
        return expires is None or float(expires) >= time.time()

    def info(self) -> dict:
        if self.is_pro and self._payload:
            return {"plan": "pro", "name": self._payload.get("name"),
                    "exp": self._payload.get("exp"),
                    "features": self._payload.get("features", [])}
        return {"plan": "free", "name": None, "exp": None, "features": []}

    def activate(self, key_text: str) -> bool:
        payload = verify_license(key_text)
        if payload is None:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(key_text.strip() + "\n", encoding="utf-8")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        self._payload = payload
        return True


class Router:
    def __init__(self, config: Config, data_dir: Path):
        self.config = config
        self.data_dir = data_dir
        self.license = LicenseManager(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._cooldown_until: dict[str, float] = {}
        self._lock = threading.Lock()

    # -- cooldown ---------------------------------------------------------
    def _route_key(self, provider_id: str, model: str) -> str:
        return f"{provider_id}/{model}"

    def cooldown_remaining(self, provider_id: str, model: str) -> float:
        with self._lock:
            until = self._cooldown_until.get(self._route_key(provider_id, model), 0)
        return max(0.0, until - time.time())

    def _start_cooldown(self, provider_id: str, model: str, seconds: float):
        seconds = min(max(seconds, 1.0), 600.0)
        with self._lock:
            self._cooldown_until[self._route_key(provider_id, model)] = (
                time.time() + seconds
            )

    # -- usage log (metadata only, never prompt/response content) --------
    def log_usage(self, record: dict):
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **record}
        try:
            with open(self.data_dir / "usage.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def usage_summary(self, limit: int = 1000) -> dict:
        path = self.data_dir / "usage.jsonl"
        if not path.exists():
            return {"total": 0, "by_provider": {}, "by_status": {}}
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        by_provider: Counter = Counter()
        by_status: Counter = Counter()
        total = 0
        for line in lines:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            total += 1
            by_provider[str(rec.get("provider", "?"))] += 1
            by_status[str(rec.get("status", "?"))] += 1
        return {
            "total": total,
            "by_provider": dict(by_provider),
            "by_status": dict(by_status),
        }

    # -- Pro features -----------------------------------------------------
    def export_usage_csv(self) -> bytes:
        """Pro: export usage metadata as CSV (still no prompt content)."""
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ts", "provider", "model", "status", "latency_ms",
                         "stream", "prompt_tokens", "completion_tokens"])
        path = self.data_dir / "usage.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                writer.writerow([rec.get("ts"), rec.get("provider"), rec.get("model"),
                                 rec.get("status"), rec.get("latency_ms"),
                                 rec.get("stream"), rec.get("prompt_tokens"),
                                 rec.get("completion_tokens")])
        return output.getvalue().encode("utf-8")

    def health_check(self) -> list[dict]:
        """Pro: probe each ready provider's /models endpoint."""
        results = []
        for provider in self.config.providers.values():
            ready, reason = self.config.provider_ready(provider)
            if not ready:
                results.append({"id": provider["id"], "ok": False, "detail": reason})
                continue
            headers = {}
            api_key = self.config.api_key_for(provider)
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            request = urllib.request.Request(
                provider["base_url"] + "/models", headers=headers, method="GET")
            started = time.time()
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    results.append({"id": provider["id"], "ok": response.getcode() == 200,
                                    "status": response.getcode(),
                                    "latency_ms": int((time.time() - started) * 1000)})
            except urllib.error.HTTPError as exc:
                results.append({"id": provider["id"], "ok": False, "status": exc.code,
                                "latency_ms": int((time.time() - started) * 1000)})
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                results.append({"id": provider["id"], "ok": False,
                                "detail": exc.__class__.__name__,
                                "latency_ms": int((time.time() - started) * 1000)})
        return results

    # -- upstream call ----------------------------------------------------
    def _upstream_request(self, provider: dict, payload: dict):
        url = provider["base_url"] + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        api_key = self.config.api_key_for(provider)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        return urllib.request.urlopen(request, timeout=self.config.timeout)

    def chat(self, payload: dict, send_stream) -> tuple[int, bytes, str]:
        """Route one chat completion.

        send_stream(status, content_type, chunk_iterable) is called when an
        upstream streaming response starts; in that case returns (200, b"", "").
        Otherwise returns (status, body_bytes, content_type).
        """
        model = str(payload.get("model") or "")
        if not model:
            return 400, _error_body("model is required", "invalid_request_error"), "application/json"
        try:
            routes = self.config.resolve(model)
        except (LookupError, ValueError) as exc:
            return 404, _error_body(str(exc), "model_not_found"), "application/json"

        stream = bool(payload.get("stream"))
        attempts: list[dict] = []
        last_status, last_body = 503, _error_body("no provider available", "router_error")

        for provider, upstream_model in routes:
            ready, reason = self.config.provider_ready(provider)
            if not ready:
                attempts.append({"route": f"{provider['id']}/{upstream_model}", "skipped": reason})
                continue
            remaining = self.cooldown_remaining(provider["id"], upstream_model)
            if remaining > 0:
                attempts.append(
                    {"route": f"{provider['id']}/{upstream_model}", "skipped": f"cooldown {remaining:.0f}s"}
                )
                continue

            upstream_payload = dict(payload)
            upstream_payload["model"] = upstream_model
            started = time.time()
            try:
                response = self._upstream_request(provider, upstream_payload)
            except urllib.error.HTTPError as exc:
                body = exc.read() if hasattr(exc, "read") else b""
                latency = int((time.time() - started) * 1000)
                if exc.code == 429:
                    retry_after = _parse_retry_after(exc.headers.get("Retry-After"))
                    self._start_cooldown(
                        provider["id"], upstream_model, retry_after or self.config.cooldown
                    )
                self.log_usage(
                    {"provider": provider["id"], "model": upstream_model,
                     "status": exc.code, "latency_ms": latency, "stream": stream}
                )
                attempts.append({"route": f"{provider['id']}/{upstream_model}", "status": exc.code})
                last_status, last_body = exc.code, body or _error_body(
                    f"upstream {provider['id']} returned {exc.code}", "upstream_error"
                )
                if exc.code == 413:
                    break
                continue
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                latency = int((time.time() - started) * 1000)
                self.log_usage(
                    {"provider": provider["id"], "model": upstream_model,
                     "status": "network_error", "latency_ms": latency, "stream": stream}
                )
                attempts.append({"route": f"{provider['id']}/{upstream_model}", "status": "network_error"})
                last_status, last_body = 502, _error_body(
                    f"cannot reach provider {provider['id']}: {exc.__class__.__name__}",
                    "upstream_error",
                )
                continue

            status = response.getcode()
            content_type = response.headers.get("Content-Type", "application/json")
            if stream and status == 200:
                def chunks(resp=response):
                    try:
                        while True:
                            chunk = resp.read(8192)
                            if not chunk:
                                break
                            yield chunk
                    finally:
                        resp.close()

                send_stream(status, content_type, chunks())
                latency = int((time.time() - started) * 1000)
                self.log_usage(
                    {"provider": provider["id"], "model": upstream_model,
                     "status": status, "latency_ms": latency, "stream": True}
                )
                return 200, b"", ""

            body = response.read()
            response.close()
            latency = int((time.time() - started) * 1000)
            usage = {}
            try:
                usage = json.loads(body).get("usage") or {}
            except (json.JSONDecodeError, AttributeError):
                pass
            self.log_usage(
                {"provider": provider["id"], "model": upstream_model, "status": status,
                 "latency_ms": latency, "stream": stream,
                 "prompt_tokens": usage.get("prompt_tokens"),
                 "completion_tokens": usage.get("completion_tokens")}
            )
            if 200 <= status < 300:
                return status, body, content_type
            attempts.append({"route": f"{provider['id']}/{upstream_model}", "status": status})
            last_status, last_body = status, body
            if status == 413:
                break

        if attempts and all("skipped" in a for a in attempts):
            detail = "; ".join(f"{a['route']}: {a['skipped']}" for a in attempts)
            return 503, _error_body(f"no provider ready ({detail})", "router_error"), "application/json"
        return last_status, last_body, "application/json"


def _error_body(message: str, code: str) -> bytes:
    return json.dumps(
        {"error": {"message": message, "type": code, "code": code}}
    ).encode("utf-8")


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Safe Router</title>
<style>
  body{margin:0;font-family:system-ui,sans-serif;background:#0b0b14;color:#f2f2ff}
  main{max-width:980px;margin:0 auto;padding:28px 20px 60px}
  h1{font-size:42px;margin:0 0 6px;background:linear-gradient(90deg,#b18cff,#5ec8ff);
     -webkit-background-clip:text;background-clip:text;color:transparent}
  .sub{font-size:18px;color:#b9b9d6;margin-bottom:24px}
  .card{background:#16162a;border:1px solid #2c2c52;border-radius:16px;
        padding:20px 22px;margin:16px 0}
  h2{font-size:24px;margin:0 0 12px}
  table{width:100%;border-collapse:collapse;font-size:17px}
  td,th{padding:9px 8px;border-bottom:1px solid #2c2c52;text-align:left}
  .ok{color:#5eeaa0;font-weight:700}.ng{color:#ff8f8f;font-weight:700}
  input{font-size:17px;padding:10px 12px;border-radius:10px;border:1px solid #3a3a6e;
        background:#0e0e20;color:#fff;width:min(520px,90%)}
  button{font-size:17px;padding:10px 20px;border-radius:10px;border:0;cursor:pointer;
         background:linear-gradient(90deg,#7b4dff,#2f9dff);color:#fff;font-weight:700}
  code{background:#0e0e20;padding:2px 7px;border-radius:6px;font-size:16px}
  .muted{color:#9a9ac0;font-size:15px}
</style></head><body><main>
<h1>Safe Router</h1>
<div class="sub">127.0.0.1専用・公式APIキー方式のみ・テレメトリなし</div>
<div class="card"><h2>ローカルトークン</h2>
<input id="token" type="password" placeholder="sr-... を貼り付け">
<button onclick="save()">接続</button>
<div class="muted">トークンはこのブラウザのタブ内だけに保存されます。表示は
<code>python router.py token</code></div></div>
<div class="card"><h2>プロバイダー</h2><div id="providers">未接続</div></div>
<div class="card"><h2>コンボ（フォールバック順）</h2><div id="combos">-</div></div>
<div class="card"><h2>使用状況（メタデータのみ）</h2><div id="usage">-</div></div>
<div class="card"><h2>プラン</h2><div id="plan">-</div>
<p><input id="license" placeholder="Proライセンスキーを貼り付け">
<button onclick="activate()">有効化</button></p>
<div class="muted">Pro特典：使用状況CSVエクスポート、プロバイダーヘルスチェック、優先サポート。
価格：ローンチ $19（先着50本）→ 通常 $29、買い切り・PayPal払い。
購入・導入サポートは <a href="https://coconala.com/users/6422582" style="color:#5ec8ff">ぬるっと経営室（ココナラ）</a> へ。</div></div>
<script>
const $=id=>document.getElementById(id);
$('token').value=sessionStorage.getItem('sr-token')||'';
async function save(){sessionStorage.setItem('sr-token',$('token').value.trim());load();}
async function load(){
  const t=sessionStorage.getItem('sr-token'); if(!t) return;
  const r=await fetch('/api/status',{headers:{Authorization:'Bearer '+t}});
  if(!r.ok){$('providers').textContent='認証エラー ('+r.status+')';return;}
  const d=await r.json();
  $('providers').innerHTML='<table><tr><th>名前</th><th>状態</th><th>モデル</th></tr>'+
    d.providers.map(p=>'<tr><td>'+p.name+' <code>'+p.id+'</code></td><td class="'+
      (p.ready?'ok':'ng')+'">'+p.reason+'</td><td>'+(p.models.join(', ')||'(任意)')+
      '</td></tr>').join('')+'</table>';
  $('combos').innerHTML=Object.entries(d.combos).map(([k,v])=>
    '<p><code>'+k+'</code> → '+v.join(' → ')+'</p>').join('')||'-';
  $('usage').textContent='合計 '+d.usage.total+' 件 / プロバイダー別 '+
    JSON.stringify(d.usage.by_provider)+' / ステータス別 '+JSON.stringify(d.usage.by_status);
  $('plan').textContent=d.license.plan==='pro'
    ? 'Pro'+(d.license.name?'（'+d.license.name+'）':'') : 'Free';
}
async function activate(){
  const t=sessionStorage.getItem('sr-token'); if(!t) return;
  const r=await fetch('/api/license',{method:'POST',
    headers:{Authorization:'Bearer '+t,'Content-Type':'application/json'},
    body:JSON.stringify({key:$('license').value.trim()})});
  alert(r.ok?'Proを有効化しました':'ライセンスキーが無効です');
  load();
}
load();
</script></main></body></html>
"""


def make_handler(router: Router, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"SafeRouter/{VERSION}"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # keep console quiet, no content logs
            pass

        # -- helpers ------------------------------------------------------
        def _send(self, status: int, body: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(self, status: int, obj: dict):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

        def _authorized(self) -> bool:
            header = self.headers.get("Authorization", "")
            presented = header[7:].strip() if header.startswith("Bearer ") else ""
            return bool(presented) and hmac.compare_digest(presented, token)

        def _require_auth(self) -> bool:
            if self._authorized():
                return True
            self._send_json(401, {"error": {"message": "missing or invalid local token",
                                             "type": "authentication_error",
                                             "code": "invalid_api_key"}})
            return False

        # -- routes -------------------------------------------------------
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/healthz":
                return self._send_json(200, {"ok": True, "version": VERSION})
            if path in ("/", "/dashboard"):
                return self._send(200, DASHBOARD_HTML.encode(), "text/html; charset=utf-8")
            if path == "/v1/models":
                if not self._require_auth():
                    return
                data = []
                for name in router.config.combos:
                    data.append({"id": name, "object": "model", "owned_by": "safe-router-combo"})
                for provider in router.config.providers.values():
                    for model in provider["models"]:
                        data.append({"id": f"{provider['id']}/{model}",
                                     "object": "model", "owned_by": provider["id"]})
                return self._send_json(200, {"object": "list", "data": data})
            if path == "/api/status":
                if not self._require_auth():
                    return
                providers = []
                for provider in router.config.providers.values():
                    ready, reason = router.config.provider_ready(provider)
                    providers.append({
                        "id": provider["id"], "name": provider["name"],
                        "ready": ready, "reason": reason,
                        "models": provider["models"],
                        "api_key_env": provider["api_key_env"],
                    })
                return self._send_json(200, {
                    "version": VERSION, "providers": providers,
                    "combos": router.config.combos,
                    "usage": router.usage_summary(),
                    "license": router.license.info(),
                })
            if path == "/api/license":
                if not self._require_auth():
                    return
                return self._send_json(200, router.license.info())
            if path in ("/api/pro/export.csv", "/api/pro/health"):
                if not self._require_auth():
                    return
                if not router.license.is_pro:
                    return self._send_json(402, {"error": {
                        "message": "this feature requires a Pro license",
                        "code": "pro_required", "support_url": SUPPORT_URL}})
                if path == "/api/pro/export.csv":
                    return self._send(200, router.export_usage_csv(),
                                      "text/csv; charset=utf-8")
                return self._send_json(200, {"providers": router.health_check()})
            return self._send_json(404, {"error": {"message": "not found", "code": "not_found"}})

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/license":
                if not self._require_auth():
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 65536:
                    return self._send_json(400, {"error": {"message": "invalid body",
                                                            "code": "invalid_request_error"}})
                try:
                    key_text = str(json.loads(self.rfile.read(length)).get("key") or "")
                except (json.JSONDecodeError, AttributeError):
                    return self._send_json(400, {"error": {"message": "invalid JSON",
                                                            "code": "invalid_request_error"}})
                if router.license.activate(key_text):
                    return self._send_json(200, router.license.info())
                return self._send_json(400, {"error": {"message": "invalid or expired license key",
                                                        "code": "invalid_license"}})
            if path != "/v1/chat/completions":
                return self._send_json(404, {"error": {"message": "not found", "code": "not_found"}})
            if not self._require_auth():
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                return self._send_json(413, {"error": {"message": "invalid body size",
                                                        "code": "payload_too_large"}})
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                return self._send_json(400, {"error": {"message": "invalid JSON",
                                                        "code": "invalid_request_error"}})

            streamed = {"sent": False}

            def send_stream(status, content_type, chunks):
                streamed["sent"] = True
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                try:
                    for chunk in chunks:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            status, body, content_type = router.chat(payload, send_stream)
            if not streamed["sent"]:
                self._send(status, body, content_type)

    return Handler


def serve(config_path: Path, data_dir: Path, port: int) -> int:
    config = load_config(config_path)
    token = get_or_create_token(data_dir)
    router = Router(config, data_dir)
    server = ThreadingHTTPServer((HOST, port), make_handler(router, token))
    print(f"[safe-router] v{VERSION} listening on http://{HOST}:{port} (loopback only)")
    print(f"[safe-router] dashboard: http://{HOST}:{port}/dashboard")
    print(f"[safe-router] OpenAI-compatible base URL: http://{HOST}:{port}/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[safe-router] stopped")
    return 0


def main(argv=None) -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Safe Router (local-only AI router)")
    parser.add_argument("command", nargs="?", default="serve",
                        choices=["serve", "token", "check", "init"])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--config", type=Path, default=here / "config.json")
    parser.add_argument("--data-dir", type=Path, default=here / "data")
    args = parser.parse_args(argv)

    if args.command == "init":
        if args.config.exists():
            print(f"config already exists: {args.config}")
            return 1
        args.config.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {args.config}")
        return 0
    if args.command == "token":
        print(get_or_create_token(args.data_dir))
        return 0
    if args.command == "check":
        config = load_config(args.config)
        print(f"config: {args.config} ({'exists' if args.config.exists() else 'built-in defaults'})")
        for provider in config.providers.values():
            ready, reason = config.provider_ready(provider)
            print(f"  {'OK ' if ready else 'NG '} {provider['id']:<12} {reason}")
        for name, routes in config.combos.items():
            print(f"  combo {name}: {' -> '.join(routes)}")
        return 0
    return serve(args.config, args.data_dir, args.port)


if __name__ == "__main__":
    sys.exit(main())
