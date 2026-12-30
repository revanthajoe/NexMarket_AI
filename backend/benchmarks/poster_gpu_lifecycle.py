"""Run two real poster lifecycles against an isolated Docker backend."""

import json
import os
import resource
import time
from pathlib import Path
from urllib.parse import urlsplit

import torch
from fastapi.testclient import TestClient

from ai.model_manager import ModelManager
from app.main import app


KEY = os.environ["APP_API_KEY"]
HEADERS = {"X-App-Api-Key": KEY}
MANAGER = ModelManager.get()


def request(client, path, payload=None):
    started = time.monotonic()
    torch.cuda.reset_peak_memory_stats()
    result = client.post(f"/api/v1/{path}", json=payload, headers=HEADERS)
    result.raise_for_status()
    print(json.dumps({
        "stage": path, "seconds": round(time.monotonic() - started, 1),
        "torch_peak_reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20),
        "process_peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        **MANAGER.status(),
    }), flush=True)
    return result.json()


def main():
    assert torch.cuda.is_available()
    print(torch.cuda.get_device_name(), flush=True)
    with TestClient(app) as client:
        campaign = request(client, "campaigns", {
            "name": "Docker poster check", "product_name": "Orchard desk lamp",
            "description": "A compact copper lamp on a walnut home office desk.",
            "offer": "Save 20% this week", "target_audience": "Home office workers",
            "campaign_goal": "product launch", "preferred_platform": "telegram",
        })["id"]
        for cycle in range(2):
            copy = request(client, "adcopy/generate", {"campaign_id": campaign, "platforms": ["telegram"]})[0]
            assert not copy["fallback"] and MANAGER.status()["active_model"] == "qwen_llm", copy
            poster = request(client, "posters/generate", {
                "campaign_id": campaign, "visual_source": "generate", "seed": 42 + cycle,
                "format": "square", "language": "en",
            })[0]
            assert MANAGER.status()["active_model"] == "sdxl", poster
            public_path = urlsplit(poster["image_url"]).path
            private_path = f"/api/v1/poster-media/{Path(public_path).name}"
            assert client.get(public_path).status_code == 404
            assert client.get(private_path).status_code == 401
            assert client.get(private_path, headers=HEADERS).content.startswith(b"\x89PNG")
            score = request(client, f"posters/{poster['id']}/evaluate")
            assert not score["is_fallback"] and MANAGER.status()["active_model"] == "qwen_vl", score
            revised = request(client, f"posters/{poster['id']}/regenerate", {"headline": "Light up your desk"})
            posted = request(client, "posting/publish", {
                "campaign_id": campaign, "poster_id": revised["id"], "ad_copy_id": copy["id"], "platform": "telegram",
            })
            for _ in range(30):
                result = client.get(f"/api/v1/posting/{posted['id']}", headers=HEADERS)
                result.raise_for_status()
                posted = result.json()
                if posted["status"] in {"posted", "failed"}:
                    break
                time.sleep(0.2)
            assert posted["is_mock"] and posted["status"] == "posted", posted
            active = MANAGER.status()["active_model"]
            if active:
                client.portal.call(MANAGER.discard, active)
            status = MANAGER.status()
            print(json.dumps({"cycle": cycle + 1, "stage": "unloaded", **status}), flush=True)
            assert not status["loaded_services"], status


if __name__ == "__main__":
    main()
