import asyncio
import logging
import os
import platform
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    from gtts import gTTS
except ImportError:
    gTTS = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gustonn.media_worker")

# ------------------------------------------------------------------------------
# Configuration (CPU-only VPS safe defaults)
# ------------------------------------------------------------------------------
MAX_CONCURRENT_RENDERS = max(1, int(os.getenv("MAX_CONCURRENT_RENDERS", "1")))
FFMPEG_THREADS = max(1, int(os.getenv("FFMPEG_THREADS", "2")))
MEDIA_DATA_DIR = Path(os.getenv("MEDIA_DATA_DIR", "/data/media"))
MEDIA_PUBLIC_BASE_URL = os.getenv("MEDIA_PUBLIC_BASE_URL", "http://media-worker:8000").rstrip("/")
DEFAULT_TTS_PROVIDER = os.getenv("DEFAULT_TTS_PROVIDER", "edge")
DEFAULT_VOICE = os.getenv("DEFAULT_VOICE", "vi-VN-NamMinhNeural")
DEFAULT_IMAGE_PROVIDER = os.getenv("DEFAULT_IMAGE_PROVIDER", "pillow")

OUTPUT_DIR = MEDIA_DATA_DIR / "output"
MUSIC_DIR = MEDIA_DATA_DIR / "music"
TMP_DIR = MEDIA_DATA_DIR / "tmp"

VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
VIDEO_FPS = 25

EDGE_TTS_BACKOFFS = (1.5, 3.0, 5.0)
INTER_SCENE_TTS_DELAY_S = 1.0

render_semaphore = asyncio.Semaphore(MAX_CONCURRENT_RENDERS)

app = FastAPI(
    title="GUSTONN AI Media Worker",
    description="CPU-only 9:16 Vietnamese short-form video renderer for GUSTONN AI",
    version="1.1.0",
)


# ------------------------------------------------------------------------------
# Pydantic Schemas (supports both nested `script` and flat top-level payloads)
# ------------------------------------------------------------------------------
class SceneItem(BaseModel):
    scene_id: int = 1
    duration_s: float = Field(default=5.0, ge=1.0, le=60.0)
    narration: str = ""
    on_screen_text: str = ""
    visual_prompt: str = ""


class ScriptPayload(BaseModel):
    title: str = "GUSTONN AI — Công nghệ 5.0"
    hook_3s: str = ""
    total_duration_s: Optional[float] = None
    music_mood: str = "futuristic_upbeat"
    scenes: List[SceneItem] = Field(default_factory=list)
    cta_end: str = "Theo dõi GUSTONN AI ngay hôm nay!"


class RenderShortRequest(BaseModel):
    record_id: str = Field(..., min_length=1, max_length=128)
    tts_provider: Optional[str] = None
    voice: Optional[str] = None
    image_provider: Optional[str] = None
    allow_silent_fallback: bool = False
    # Nested format
    script: Optional[ScriptPayload] = None
    # Flat format fallback (direct short_script_json keys at top-level)
    title: Optional[str] = None
    hook_3s: Optional[str] = None
    total_duration_s: Optional[float] = None
    music_mood: Optional[str] = None
    scenes: Optional[List[SceneItem]] = None
    cta_end: Optional[str] = None

    def resolve_script(self) -> ScriptPayload:
        if self.script is not None and self.script.scenes:
            return self.script
        if self.scenes:
            return ScriptPayload(
                title=self.title or "GUSTONN AI — Công nghệ 5.0",
                hook_3s=self.hook_3s or "",
                total_duration_s=self.total_duration_s,
                music_mood=self.music_mood or "futuristic_upbeat",
                scenes=self.scenes,
                cta_end=self.cta_end or "Theo dõi GUSTONN AI ngay hôm nay!",
            )
        raise ValueError("Payload must include non-empty 'script.scenes' or top-level 'scenes'.")


# ------------------------------------------------------------------------------
# Utilities
# ------------------------------------------------------------------------------
def ensure_dirs() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)


def sanitize_record_id(record_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", record_id.strip())
    if not cleaned:
        raise ValueError("Invalid record_id")
    return cleaned[:100]


def get_ffmpeg_version() -> str:
    try:
        proc = subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        first_line = proc.stdout.splitlines()[0] if proc.stdout else "unknown"
        return first_line.strip()
    except Exception as exc:
        return f"unavailable ({exc})"


def run_subprocess(cmd: List[str], timeout: int = 300) -> subprocess.CompletedProcess:
    logger.debug("Running command: %s", " ".join(cmd))
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        logger.error("Command failed (%s): %s", proc.returncode, proc.stderr[-1000:])
        raise RuntimeError(f"FFmpeg/command failed: {proc.stderr[-500:]}")
    return proc


def probe_duration(media_path: Path, fallback: float = 5.0) -> float:
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        val = float(proc.stdout.strip())
        if val > 0.1:
            return val
    except Exception as exc:
        logger.warning("ffprobe failed for %s: %s (using fallback %.2fs)", media_path, exc, fallback)
    return max(1.5, float(fallback))


def find_vietnamese_font(bold: bool = True) -> Optional[str]:
    if platform.system().lower() == "windows":
        candidates = (
            [
                "C:/Windows/Fonts/arialbd.ttf",
                "C:/Windows/Fonts/segoeuib.ttf",
                "C:/Windows/Fonts/tahomabd.ttf",
                "C:/Windows/Fonts/arial.ttf",
            ]
            if bold
            else [
                "C:/Windows/Fonts/arial.ttf",
                "C:/Windows/Fonts/segoeui.ttf",
                "C:/Windows/Fonts/tahoma.ttf",
            ]
        )
    else:
        candidates = (
            [
                "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/opentype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ]
            if bold
            else [
                "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ]
        )
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    font_path = find_vietnamese_font(bold=bold)
    if font_path:
        return ImageFont.truetype(font_path, size=size)
    return ImageFont.load_default()


def ass_font_name() -> str:
    if platform.system().lower() == "windows":
        return "Arial"
    if os.path.exists("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"):
        return "Noto Sans"
    return "DejaVu Sans"


def escape_ffmpeg_filter_path(path: Path) -> str:
    posix = path.resolve().as_posix()
    posix = posix.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return posix


def format_ass_time(seconds: float) -> str:
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def escape_ass_text(text: str) -> str:
    cleaned = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    cleaned = cleaned.replace("\r\n", "\\N").replace("\n", "\\N")
    return cleaned.strip()


# ------------------------------------------------------------------------------
# TTS Generation with Failover Chain: edge (3 retries) -> openai (tts-1) -> gtts
# Never outputs silent video unless allow_silent_fallback=True
# ------------------------------------------------------------------------------
def generate_silent_audio(output_path: Path, duration_s: float) -> None:
    dur = max(1.5, float(duration_s))
    run_subprocess(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-t",
            f"{dur:.2f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(output_path),
        ]
    )


async def _try_edge_tts(narration: str, output_path: Path, voice: str) -> Tuple[bool, str]:
    if edge_tts is None:
        return False, "edge-tts package not installed"
    selected_voice = voice or DEFAULT_VOICE
    last_err = "unknown error"
    for attempt, backoff_s in enumerate(EDGE_TTS_BACKOFFS, start=1):
        try:
            if output_path.exists():
                output_path.unlink(missing_ok=True)
            communicate = edge_tts.Communicate(text=narration, voice=selected_voice)
            await asyncio.wait_for(communicate.save(str(output_path)), timeout=30.0)
            if output_path.exists() and output_path.stat().st_size > 512:
                return True, f"edge:{selected_voice}"
            last_err = "empty audio file from edge-tts"
        except Exception as exc:
            last_err = str(exc)
            logger.warning(
                "edge-tts attempt %d/%d failed: %s (retrying in %.1fs)",
                attempt,
                len(EDGE_TTS_BACKOFFS),
                last_err,
                backoff_s,
            )
            await asyncio.sleep(backoff_s)
    return False, f"edge-tts failed after {len(EDGE_TTS_BACKOFFS)} attempts: {last_err}"


async def _try_openai_tts(narration: str, output_path: Path, voice: str) -> Tuple[bool, str]:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return False, "OPENAI_API_KEY not configured"
    openai_voice = voice if voice in {"alloy", "echo", "fable", "onyx", "nova", "shimmer"} else "alloy"
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/audio/speech",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": "tts-1",
                    "voice": openai_voice,
                    "input": narration,
                },
            )
            resp.raise_for_status()
            output_path.write_bytes(resp.content)
            if output_path.exists() and output_path.stat().st_size > 512:
                return True, f"openai:tts-1:{openai_voice}"
            return False, "empty audio from OpenAI TTS"
    except Exception as exc:
        logger.warning("OpenAI TTS failover failed: %s", exc)
        return False, f"openai failed: {exc}"


async def _try_elevenlabs_tts(narration: str, output_path: Path, voice: str) -> Tuple[bool, str]:
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        return False, "ELEVENLABS_API_KEY not configured"
    voice_id = os.getenv("ELEVENLABS_VOICE_ID") or voice
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
                headers={
                    "xi-api-key": api_key,
                    "Accept": "audio/mpeg",
                    "Content-Type": "application/json",
                },
                json={
                    "text": narration,
                    "model_id": "eleven_multilingual_v2",
                },
            )
            resp.raise_for_status()
            output_path.write_bytes(resp.content)
            if output_path.exists() and output_path.stat().st_size > 512:
                return True, f"elevenlabs:{voice_id}"
            return False, "empty audio from ElevenLabs"
    except Exception as exc:
        logger.warning("ElevenLabs TTS failed: %s", exc)
        return False, f"elevenlabs failed: {exc}"


def _run_gtts_sync(narration: str, output_path: Path) -> None:
    tts = gTTS(text=narration, lang="vi", slow=False)
    tts.save(str(output_path))


async def _try_gtts(narration: str, output_path: Path) -> Tuple[bool, str]:
    if gTTS is None:
        return False, "gTTS package not installed"
    try:
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        await asyncio.wait_for(asyncio.to_thread(_run_gtts_sync, narration, output_path), timeout=30.0)
        if output_path.exists() and output_path.stat().st_size > 512:
            return True, "gtts:vi"
        return False, "empty audio from gTTS"
    except Exception as exc:
        logger.warning("gTTS failover failed: %s", exc)
        return False, f"gtts failed: {exc}"


async def generate_tts_audio(
    text: str,
    output_path: Path,
    provider: str,
    voice: str,
    fallback_duration_s: float,
    allow_silent_fallback: bool = False,
) -> Tuple[bool, str]:
    narration = (text or "").strip()
    if not narration:
        if allow_silent_fallback:
            await asyncio.to_thread(generate_silent_audio, output_path, fallback_duration_s)
            return True, "silent_empty"
        return False, "empty narration text"

    provider_norm = (provider or DEFAULT_TTS_PROVIDER).lower().strip()
    if provider_norm == "openai":
        chain = ["openai", "edge", "gtts"]
    elif provider_norm == "elevenlabs":
        chain = ["elevenlabs", "edge", "openai", "gtts"]
    elif provider_norm == "gtts":
        chain = ["gtts", "edge", "openai"]
    else:
        chain = ["edge", "openai", "gtts"]

    errors: List[str] = []
    for step in chain:
        if step == "edge":
            ok, info = await _try_edge_tts(narration, output_path, voice)
        elif step == "openai":
            ok, info = await _try_openai_tts(narration, output_path, voice)
        elif step == "elevenlabs":
            ok, info = await _try_elevenlabs_tts(narration, output_path, voice)
        elif step == "gtts":
            ok, info = await _try_gtts(narration, output_path)
        else:
            continue

        if ok:
            return True, info
        errors.append(info)

    if allow_silent_fallback:
        await asyncio.to_thread(generate_silent_audio, output_path, fallback_duration_s)
        return True, "silent_fallback"

    return False, "; ".join(errors)


# ------------------------------------------------------------------------------
# Visual Generation (Pillow Tech Card default + optional Pexels / OpenAI Image)
# ------------------------------------------------------------------------------
def render_pillow_tech_card(
    output_path: Path,
    title: str,
    on_screen_text: str,
    scene_index: int,
    total_scenes: int,
    cta_footer: str = "",
    background_image: Optional[Image.Image] = None,
) -> None:
    bg_color = (11, 15, 25)  # #0B0F19
    cyan = (0, 229, 255)  # #00E5FF
    purple = (124, 58, 237)  # #7C3AED
    grid_color = (22, 33, 54)
    white = (245, 248, 255)
    muted = (156, 175, 205)

    if background_image is not None:
        img = background_image.convert("RGB").resize((VIDEO_WIDTH, VIDEO_HEIGHT), Image.Resampling.LANCZOS)
        overlay = Image.new("RGBA", (VIDEO_WIDTH, VIDEO_HEIGHT), (11, 15, 25, 175))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    else:
        img = Image.new("RGB", (VIDEO_WIDTH, VIDEO_HEIGHT), bg_color)

    draw = ImageDraw.Draw(img)

    for x in range(0, VIDEO_WIDTH, 90):
        draw.line([(x, 0), (x, VIDEO_HEIGHT)], fill=grid_color, width=1)
    for y in range(0, VIDEO_HEIGHT, 90):
        draw.line([(0, y), (VIDEO_WIDTH, y)], fill=grid_color, width=1)

    pad = 42
    draw.rounded_rectangle(
        [pad, pad, VIDEO_WIDTH - pad, VIDEO_HEIGHT - pad],
        radius=36,
        outline=cyan,
        width=4,
    )
    draw.rounded_rectangle(
        [pad + 14, pad + 14, VIDEO_WIDTH - pad - 14, VIDEO_HEIGHT - pad - 14],
        radius=28,
        outline=purple,
        width=2,
    )

    font_brand = load_font(44, bold=True)
    font_sub = load_font(28, bold=False)
    font_main = load_font(74, bold=True)
    font_title = load_font(36, bold=True)
    font_footer = load_font(30, bold=False)

    header_box = [110, 120, VIDEO_WIDTH - 110, 225]
    draw.rounded_rectangle(header_box, radius=24, fill=(16, 26, 46), outline=cyan, width=3)
    brand_text = "GUSTONN AI  •  CÔNG NGHỆ 5.0"
    b_box = draw.textbbox((0, 0), brand_text, font=font_brand)
    b_w = b_box[2] - b_box[0]
    b_h = b_box[3] - b_box[1]
    draw.text(
        ((VIDEO_WIDTH - b_w) / 2, 120 + (105 - b_h) / 2 - 4),
        brand_text,
        fill=cyan,
        font=font_brand,
    )

    pill_text = f"PHẦN {scene_index}/{total_scenes}"
    p_box = draw.textbbox((0, 0), pill_text, font=font_sub)
    p_w = p_box[2] - p_box[0]
    pill_x0 = (VIDEO_WIDTH - p_w) / 2 - 34
    pill_x1 = (VIDEO_WIDTH + p_w) / 2 + 34
    draw.rounded_rectangle([pill_x0, 260, pill_x1, 318], radius=20, fill=purple)
    draw.text(((VIDEO_WIDTH - p_w) / 2, 272), pill_text, fill=white, font=font_sub)

    wrapped_title = textwrap.wrap((title or "").strip(), width=34)[:2]
    y_cursor = 380
    for line in wrapped_title:
        tb = draw.textbbox((0, 0), line, font=font_title)
        lw = tb[2] - tb[0]
        draw.text(((VIDEO_WIDTH - lw) / 2, y_cursor), line, fill=muted, font=font_title)
        y_cursor += 50

    card_top = 560
    card_bottom = 1220
    draw.rounded_rectangle(
        [88, card_top, VIDEO_WIDTH - 88, card_bottom],
        radius=32,
        fill=(15, 23, 42),
        outline=cyan,
        width=3,
    )

    hero_text = (on_screen_text or title or "GUSTONN AI").strip()
    wrapped_hero = textwrap.wrap(hero_text, width=18)[:5]
    line_height = 96
    total_text_h = len(wrapped_hero) * line_height
    text_y = card_top + (card_bottom - card_top - total_text_h) / 2

    for line in wrapped_hero:
        lb = draw.textbbox((0, 0), line, font=font_main)
        lw = lb[2] - lb[0]
        draw.text(((VIDEO_WIDTH - lw) / 2 + 3, text_y + 3), line, fill=(0, 0, 0), font=font_main)
        draw.text(((VIDEO_WIDTH - lw) / 2, text_y), line, fill=white, font=font_main)
        text_y += line_height

    footer_text = (cta_footer or "gustonn.ai  •  AI Automation 5.0").strip()
    wrapped_footer = textwrap.wrap(footer_text, width=42)[:1]
    if wrapped_footer:
        fb = draw.textbbox((0, 0), wrapped_footer[0], font=font_footer)
        fw = fb[2] - fb[0]
        draw.text(((VIDEO_WIDTH - fw) / 2, 1300), wrapped_footer[0], fill=cyan, font=font_footer)

    img.save(output_path, format="PNG")


async def generate_scene_visual(
    output_path: Path,
    provider: str,
    visual_prompt: str,
    title: str,
    on_screen_text: str,
    scene_index: int,
    total_scenes: int,
    cta_footer: str,
) -> str:
    provider_norm = (provider or DEFAULT_IMAGE_PROVIDER).lower().strip()
    bg_img: Optional[Image.Image] = None
    used_provider = "pillow"

    if provider_norm == "pexels" and os.getenv("PEXELS_API_KEY") and visual_prompt:
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                res = await client.get(
                    "https://api.pexels.com/v1/search",
                    headers={"Authorization": os.getenv("PEXELS_API_KEY", "")},
                    params={"query": visual_prompt[:80], "orientation": "portrait", "per_page": 1},
                )
                res.raise_for_status()
                photos = res.json().get("photos", [])
                if photos:
                    img_url = photos[0]["src"].get("large2x") or photos[0]["src"].get("portrait")
                    if img_url:
                        img_resp = await client.get(img_url)
                        img_resp.raise_for_status()
                        from io import BytesIO
                        bg_img = Image.open(BytesIO(img_resp.content))
                        used_provider = "pexels+pillow_overlay"
        except Exception as exc:
            logger.warning("Pexels image fetch failed, falling back to Pillow card: %s", exc)

    elif provider_norm == "openai" and os.getenv("OPENAI_API_KEY") and visual_prompt:
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                res = await client.post(
                    "https://api.openai.com/v1/images/generations",
                    headers={"Authorization": f"Bearer {os.getenv('OPENAI_API_KEY')}"},
                    json={
                        "model": "gpt-image-1",
                        "prompt": f"Vertical 9:16 futuristic dark tech 5.0 background, no text: {visual_prompt}",
                        "size": "1024x1536",
                    },
                )
                res.raise_for_status()
                data = res.json().get("data", [])
                if data and data[0].get("url"):
                    img_resp = await client.get(data[0]["url"])
                    img_resp.raise_for_status()
                    from io import BytesIO
                    bg_img = Image.open(BytesIO(img_resp.content))
                    used_provider = "openai+pillow_overlay"
        except Exception as exc:
            logger.warning("OpenAI image generation failed, falling back to Pillow card: %s", exc)

    await asyncio.to_thread(
        render_pillow_tech_card,
        output_path,
        title,
        on_screen_text,
        scene_index,
        total_scenes,
        cta_footer,
        bg_img,
    )
    return used_provider


# ------------------------------------------------------------------------------
# ASS Subtitle Builder (UTF-8 Vietnamese, 9:16 Safe Zone)
# ------------------------------------------------------------------------------
def write_ass_subtitles(
    ass_path: Path,
    timeline: List[Dict[str, Any]],
) -> None:
    font_name = ass_font_name()
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {VIDEO_WIDTH}
PlayResY: {VIDEO_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},54,&H00FFFFFF,&H0000E5FF,&H0010141F,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,80,80,360,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for item in timeline:
        raw_text = (item.get("narration") or item.get("on_screen_text") or "").strip()
        if not raw_text:
            continue
        wrapped = "\\N".join(textwrap.wrap(raw_text, width=32))
        start_ts = format_ass_time(item["start"])
        end_ts = format_ass_time(max(item["start"] + 0.3, item["end"] - 0.08))
        lines.append(f"Dialogue: 0,{start_ts},{end_ts},Default,,0,0,0,,{escape_ass_text(wrapped)}\n")

    ass_path.write_text("".join(lines), encoding="utf-8")


# ------------------------------------------------------------------------------
# FFmpeg CPU Pipeline (libx264, superfast, -r 25, yuv420p, threads=2)
# ------------------------------------------------------------------------------
def render_scene_clip_cpu(
    image_path: Path,
    audio_path: Path,
    clip_path: Path,
    duration_s: float,
) -> None:
    frames = max(25, int(round(duration_s * VIDEO_FPS)))
    # Lightweight Ken Burns zoom directly at 1080x1920 @ 25fps for fast CPU encoding
    vf_zoom = (
        f"zoompan=z='min(zoom+0.0005,1.05)':d={frames}:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:fps={VIDEO_FPS}"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-loop",
        "1",
        "-i",
        str(image_path),
        "-i",
        str(audio_path),
        "-vf",
        vf_zoom,
        "-r",
        str(VIDEO_FPS),
        "-t",
        f"{duration_s:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "superfast",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        str(FFMPEG_THREADS),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-shortest",
        str(clip_path),
    ]
    run_subprocess(cmd, timeout=180)


def find_background_music() -> Optional[Path]:
    if not MUSIC_DIR.exists():
        return None
    for ext in ("*.mp3", "*.wav", "*.m4a"):
        matches = sorted(MUSIC_DIR.glob(ext))
        if matches:
            return matches[0]
    return None


def assemble_final_video_cpu(
    clip_paths: List[Path],
    ass_path: Path,
    output_path: Path,
    work_dir: Path,
) -> None:
    concat_file = work_dir / "concat.txt"
    concat_lines = []
    for p in clip_paths:
        safe_p = p.resolve().as_posix().replace("'", "'\\''")
        concat_lines.append(f"file '{safe_p}'\n")
    concat_file.write_text("".join(concat_lines), encoding="utf-8")

    merged_raw = work_dir / "merged_raw.mp4"
    run_subprocess(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-c",
            "copy",
            str(merged_raw),
        ],
        timeout=120,
    )

    escaped_ass = escape_ffmpeg_filter_path(ass_path)
    music_path = find_background_music()

    if music_path is not None:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(merged_raw),
            "-stream_loop",
            "-1",
            "-i",
            str(music_path),
            "-filter_complex",
            f"[0:v]ass='{escaped_ass}'[vout];[1:a]volume=0.12[bgm];[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-r",
            str(VIDEO_FPS),
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            str(FFMPEG_THREADS),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    else:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(merged_raw),
            "-vf",
            f"ass='{escaped_ass}'",
            "-r",
            str(VIDEO_FPS),
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            str(FFMPEG_THREADS),
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(output_path),
        ]

    run_subprocess(cmd, timeout=240)


# ------------------------------------------------------------------------------
# API Endpoints
# ------------------------------------------------------------------------------
@app.get("/health")
async def health() -> Dict[str, Any]:
    ensure_dirs()
    return {
        "status": "ok",
        "brand": "GUSTONN AI",
        "version": "1.1.0",
        "ffmpeg_version": get_ffmpeg_version(),
        "max_concurrent_renders": MAX_CONCURRENT_RENDERS,
        "ffmpeg_threads": FFMPEG_THREADS,
        "media_data_dir": str(MEDIA_DATA_DIR),
    }


@app.post("/render-short")
async def render_short(payload: RenderShortRequest) -> Dict[str, Any]:
    ensure_dirs()
    try:
        record_id = sanitize_record_id(payload.record_id)
        script = payload.resolve_script()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    tts_provider = payload.tts_provider or DEFAULT_TTS_PROVIDER
    voice = payload.voice or DEFAULT_VOICE
    image_provider = payload.image_provider or DEFAULT_IMAGE_PROVIDER
    allow_silent = bool(payload.allow_silent_fallback)

    output_filename = f"{record_id}.mp4"
    output_path = OUTPUT_DIR / output_filename

    t0 = time.perf_counter()
    tts_elapsed_total = 0.0
    ffmpeg_elapsed_total = 0.0

    async with render_semaphore:
        work_dir = Path(tempfile.mkdtemp(prefix=f"render_{record_id}_", dir=str(TMP_DIR)))
        try:
            clip_paths: List[Path] = []
            timeline: List[Dict[str, Any]] = []
            current_t = 0.0
            tts_providers_used: List[str] = []
            visuals_used: List[str] = []
            failed_tts_scenes: List[Dict[str, Any]] = []
            total_scenes = len(script.scenes)

            # Phase 1: Generate TTS for all scenes first (fail-fast HTTP 502 if any scene fails)
            audio_paths: List[Path] = []
            for idx, scene in enumerate(script.scenes, start=1):
                if idx > 1:
                    await asyncio.sleep(INTER_SCENE_TTS_DELAY_S)
                audio_path = work_dir / f"scene_{idx:02d}.mp3"
                t_tts = time.perf_counter()
                ok, tts_info = await generate_tts_audio(
                    text=scene.narration,
                    output_path=audio_path,
                    provider=tts_provider,
                    voice=voice,
                    fallback_duration_s=scene.duration_s,
                    allow_silent_fallback=allow_silent,
                )
                tts_elapsed_total += time.perf_counter() - t_tts
                if not ok:
                    failed_tts_scenes.append(
                        {"scene_id": scene.scene_id, "index": idx, "error": tts_info}
                    )
                else:
                    tts_providers_used.append(tts_info)
                    audio_paths.append(audio_path)

            if failed_tts_scenes:
                raise HTTPException(
                    status_code=502,
                    detail={
                        "message": "TTS generation failed across all failover providers; refusing to render silent video.",
                        "record_id": record_id,
                        "failed_scenes": failed_tts_scenes,
                    },
                )

            # Phase 2: Generate visuals & render scene clips on CPU
            for idx, (scene, audio_path) in enumerate(zip(script.scenes, audio_paths), start=1):
                image_path = work_dir / f"scene_{idx:02d}.png"
                clip_path = work_dir / f"scene_{idx:02d}.mp4"

                actual_dur = await asyncio.to_thread(probe_duration, audio_path, scene.duration_s)
                scene_dur = max(actual_dur + 0.25, 1.5)

                used_visual = await generate_scene_visual(
                    output_path=image_path,
                    provider=image_provider,
                    visual_prompt=scene.visual_prompt,
                    title=script.title,
                    on_screen_text=scene.on_screen_text or scene.narration,
                    scene_index=idx,
                    total_scenes=total_scenes,
                    cta_footer=script.cta_end,
                )
                visuals_used.append(used_visual)

                t_ff = time.perf_counter()
                await asyncio.to_thread(
                    render_scene_clip_cpu,
                    image_path,
                    audio_path,
                    clip_path,
                    scene_dur,
                )
                ffmpeg_elapsed_total += time.perf_counter() - t_ff

                clip_paths.append(clip_path)
                timeline.append(
                    {
                        "scene_id": scene.scene_id,
                        "start": current_t,
                        "end": current_t + scene_dur,
                        "narration": scene.narration,
                        "on_screen_text": scene.on_screen_text,
                    }
                )
                current_t += scene_dur

            ass_path = work_dir / f"{record_id}.ass"
            await asyncio.to_thread(write_ass_subtitles, ass_path, timeline)

            t_ff_final = time.perf_counter()
            await asyncio.to_thread(assemble_final_video_cpu, clip_paths, ass_path, output_path, work_dir)
            ffmpeg_elapsed_total += time.perf_counter() - t_ff_final

            elapsed_s = round(time.perf_counter() - t0, 2)
            file_size = output_path.stat().st_size if output_path.exists() else 0
            final_duration = await asyncio.to_thread(probe_duration, output_path, current_t)

            return {
                "status": "completed",
                "record_id": record_id,
                "filename": output_filename,
                "video_url": f"{MEDIA_PUBLIC_BASE_URL}/media/{output_filename}",
                "output_path": str(output_path),
                "duration_s": round(final_duration, 2),
                "file_size_bytes": file_size,
                "render_time_s": elapsed_s,
                "tts_elapsed_s": round(tts_elapsed_total, 2),
                "ffmpeg_elapsed_s": round(ffmpeg_elapsed_total, 2),
                "scenes_rendered": total_scenes,
                "tts_providers_used": tts_providers_used,
                "tts_used": tts_providers_used,
                "visuals_used": visuals_used,
            }
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Render failed for record_id=%s", record_id)
            raise HTTPException(status_code=500, detail=f"Render failed: {exc}")
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)


@app.get("/media/{filename}")
async def get_media(filename: str) -> FileResponse:
    ensure_dirs()
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.mp4", filename):
        raise HTTPException(status_code=400, detail="Invalid filename format")

    target = (OUTPUT_DIR / filename).resolve()
    root = OUTPUT_DIR.resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")

    return FileResponse(path=str(target), media_type="video/mp4", filename=filename)
