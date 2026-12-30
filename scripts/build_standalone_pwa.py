#!/usr/bin/env python3
"""Build a self-contained, offline-first Standalone PWA into dist/pwa/."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.core import spelling_engine  # noqa: E402
from src.core.curriculum_loader import load_curriculum, load_theme  # noqa: E402


STANDALONE_SCRIPTS = [
    "./static/standalone/local_spelling_engine.js",
    "./static/standalone/local_db.js",
    "./static/standalone/gemini_browser_client.js",
    "./static/standalone/local_api_adapter.js",
]

CORE_STATIC_FILES = [
    "styles.css",
    "spelling.css",
    "spelling.js",
    "icon-192.svg",
    "icon-512.svg",
]


def _scrub_private_text(value: str) -> str:
    """Replace personal child-name strings in public standalone curriculum exports."""
    out = value.replace("Niklas Box Extra", "Bonus / Extra Words")
    out = out.replace("niklas_box_drive", "grade1_core")
    out = re.sub(r"Niklas's personal (word|spelling) box", r"personal \1 box", out, flags=re.IGNORECASE)
    out = re.sub(r"\bNiklas's\b", "the learner's", out, flags=re.IGNORECASE)
    out = re.sub(r"\bNiklas\b", "Learner", out, flags=re.IGNORECASE)
    return out


def _scrub_value(obj):
    if isinstance(obj, str):
        return _scrub_private_text(obj)
    if isinstance(obj, list):
        return [_scrub_value(item) for item in obj]
    if isinstance(obj, dict):
        return {_scrub_private_text(str(k)): _scrub_value(v) for k, v in obj.items()}
    return obj


def build_curriculum_bundle(root_dir: Path, grade_level: int = 1) -> dict:
    """Combine Grade 1 spelling words, handwriting drills, unit guides, tiers, and theme."""
    curriculum = load_curriculum(root_dir / "curriculum", grade_level=grade_level)
    theme = load_theme(root_dir / "themes", theme_id="blank")
    plan_defaults = (curriculum.lesson_plan.get("session_defaults") or {}).get(
        "spelling_warmup"
    ) or {}

    sanitized_words = _scrub_value(curriculum.spelling_words())
    sanitized_guides = _scrub_value(spelling_engine.UNIT_EDUCATIONAL_GUIDE)

    return {
        "curriculum_version": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "grade_level": curriculum.grade_level,
        "plan_title": curriculum.lesson_plan.get("title") or f"Grade {grade_level} Spelling Studio",
        "session_defaults": plan_defaults,
        "tiers": spelling_engine.get_all_tiers(),
        "unit_educational_guide": sanitized_guides,
        "theme": theme,
        "words": sanitized_words,
        "remediation_drills": list(curriculum.drills_by_id.values()),
    }


def _extract_sw_asset_version(sw_path: Path) -> str:
    """Extract version suffix (e.g. 'v16') from CACHE_NAME in sw.js for asset cache-busting."""
    if not sw_path.is_file():
        return "v1"
    text = sw_path.read_text(encoding="utf-8")
    m = re.search(r'CACHE_NAME\s*=\s*["\'][^"\']*?(v\d+)["\']', text)
    return m.group(1) if m else "v1"


def rewrite_html_for_standalone(html: str, *, asset_version: str = "") -> str:
    """Rewrite /static/ paths to relative ./static/ and inject standalone scripts + SW registration."""
    out = html
    # Rewrite /static/... -> ./static/... in href and src attributes
    out = re.sub(r'(href|src)="/static/', r'\1="./static/', out)
    # Rewrite manifest href to ./manifest.json (served at PWA root)
    out = out.replace('href="./static/manifest.json"', 'href="./manifest.json"')

    ver_qs = f"?v={asset_version}" if asset_version else ""
    if ver_qs:
        for asset in ("./static/styles.css", "./static/spelling.css", "./static/spelling.js"):
            out = out.replace(f'"{asset}"', f'"{asset}{ver_qs}"')

    # Inject standalone flag + local engine/DB/Gemini/API scripts right before spelling.js
    script_tags = [
        "  <script>window.SPELLING_STANDALONE = true;</script>",
        *[f'  <script src="{src}{ver_qs}"></script>' for src in STANDALONE_SCRIPTS],
    ]
    injection = "\n".join(script_tags) + "\n"

    target_tag = f'<script src="./static/spelling.js{ver_qs}"></script>'
    if target_tag in out:
        out = out.replace(target_tag, f"{injection}  {target_tag}", 1)
    else:
        out = out.replace("</body>", f"{injection}</body>", 1)

    sw_snippet = (
        "\n  <script>\n"
        "    if ('serviceWorker' in navigator) {\n"
        "      window.addEventListener('load', () => {\n"
        "        navigator.serviceWorker.register('./sw.js').catch(() => {});\n"
        "      });\n"
        "    }\n"
        "  </script>\n"
    )
    if "navigator.serviceWorker.register" not in out:
        out = out.replace("</body>", f"{sw_snippet}</body>", 1)
    return out


def build_manifest(static_dir: Path) -> dict:
    """Rewrite manifest.json paths to relative ./ for GitHub Pages / Cloudflare Pages subpaths."""
    manifest_src = static_dir / "manifest.json"
    if manifest_src.is_file():
        manifest = json.loads(manifest_src.read_text(encoding="utf-8"))
    else:
        manifest = {
            "name": "Spelling Studio — AI Tutor",
            "short_name": "Spelling",
            "display": "standalone",
            "orientation": "any",
            "background_color": "#f8fafc",
            "theme_color": "#2563eb",
            "icons": [],
        }

    manifest["start_url"] = "./"
    manifest["scope"] = "./"
    rewritten_icons = []
    for icon in manifest.get("icons") or []:
        entry = dict(icon)
        src = str(entry.get("src") or "")
        if src.startswith("/static/"):
            entry["src"] = "./static/" + src[len("/static/"):]
        rewritten_icons.append(entry)
    manifest["icons"] = rewritten_icons
    return manifest


def build_standalone_pwa(
    *,
    root_dir: Path = ROOT_DIR,
    output_dir: Path | None = None,
    grade_level: int = 1,
) -> Path:
    """Assemble the complete static standalone PWA bundle."""
    out_dir = Path(output_dir) if output_dir else (root_dir / "dist" / "pwa")
    static_src = root_dir / "src" / "ui" / "static"
    standalone_src = static_src / "standalone"

    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "static" / "standalone").mkdir(parents=True, exist_ok=True)

    # 1. Generate curriculum.json
    curriculum_bundle = build_curriculum_bundle(root_dir, grade_level=grade_level)
    (out_dir / "curriculum.json").write_text(
        json.dumps(curriculum_bundle, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 2. Rewrite spelling.html -> index.html (with ?v=<sw_version> cache-busting on JS/CSS)
    asset_version = _extract_sw_asset_version(standalone_src / "sw.js")
    spelling_html = (static_src / "spelling.html").read_text(encoding="utf-8")
    (out_dir / "index.html").write_text(
        rewrite_html_for_standalone(spelling_html, asset_version=asset_version),
        encoding="utf-8",
    )

    # 3. Write rewritten manifest.json
    manifest = build_manifest(static_src)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 4. Copy core static assets
    for name in CORE_STATIC_FILES:
        src_file = static_src / name
        if src_file.is_file():
            shutil.copy2(src_file, out_dir / "static" / name)

    # 5. Copy standalone JS modules + sw.js (placed at PWA root for full scope)
    if standalone_src.is_dir():
        for js_file in sorted(standalone_src.glob("*.js")):
            if js_file.name == "sw.js":
                shutil.copy2(js_file, out_dir / "sw.js")
            else:
                shutil.copy2(js_file, out_dir / "static" / "standalone" / js_file.name)

    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build the self-contained Standalone Spelling Studio PWA into dist/pwa/."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "dist" / "pwa",
        help="Destination directory for the built static PWA (default: dist/pwa)",
    )
    parser.add_argument(
        "--grade",
        type=int,
        default=1,
        help="Grade level curriculum to bundle (default: 1)",
    )
    args = parser.parse_args()
    out_dir = build_standalone_pwa(root_dir=ROOT_DIR, output_dir=args.output, grade_level=args.grade)
    print(f"Built Standalone PWA -> {out_dir}")


if __name__ == "__main__":
    main()
