#!/usr/bin/python3 -I
"""Start the pinned transport with only the configured gateway credentials."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

SCHEMA = "https://raw.githubusercontent.com/maximhq/bifrost/d979e72f205e5ae445002af5cd60d37ee09d22da/transports/config.schema.json"
ARTIFACT_DIR = Path(__file__).resolve().parent
BASE = {
    "$schema": SCHEMA,
    "source_of_truth": "config.json",
    "config_store": {"enabled": False},
    "logs_store": {"enabled": False},
    "client": {
        "allow_direct_keys": False,
        "header_filter_config": {"allowlist": ["user-agent"]},
    },
    "framework": {
        "pricing": {
            "mcp_library_sync_interval": 0,
            "live_models_sync_interval": 0,
            "pricing_url": (ARTIFACT_DIR / "pricing.json").as_uri(),
            "model_parameters_url": (ARTIFACT_DIR / "model-parameters.json").as_uri(),
        }
    },
}
OLLAMA = {
    "name": "ollama",
    "weight": 1,
    "ollama_key_config": {"url": "http://127.0.0.1:11434"},
}
KEYS = {"openai": "BIFROST_OPENAI_API_KEY", "anthropic": "BIFROST_ANTHROPIC_API_KEY"}


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate config field")
    return obj


def check_config(path, *, launch):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular config.json")
    doc = json.loads(path.read_text(), object_pairs_hook=unique_fields)
    if not isinstance(doc, dict):
        raise ValueError("expected a config object")
    providers = doc.pop("providers", None)
    if doc != BASE or not isinstance(providers, dict) or not providers:
        raise ValueError("invalid gateway config or empty provider list")
    env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"}
    for name, provider in providers.items():
        if name in KEYS:
            ref = KEYS[name]
            key = {"name": name, "weight": 1, "value": f"env.{ref}"}
            if launch:
                value = os.environ.get(ref, "")
                prefix = "sk-ant-api" if name == "anthropic" else "sk-"
                if not value.startswith(prefix) or value.startswith("sk-ant-oat"):
                    raise ValueError(f"{ref} requires a dedicated pay-as-you-go API key")
                env[ref] = value
        elif name == "ollama":
            key = OLLAMA
        elif name == "vllm":
            model = provider["keys"][0]["vllm_key_config"]["model_name"]
            if not isinstance(model, str) or not re.fullmatch(r"[\w./-]+", model):
                raise ValueError("invalid vLLM model name")
            key = {
                "name": "vllm",
                "weight": 1,
                "vllm_key_config": {"url": "http://127.0.0.1:8000", "model_name": model},
            }
        else:
            raise ValueError("unapproved gateway provider")
        if provider != {"keys": [key]}:
            raise ValueError("unexpected route, credential reference, or provider option")
    return env


def main():
    config = Path.home() / ".config/bifrost/config.json"
    if sys.argv[1:] == ["--configure"]:
        if not config.exists() and not config.is_symlink():
            with config.open("x") as out:
                json.dump({**BASE, "providers": {"ollama": {"keys": [OLLAMA]}}}, out, indent=2)
                out.write("\n")
        check_config(config, launch=False)
        return
    transport = Path(__file__).parent / "bifrost-http"
    env = check_config(config, launch=True)
    expected = transport.with_suffix(".sha256").read_text().strip()
    digest = hashlib.sha256()
    with transport.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError("Bifrost transport SHA-256 mismatch")
    os.execve(transport, [str(transport), *sys.argv[1:]], env)  # noqa: S606


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        sys.exit(f"Bifrost startup refused ({exc})")
