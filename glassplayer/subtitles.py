"""SRT / ASS / WebVTT parsing and external subtitle discovery."""

from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SubtitleCue:
    start_ms: int
    end_ms: int
    text: str


_SRT_TIME = re.compile(
    r"(?P<h>\d{1,3}):(?P<m>\d{2}):(?P<s>\d{2})[,.](?P<ms>\d{1,3})"
)
_VTT_TIME = re.compile(
    r"(?:(?P<h>\d{1,2}):)?(?P<m>\d{2}):(?P<s>\d{2})[.](?P<ms>\d{1,3})"
)
_ASS_TIME = re.compile(r"(?P<h>\d+):(?P<m>\d{2}):(?P<s>\d{2})[.](?P<cs>\d{1,2})")
_TAG_RE = re.compile(r"<[^>]+>")
_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")


def _ms_from_match(m: re.Match, has_hours: bool = True, cs: bool = False) -> int:
    h = int(m.group("h") or 0) if has_hours else 0
    mi = int(m.group("m"))
    s = int(m.group("s"))
    frac = m.groupdict().get("ms") or m.groupdict().get("cs") or "0"
    if cs:
        value = int(frac.ljust(2, "0")[:2]) * 10
    else:
        value = int(frac.ljust(3, "0")[:3])
    return ((h * 60 + mi) * 60 + s) * 1000 + value


def read_text_auto(path: str) -> str:
    data = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-16", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", "replace")


def _clean_subtitle_text(text: str) -> str:
    text = html.unescape(text)
    text = _TAG_RE.sub("", text)
    text = text.replace("&nbsp;", " ").strip("\ufeff \t\r\n")
    return text


def _parse_srt_or_vtt(text: str, vtt: bool) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    # Normalize line endings and drop NOTE/STYLE blocks common in WebVTT.
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n\s*\n", text)
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        if lines[0].strip().upper().startswith(("NOTE", "STYLE", "REGION", "WEBVTT")):
            # A cue may follow the header inside the same block; look for "-->".
            arrow_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
            if arrow_idx is None or lines[0].strip().upper() != "WEBVTT":
                continue
            lines = lines[arrow_idx:]
            if not lines:
                continue
        arrow_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if arrow_idx is None:
            continue
        timing = lines[arrow_idx]
        left, _, right = timing.partition("-->")
        right = right.strip().split(" ")[0]  # strip VTT cue settings
        rx = _VTT_TIME if vtt else _SRT_TIME
        lm = rx.search(left.strip())
        rm = rx.search(right.strip())
        if not lm or not rm:
            # Some VTT files omit hours; retry with the flexible pattern.
            lm = lm or _VTT_TIME.search(left.strip())
            rm = rm or _VTT_TIME.search(right.strip())
        if not lm or not rm:
            continue
        start = _ms_from_match(lm, has_hours=not vtt or "h" in lm.groupdict() and lm.group("h") is not None)
        end = _ms_from_match(rm, has_hours=not vtt or "h" in rm.groupdict() and rm.group("h") is not None)
        text_lines = lines[arrow_idx + 1:]
        content = "\n".join(_clean_subtitle_text(x) for x in text_lines).strip()
        if content and end > start:
            cues.append(SubtitleCue(start, end, content))
    return cues


def _parse_ass(text: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    in_events = False
    fields: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").split("\n"):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            continue
        if not line.lower().startswith("dialogue:"):
            continue
        body = line.split(":", 1)[1].lstrip()
        count = len(fields) if fields else 10
        parts = body.split(",", count - 1)
        if len(parts) < 3:
            continue
        if fields:
            mapping = {name: (parts[i] if i < len(parts) else "") for i, name in enumerate(fields)}
            start_s, end_s, raw_text = mapping.get("start", ""), mapping.get("end", ""), mapping.get("text", "")
        else:
            start_s, end_s, raw_text = parts[1], parts[2], ",".join(parts[9:]) if len(parts) > 9 else parts[3]
        sm, em = _ASS_TIME.search(start_s), _ASS_TIME.search(end_s)
        if not sm or not em:
            continue
        start = _ms_from_match(sm, cs=True)
        end = _ms_from_match(em, cs=True)
        cleaned = _ASS_OVERRIDE_RE.sub("", raw_text)
        cleaned = cleaned.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        cleaned = html.unescape(cleaned).strip()
        if cleaned and end > start:
            cues.append(SubtitleCue(start, end, cleaned))
    return cues


def load_subtitle(path: str) -> list[SubtitleCue]:
    """Load cues sorted by start time; returns [] for unsupported/corrupt files."""
    ext = Path(path).suffix.lower()
    try:
        text = read_text_auto(path)
    except OSError:
        return []
    if ext == ".ass" or ext == ".ssa" or "[events]" in text.lower():
        cues = _parse_ass(text)
    elif ext == ".vtt" or text.lstrip("\ufeff").startswith("WEBVTT"):
        cues = _parse_srt_or_vtt(text, vtt=True)
    else:
        cues = _parse_srt_or_vtt(text, vtt=False)
    cues.sort(key=lambda c: c.start_ms)
    return cues


def find_external_subtitles(video_path: str) -> list[str]:
    """Return same-stem subtitle files first, then language-suffixed variants."""
    directory = Path(video_path).parent
    stem = Path(video_path).stem
    exts = (".srt", ".ass", ".ssa", ".vtt")
    if not directory.is_dir():
        return []
    exact: list[str] = []
    related: list[str] = []
    try:
        for entry in directory.iterdir():
            if not entry.is_file() or entry.suffix.lower() not in exts:
                continue
            lower = entry.name.lower()
            base = stem.lower()
            if lower == base + entry.suffix.lower():
                exact.append(str(entry))
            elif lower.startswith(base + ".") or lower.startswith(base + "_"):
                related.append(str(entry))
    except OSError:
        return []
    return sorted(exact) + sorted(related)


def active_cue(cues: list[SubtitleCue], time_ms: int, delay_ms: int = 0) -> SubtitleCue | None:
    """Binary-search the cue covering ``time_ms``; ``delay_ms`` is subtitle offset."""
    if not cues:
        return None
    t = time_ms - delay_ms
    lo, hi = 0, len(cues) - 1
    candidate = None
    while lo <= hi:
        mid = (lo + hi) // 2
        cue = cues[mid]
        if cue.start_ms <= t:
            candidate = cue
            lo = mid + 1
        else:
            hi = mid - 1
    if candidate is not None and candidate.start_ms <= t < candidate.end_ms:
        return candidate
    return None


def subtitle_track_label(path: str) -> str:
    name = os.path.basename(path)
    stem = Path(path).stem
    video_stem = stem
    # Drop a trailing language token like ".zh" for a tidier track menu.
    parts = stem.rsplit(".", 1)
    if len(parts) == 2 and 1 <= len(parts[1]) <= 6 and parts[1].replace("_", "").replace("-", "").isalpha():
        video_stem = parts[0]
        lang = parts[1]
        return f"{name.rsplit('.', 1)[0].split('.')[-1]} · {path.rsplit('.', 1)[-1].upper()}" if False else f"外挂字幕 · {lang}"
    return f"外挂字幕 · {Path(path).suffix[1:].upper()}"

