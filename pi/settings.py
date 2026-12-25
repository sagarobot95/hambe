#!/usr/bin/env python3
"""Write Pi's models.json and settings.json: only the local model. usage: settings.py <dir> [extra settings as JSON]"""
import json, os, sys
from pathlib import Path
out, ctx, most = Path(sys.argv[1]), int(os.environ["CTX"]), int(os.environ["OUT_TOKENS"])
model = os.environ["MODEL_ID"]
(out / "models.json").write_text(json.dumps({"providers": {"colibri": {
    "baseUrl": os.environ.get("HAMBE_MODEL_URL", "http://127.0.0.1:8000/v1"), "api": "openai-completions", "apiKey": "local",
    "compat": {"supportsDeveloperRole": False, "supportsReasoningEffort": False, "supportsStore": False,
               "maxTokensField": "max_tokens", "thinkingFormat": "qwen"},
    "models": [{"id": model, "name": "Qwen4 (this laptop)", "reasoning": True, "input": ["text"],
                "contextWindow": ctx, "maxTokens": most,
                "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}}]}}}, indent=1))
(out / "settings.json").write_text(json.dumps({
    "defaultProvider": "colibri", "defaultModel": model, "defaultThinkingLevel": "medium",
    "enabledModels": [f"colibri/{model}"], "cacheWarming": "off", "quietStartup": "header", "enableAnalytics": False,
    "defaultProjectTrust": "never", "compaction": {"reserveTokens": most, "keepRecentTokens": 12000},
    **(json.loads(sys.argv[2]) if len(sys.argv) > 2 else {})}, indent=1))
