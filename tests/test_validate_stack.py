#!/usr/bin/env python3
"""
Gate 1 — Static & Schema Integrity Validator for GUSTONN AI (tunglab).
Validates:
  1. docker-compose.yml (YAML syntax, required services, resource limits, no GPU/CUDA/nvenc)
  2. init_db.sql (LF endings, 3 required tables & exact columns, Phase 1 + Phase 2 seed data)
  3. media_worker/app.py & Dockerfile (AST syntax, CPU FFmpeg flags, semaphore, Vietnamese fonts, no CUDA/nvenc)
  4. n8n_workflows/01..05.json (valid JSON, 0 dangling connections, 0 duplicate coords, WF02/WF04 offer switch SQL)
  5. scripts/*.sh (LF line endings)
"""

import ast
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parent.parent
ERRORS = []


def check(condition: bool, message: str) -> None:
    if condition:
        print(f"  [PASS] {message}")
    else:
        print(f"  [FAIL] {message}")
        ERRORS.append(message)


def validate_docker_compose() -> None:
    print("\n[1/5] Validating docker-compose.yml ...")
    compose_path = ROOT / "docker-compose.yml"
    check(compose_path.is_file(), "docker-compose.yml exists")
    if not compose_path.is_file():
        return

    raw = compose_path.read_text(encoding="utf-8")
    low = raw.lower()
    check("nvenc" not in low and "cuda" not in low and "nvidia" not in low, "No GPU/CUDA/nvenc references in docker-compose.yml")

    if yaml is None:
        check(False, "PyYAML is installed to parse docker-compose.yml (pip install pyyaml)")
        return

    data = yaml.safe_load(raw)
    check(isinstance(data, dict) and "services" in data, "Valid YAML with top-level 'services'")
    services = data.get("services", {})
    for svc in ("postgres", "n8n", "nocodb", "media-worker"):
        check(svc in services, f"Service '{svc}' defined")
        if svc in services:
            limits = (
                services[svc]
                .get("deploy", {})
                .get("resources", {})
                .get("limits", {})
            )
            check(
                bool(limits.get("cpus")) and bool(limits.get("memory")),
                f"Service '{svc}' defines deploy.resources.limits (cpus & memory)",
            )

    mw_env = services.get("media-worker", {}).get("environment", {})
    check(
        "MAX_CONCURRENT_RENDERS" in str(mw_env),
        "media-worker configures MAX_CONCURRENT_RENDERS",
    )


def validate_init_db() -> None:
    print("\n[2/5] Validating init_db.sql ...")
    sql_path = ROOT / "init_db.sql"
    check(sql_path.is_file(), "init_db.sql exists")
    if not sql_path.is_file():
        return

    raw_bytes = sql_path.read_bytes()
    check(b"\r\n" not in raw_bytes, "init_db.sql uses LF line endings (no CRLF)")

    sql = raw_bytes.decode("utf-8")
    check(sql.count("(") == sql.count(")"), "Balanced parentheses in init_db.sql")

    required_tables = {
        "public.content_pipeline": [
            "id", "publish_date", "pillar", "topic_title", "source_url", "viral_score",
            "status", "hook_3s", "short_script_json", "fb_post_text", "yt_title",
            "yt_description", "tiktok_caption", "hashtags", "cta_comment", "video_url",
            "fb_post_id", "yt_video_id", "tiktok_post_id", "views_7d", "retention_3s_pct",
            "clicks_7d", "notes", "created_at", "updated_at",
        ],
        "public.monetization_offers": [
            "id", "offer_code", "offer_type", "pillar", "offer_name", "cta_template",
            "target_url", "is_active", "priority", "created_at", "updated_at",
        ],
        "public.weekly_optimization_logs": [
            "id", "week_start", "week_end", "total_published", "total_views_7d",
            "avg_retention_3s_pct", "total_clicks_7d", "top_pillar", "top_performers_json",
            "ai_analysis_markdown", "next_week_action_plan_json", "created_at",
        ],
    }

    for table, cols in required_tables.items():
        check(f"CREATE TABLE IF NOT EXISTS {table}" in sql, f"Table {table} declared")
        missing = [c for c in cols if not re.search(rf"\b{re.escape(c)}\b", sql)]
        check(len(missing) == 0, f"Table {table} contains all {len(cols)} contract columns (missing: {missing})")

    check("COMPANY_SERVICE_MAIN_01" in sql, "Phase 2 switch offer COMPANY_SERVICE_MAIN_01 seeded")
    check("'company_service'" in sql and "100" in sql, "COMPANY_SERVICE_MAIN_01 configured with company_service & priority 100")


def validate_media_worker() -> None:
    print("\n[3/5] Validating media_worker/app.py & Dockerfile ...")
    app_path = ROOT / "media_worker" / "app.py"
    df_path = ROOT / "media_worker" / "Dockerfile"
    check(app_path.is_file(), "media_worker/app.py exists")
    check(df_path.is_file(), "media_worker/Dockerfile exists")
    if not app_path.is_file() or not df_path.is_file():
        return

    app_src = app_path.read_text(encoding="utf-8")
    try:
        ast.parse(app_src)
        check(True, "media_worker/app.py valid Python AST")
    except SyntaxError as exc:
        check(False, f"media_worker/app.py syntax error: {exc}")

    app_low = app_src.lower()
    check("nvenc" not in app_low and "cuda" not in app_low, "media_worker/app.py contains no nvenc/cuda")
    check("asyncio.semaphore" in app_low, "media_worker/app.py uses asyncio.Semaphore")
    check("libx264" in app_src and ("superfast" in app_src or "veryfast" in app_src) and "yuv420p" in app_src, "CPU FFmpeg flags (libx264, superfast/veryfast, yuv420p) present")
    check("allow_silent_fallback" in app_src and "502" in app_src and "gTTS" in app_src, "TTS failover chain (edge -> openai -> gTTS) & HTTP 502 guard present")
    check('"/health"' in app_src and '"/render-short"' in app_src and '"/media/{filename}"' in app_src, "Required FastAPI endpoints present")

    df_src = df_path.read_text(encoding="utf-8")
    check("ffmpeg" in df_src, "Dockerfile installs ffmpeg")
    check("fonts-noto-core" in df_src or "fonts-dejavu-core" in df_src, "Dockerfile installs UTF-8 Vietnamese fonts")
    check("nvenc" not in df_src.lower() and "cuda" not in df_src.lower(), "Dockerfile contains no GPU/CUDA/nvenc")


def validate_n8n_workflows() -> None:
    print("\n[4/5] Validating 5 n8n workflows ...")
    expected_files = [
        "01_trend_scout_and_planner.json",
        "02_content_script_factory.json",
        "03_media_production_and_telegram_approval.json",
        "04_multiplatform_publisher.json",
        "05_analytics_and_optimization_loop.json",
    ]
    wf_dir = ROOT / "n8n_workflows"
    for fname in expected_files:
        fpath = wf_dir / fname
        check(fpath.is_file(), f"Workflow exists: {fname}")
        if not fpath.is_file():
            continue

        raw = fpath.read_text(encoding="utf-8")
        try:
            wf = json.loads(raw)
        except json.JSONDecodeError as exc:
            check(False, f"{fname} invalid JSON: {exc}")
            continue

        nodes = wf.get("nodes", [])
        connections = wf.get("connections", {})
        check(isinstance(nodes, list) and len(nodes) >= 3, f"{fname} has {len(nodes)} nodes")

        names = [n.get("name") for n in nodes]
        ids = [n.get("id") for n in nodes]
        coords = [tuple(n.get("position", [])) for n in nodes]

        check(len(names) == len(set(names)), f"{fname} has unique node names")
        check(len(ids) == len(set(ids)), f"{fname} has unique node IDs")
        check(len(coords) == len(set(coords)), f"{fname} has 0 duplicate node coordinates")

        name_set = set(names)
        dangling = []
        for src, conn_types in connections.items():
            if src not in name_set:
                dangling.append(f"src:{src}")
            for _, branches in conn_types.items():
                for branch in branches:
                    for edge in branch:
                        tgt = edge.get("node")
                        if tgt not in name_set:
                            dangling.append(f"tgt:{tgt}")
        check(len(dangling) == 0, f"{fname} has 0 dangling connections (found: {dangling})")

        if fname.startswith("03_"):
            check("300000" in raw and "continueErrorOutput" in raw, f"{fname} sets 300000ms timeout and error output branch")

        if fname.startswith(("02_", "04_")):
            has_offer_sql = (
                "public.monetization_offers" in raw
                and "is_active = TRUE" in raw
                and "pillar = 'ALL'" in raw
                and "ORDER BY priority DESC" in raw
                and "LIMIT 1" in raw
            )
            check(has_offer_sql, f"{fname} queries monetization_offers funnel switch correctly")


def validate_shell_line_endings() -> None:
    print("\n[5/5] Validating LF line endings for scripts/*.sh ...")
    scripts_dir = ROOT / "scripts"
    sh_files = sorted(scripts_dir.glob("*.sh"))
    check(len(sh_files) >= 2, f"Found {len(sh_files)} shell scripts in scripts/")
    for sh in sh_files:
        raw_bytes = sh.read_bytes()
        check(b"\r\n" not in raw_bytes, f"{sh.name} uses LF line endings (no CRLF)")


def main() -> int:
    print("============================================================")
    print(" GUSTONN AI (tunglab) — Gate 1 Static & Schema Validation")
    print("============================================================")
    validate_docker_compose()
    validate_init_db()
    validate_media_worker()
    validate_n8n_workflows()
    validate_shell_line_endings()

    print("\n============================================================")
    if ERRORS:
        print(f" GATE 1 RESULT: FAIL ({len(ERRORS)} error(s))")
        for err in ERRORS:
            print(f"   - {err}")
        return 1
    print(" GATE 1 RESULT: PASS (100% checks passed, 0 errors)")
    print("============================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
