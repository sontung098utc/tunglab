#!/usr/bin/env python3
"""
Gate 2 — End-to-End CPU Video Render Smoke Test for GUSTONN AI (tunglab).
Tests GET /health, POST /render-short with the 3-scene Vietnamese payload,
verifies the generated MP4 with ffprobe (1080x1920, h264, video+audio, >50KB),
verifies GET /media/{filename} & path traversal protection, and reports CPU render time.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PAYLOAD = {
    "record_id": "test_day01",
    "tts_provider": "edge",
    "voice": "vi-VN-NamMinhNeural",
    "image_provider": "pillow",
    "script": {
        "title": "AI Agent tự làm việc thay bạn 24/7",
        "hook_3s": "90% người dùng AI vẫn đang gõ prompt thủ công mỗi ngày!",
        "total_duration_s": 18,
        "music_mood": "futuristic_upbeat",
        "scenes": [
            {
                "scene_id": 1,
                "duration_s": 6,
                "narration": "Chín mươi phần trăm người dùng AI vẫn đang làm việc thủ công mỗi ngày.",
                "on_screen_text": "90% DÙNG AI THỦ CÔNG",
                "visual_prompt": "Futuristic clean dark tech 5.0 interface glowing cyan neon",
            },
            {
                "scene_id": 2,
                "duration_s": 6,
                "narration": "Với hệ thống n8n và AI Agent, bạn có thể tự động hóa toàn bộ quy trình bán hàng.",
                "on_screen_text": "TỰ ĐỘNG HÓA 24/7 VỚI N8N",
                "visual_prompt": "Automated workflow nodes glowing purple and cyan dark background",
            },
            {
                "scene_id": 3,
                "duration_s": 6,
                "narration": "Theo dõi GUSTONN AI và comment AUTO để nhận trọn bộ công cụ miễn phí.",
                "on_screen_text": "COMMENT AUTO NHẬN BỘ KIT",
                "visual_prompt": "Clean futuristic call to action screen with tech grid",
            },
        ],
        "cta_end": "Theo dõi GUSTONN AI ngay hôm nay!",
    },
}


def ffprobe_inspect(video_path: Path) -> dict:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(proc.stdout)


def try_http_client(base_url: str):
    import httpx
    try:
        r = httpx.get(f"{base_url}/health", timeout=3.0)
        if r.status_code == 200:
            return base_url
    except Exception:
        pass
    return None


def main() -> int:
    print("============================================================")
    print(" GUSTONN AI (tunglab) — Gate 2 CPU Render Smoke Test")
    print("============================================================")

    base_url = os.getenv("MEDIA_WORKER_URL", "http://127.0.0.1:8000").rstrip("/")
    live_url = None
    try:
        live_url = try_http_client(base_url)
    except ImportError:
        pass

    if live_url:
        import httpx
        print(f"[MODE] Live HTTP container at {live_url}")
        health_resp = httpx.get(f"{live_url}/health", timeout=10.0)
        assert health_resp.status_code == 200, f"/health failed: {health_resp.text}"
        health_data = health_resp.json()
        print(f"[HEALTH] {json.dumps(health_data, ensure_ascii=False)}")

        t0 = time.perf_counter()
        render_resp = httpx.post(f"{live_url}/render-short", json=PAYLOAD, timeout=300.0)
        wall_s = round(time.perf_counter() - t0, 2)
        assert render_resp.status_code == 200, f"/render-short failed: {render_resp.text}"
        render_data = render_resp.json()

        media_resp = httpx.get(f"{live_url}/media/test_day01.mp4", timeout=30.0)
        assert media_resp.status_code == 200, f"/media/test_day01.mp4 failed: {media_resp.status_code}"
        traversal_resp = httpx.get(f"{live_url}/media/..%2Fapp.py", timeout=10.0)
        assert traversal_resp.status_code in (400, 404), f"Path traversal not blocked: {traversal_resp.status_code}"

        local_out = ROOT / "data" / "media" / "output" / "test_day01.mp4"
        if not local_out.is_file():
            local_out.parent.mkdir(parents=True, exist_ok=True)
            local_out.write_bytes(media_resp.content)
        output_path = local_out
    else:
        print("[MODE] Local FastAPI TestClient (Docker daemon not active/reachable on :8000)")
        local_media_dir = ROOT / "data" / "media"
        os.environ["MEDIA_DATA_DIR"] = str(local_media_dir)
        os.environ["MAX_CONCURRENT_RENDERS"] = "1"
        os.environ["FFMPEG_THREADS"] = "2"

        sys.path.insert(0, str(ROOT / "media_worker"))
        from fastapi.testclient import TestClient
        import app as mw_app

        client = TestClient(mw_app.app)
        health_resp = client.get("/health")
        assert health_resp.status_code == 200, f"/health failed: {health_resp.text}"
        health_data = health_resp.json()
        print(f"[HEALTH] {json.dumps(health_data, ensure_ascii=False)}")

        t0 = time.perf_counter()
        render_resp = client.post("/render-short", json=PAYLOAD)
        wall_s = round(time.perf_counter() - t0, 2)
        assert render_resp.status_code == 200, f"/render-short failed: {render_resp.text}"
        render_data = render_resp.json()

        media_resp = client.get("/media/test_day01.mp4")
        assert media_resp.status_code == 200, f"/media/test_day01.mp4 failed: {media_resp.status_code}"
        traversal_resp = client.get("/media/..%2Fapp.py")
        assert traversal_resp.status_code in (400, 404), f"Path traversal not blocked: {traversal_resp.status_code}"

        output_path = Path(render_data["output_path"])

    print(f"[RENDER RESPONSE] {json.dumps(render_data, ensure_ascii=False)}")
    assert output_path.is_file(), f"Output MP4 missing: {output_path}"

    tts_providers_used = render_data.get("tts_providers_used")
    assert isinstance(tts_providers_used, list) and len(tts_providers_used) == 3, (
        f"Expected 3 tts_providers_used entries, got: {tts_providers_used}"
    )
    silent_scenes = [p for p in tts_providers_used if "silent" in str(p).lower()]
    assert len(silent_scenes) == 0, f"Silent fallback is forbidden in production! Got: {tts_providers_used}"
    assert "tts_elapsed_s" in render_data and "ffmpeg_elapsed_s" in render_data, (
        "Response missing tts_elapsed_s / ffmpeg_elapsed_s timing fields"
    )

    size_bytes = output_path.stat().st_size
    assert size_bytes > 51200, f"Output MP4 too small: {size_bytes} bytes (expected > 50KB)"

    probe = ffprobe_inspect(output_path)
    streams = probe.get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]

    assert len(v_streams) >= 1, "Missing video stream"
    assert len(a_streams) >= 1, "Missing audio stream"

    vs = v_streams[0]
    width = int(vs.get("width", 0))
    height = int(vs.get("height", 0))
    v_codec = vs.get("codec_name", "")
    pix_fmt = vs.get("pix_fmt", "")
    duration_s = float(probe.get("format", {}).get("duration", 0))

    assert width == 1080 and height == 1920, f"Unexpected resolution: {width}x{height}"
    assert v_codec == "h264", f"Unexpected video codec: {v_codec}"
    assert pix_fmt == "yuv420p", f"Unexpected pixel format: {pix_fmt}"
    assert duration_s >= 5.0, f"Unexpected duration: {duration_s}s"

    print("\n--- MP4 VERIFICATION SUMMARY ---")
    print(f"  File Path         : {output_path}")
    print(f"  File Size         : {size_bytes:,} bytes ({size_bytes / 1024:.1f} KB)")
    print(f"  Resolution        : {width}x{height}")
    print(f"  Video Codec       : {v_codec} ({pix_fmt})")
    print(f"  Audio Codec       : {a_streams[0].get('codec_name')} ({a_streams[0].get('sample_rate')} Hz)")
    print(f"  Duration          : {duration_s:.2f} s")
    print(f"  TTS Providers Used: {tts_providers_used} (0 silent_fallback)")
    print(f"  TTS Elapsed       : {render_data['tts_elapsed_s']:.2f} s")
    print(f"  FFmpeg Elapsed    : {render_data['ffmpeg_elapsed_s']:.2f} s")
    print(f"  Total Wall Time   : {wall_s:.2f} s")
    print("  Path Traversal    : BLOCKED")
    print("\n============================================================")
    print(" GATE 2 RESULT: PASS")
    print("============================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
