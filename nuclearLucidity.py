#!/usr/bin/env python3
"""
Nuclear Lucidity — render.py

ADDENDUM — INTERNAL MEMO (FOUND / UNFILED)

From: [REDACTED], Nuclear Engineer (former), Risk Comms (regrettably)
To: Whoever still reads the margins
Time: 03:12 (cold coffee, third night)

This tool exists because the real catastrophe is often grammatical.

Not the dramatic kind. The quiet kind:
- “Temporary” becomes “permanent” through institutional inertia.
- “Consent-based” becomes “incentive-based” when budgets show up.
- “It was decided…” becomes the passive voice version of containment.
- Standards become comfort theater. Physics does not clap.

Nuclear Lucidity is an instrument. Not a judge. Not a verdict.
It doesn’t “prove truth.” It changes what’s allowed to be seen.

Audio is weather: fast, dominant, undeniable.
Text is a lens: slow, diagnostic, never the force acting on the world.
We do not change reality. We change the readout.

If you’re here for a clean demo:
Good. Clean is the point. Clean is also the branding.

If you’re here because you’ve noticed language laundering:
Welcome. Wipe your feet. Don’t touch the glossy pamphlets.

— end memo —

TECHNICAL SUMMARY
- Batch/offline audio-reactive video generator (MP4) with optional audio muxing (ffmpeg).
- Central radiation trefoil symbol + audio-reactive oscillation ring.
- Optional text input produces slow “detector lens” parameters (visibility only; never physics).
- Optional WOW mode adds additive demoscene-style layers (off by default).
- Offline by default; URL fetch only when --allow-network is set.

Dependencies: numpy, opencv-python, librosa
Optional: ffmpeg on PATH for muxing
"""

import os
import math
import argparse
import re
import shutil
import subprocess
import sys
import time
import zlib
from html import unescape
from urllib.parse import urlparse

import numpy as np
import cv2
import librosa


# =========================
# Utility
# =========================

# LUCIDITY: Every “clamp” is a policy meeting made numeric.
# LUCIDITY: The world is messy. The output is bounded. That’s the compromise.
def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


# FIELD NOTE: Robust-ish normalization: not truth, just “readable.”
# FIELD NOTE: Percentiles are the PR department of math—ignoring the extremes so the slide deck looks stable.
def norm(x):
    x = np.asarray(x, dtype=np.float32)
    lo, hi = np.percentile(x, 5), np.percentile(x, 95)
    return np.clip((x - lo) / (hi - lo + 1e-9), 0, 1)


# SHIFT REPORT: EMA smoothing is where we prevent strobe *and* keep intent legible.
# SHIFT REPORT: It’s also where “fast reality” becomes “slow narrative.” Use responsibly.
def ema(x, a):
    x = np.asarray(x, dtype=np.float32)
    y = np.zeros_like(x, dtype=np.float32)
    y[0] = x[0]
    for i in range(1, len(x)):
        y[i] = y[i - 1] + a * (x[i] - y[i - 1])
    return y


# FIELD NOTE: HSV is the control room. BGR is the pipework.
def hsv_to_bgr(h, s, v):
    px = np.uint8([[[int(h) % 180, int(clamp(s, 0, 255)), int(clamp(v, 0, 255))]]])
    return tuple(int(c) for c in cv2.cvtColor(px, cv2.COLOR_HSV2BGR)[0, 0])


# LUCIDITY: “Over” blending is literally what communications does.
# LUCIDITY: Put a clean layer on top. Call it transparency. Move on.
def alpha_over(frame_f32: np.ndarray, color_bgr, alpha_0_1: np.ndarray):
    """Standard 'over' blend: out = frame*(1-a) + color*a"""
    a = np.clip(alpha_0_1, 0.0, 1.0)[:, :, None]
    c = np.array(color_bgr, dtype=np.float32).reshape(1, 1, 3)
    frame_f32[:] = frame_f32 * (1.0 - a) + c * a


# INCIDENT LOG: Additive blending is how “minor” issues become visible.
# INCIDENT LOG: We add light until the room admits it’s there.
def alpha_add(frame_f32: np.ndarray, color_bgr, alpha_0_1: np.ndarray, strength: float = 1.0):
    c = np.array(color_bgr, dtype=np.float32).reshape(1, 1, 3)
    a = np.clip(alpha_0_1, 0.0, 1.0)[:, :, None]
    frame_f32[:] = np.clip(frame_f32 + c * (a * strength), 0, 255)


# FIELD NOTE: Outlines: readability is ethics for symbols.
def mask_outline(mask_u8: np.ndarray, thickness: int) -> np.ndarray:
    if thickness <= 0:
        return np.zeros_like(mask_u8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (thickness * 2 + 1, thickness * 2 + 1))
    dil = cv2.dilate(mask_u8, k, iterations=1)
    er = cv2.erode(mask_u8, k, iterations=1)
    return cv2.subtract(dil, er)


# =========================
# Text handling (OPTIONAL)
# =========================

# LUCIDITY: We accept text because language is where risk goes to hide in plain sight.
# LUCIDITY: Not sentiment. Not “vibes.” Structure. Evasion. Passive voice containment.
def looks_like_url(s):
    try:
        u = urlparse(s)
        return u.scheme in ("http", "https") and u.netloc
    except Exception:
        return False


# SHIFT REPORT: URL fetch is opt-in.
# SHIFT REPORT: The instrument should run offline; network makes everything political and brittle.
def fetch_text(src, allow_net):
    if not src:
        return ""

    # FIELD NOTE: “Allow network” is a checkbox that turns into a policy later.
    if looks_like_url(src):
        if not allow_net:
            print("[text] URL provided but --allow-network not set; continuing with empty text.")
            return ""
        try:
            import urllib.request

            req = urllib.request.Request(src, headers={"User-Agent": "nuclear-lucidity"})
            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read()
                # LUCIDITY: Character sets: the quiet chaos behind “global communications.”
                charset = None
                try:
                    charset = r.headers.get_content_charset()
                except Exception:
                    charset = None
                if not charset:
                    charset = "utf-8"
                try:
                    return raw.decode(charset, errors="ignore")
                except Exception:
                    return raw.decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[text] URL fetch failed; continuing with empty text. ({e})")
            return ""

    if os.path.exists(src):
        try:
            return open(src, encoding="utf-8", errors="ignore").read()
        except Exception as e:
            print(f"[text] File read failed; continuing with empty text. ({e})")
            return ""

    # treat as raw
    return src


# INCIDENT LOG: HTML cleanup matters.
# INCIDENT LOG: If you don't strip scripts/styles, you’re “analyzing” CSS and calling it language.
# LUCIDITY: Language laundering is often wrapped in markup. We unwrap it. Quietly. Deterministically.
def strip_html(h: str) -> str:
    if not h:
        return ""

    # FIELD NOTE: Remove the parts designed to manipulate attention, not communicate content.
    h = re.sub(r"(?is)<(script|style|noscript)\b.*?>.*?</\1>", " ", h)
    h = re.sub(r"(?is)<(nav|header|footer|aside)\b.*?>.*?</\1>", " ", h)
    h = re.sub(r"(?is)<!--.*?-->", " ", h)

    # SHIFT REPORT: Preserve paragraph-ish structure before stripping tags.
    h = re.sub(r"(?is)<br\s*/?>", "\n", h)
    h = re.sub(r"(?is)</p\s*>", "\n", h)

    h = re.sub(r"(?is)<[^>]+>", " ", h)
    h = unescape(h)

    # LUCIDITY: Normalize whitespace. Because “we were transparent” is often just spacing and font.
    return re.sub(r"\s+", " ", h).strip()


# LUCIDITY: This is not sentiment analysis. This is institutional posture analysis.
# FIELD NOTE: We only need a weak scalar. We are building a lens, not a courtroom exhibit.
def _analyze_text_bias_impl(text: str, max_chars: int = 50000):
    """
    Returns:
      bias: float in [-1, 1]  ( + => bureaucratic/hedging posture,  - => forceful/assertive posture )
      meta: dict (diagnostic counts)

    LUCIDITY: This is *not* “propaganda detection.” It’s posture detection:
    - hedges, passive voice, minimizers, and reassurance boilerplate raise the bureaucratic side
    - force/commitment language raises the assertive side
    """
    if not text or len(text) < 200:
        return 0.0, {"ok": False, "reason": "too_short"}

    # SHIFT REPORT: Analyze cleaned text. Not scripts. Not cookie banners. Not navigation menus.
    clean = strip_html(text)
    if not clean or len(clean) < 200:
        return 0.0, {"ok": False, "reason": "empty_after_strip"}

    if len(clean) > max_chars:
        clean = clean[:max_chars]

    low = clean.lower()

    # FIELD NOTE: Keep tokens simple and deterministic; no external NLP dependency.
    tokens = re.findall(r"[a-z]{3,}", low)
    n = len(tokens)
    if n < 100:
        return 0.0, {"ok": False, "reason": "too_few_tokens", "n_tokens": n}

    # INCIDENT LOG: The lexicons are intentionally blunt.
    # LUCIDITY: We’re looking for *habits* of language, not a verdict.
    HEDGE = {
        "may","might","could","likely","unlikely","appears","seems","suggests","estimate","estimated","approximately","roughly",
        "possible","potential","uncertain","uncertainty","preliminary","indicative","reportedly","allegedly","generally","typically"
    }
    FORCE = {
        "must","will","shall","require","requires","required","ensure","ensures","guarantee","guarantees","clearly","definitive",
        "certain","certainly","proven","always","never","undeniable","undeniably","commit","committed","mandatory"
    }

    BUREAU = {
        "stakeholder","stakeholders","framework","roadmap","pathway","implementation","governance","compliance","regulatory","consultation",
        "engagement","mitigation","assessment","evaluation","capacity","resilience","sustainable","transition","strategy","strategic",
        "alignment","deliverable","deployment","coordination","oversight","monitoring","process","procedure","protocol","guidelines"
    }
    REASSURE = {
        "safe","safety","strict","stringent","standards","worldclass","world","class","stateoftheart","transparent","transparency",
        "priority","committed","commitment","best","practice","independent","experts","expert","oversight","monitoring","address","concerns",
        "misinformation","unfounded","reassure","reassured","robust"
    }
    MINIMIZE = {
        "manageable","minor","limited","temporary","expected","normal","routine","rare","unlikely","contained","localized","within","threshold",
        "compliant","compliance","acceptable","acceptablelevels","as","planned","on","track"
    }
    VAGUE = {
        "some","several","various","many","few","certain","sometimes","often","significant","appropriate","reasonable","relevant","overall"
    }
    AROUSE = {
        "urgent","immediately","critical","emergency","alarm","warning","severe","catastrophic","devastating","collapse","threat","deadly","danger"
    }

    # LUCIDITY: Passive voice as containment: “it was decided…” (no decider, no accountability).
    passive_hits = 0
    passive_hits += len(re.findall(r"\b(it is|it was|there is|there was|it has been|it had been|it will be)\b", low))
    passive_hits += len(re.findall(r"\b(has been|have been|had been|will be|is being|are being)\b", low))
    passive_hits += len(re.findall(r"\b(was|were|is|are|been|being)\s+[a-z]{3,}ed\b", low))
    passive_hits += len(re.findall(r"\b(is|are|was|were)\s+to\s+be\b", low))

    # FIELD NOTE: Boilerplate phrases (multi-word). Count conservatively.
    PHRASES = (
        "out of an abundance of caution",
        "no immediate danger",
        "no cause for alarm",
        "no evidence of",
        "cannot be ruled out",
        "in accordance with",
        "as a precaution",
        "as part of",
        "stakeholder engagement",
        "within regulatory limits",
        "within acceptable limits",
        "public safety is our priority",
    )
    phrase_hits = 0
    for ph in PHRASES:
        if ph in low:
            # count non-overlapping occurrences
            phrase_hits += low.count(ph)

    hedge = sum(1 for w in tokens if w in HEDGE)
    force = sum(1 for w in tokens if w in FORCE)
    bureau = sum(1 for w in tokens if w in BUREAU)
    reassure = sum(1 for w in tokens if w in REASSURE)
    minimize = sum(1 for w in tokens if w in MINIMIZE)
    vague = sum(1 for w in tokens if w in VAGUE)
    arouse = sum(1 for w in tokens if w in AROUSE)

    # FIELD NOTE: Nominalizations correlate with memo-speak (“implementation”, “evaluation”, “optimization”…).
    nominal = sum(1 for w in tokens if re.search(r"(tion|sion|ment|ance|ence|ity|ization|isation|ability|iveness|ality)$", w))

    # SHIFT REPORT: A single scalar can’t “catch gaslighting.”
    # SHIFT REPORT: But it can push the lens toward revealing where language is doing containment work.
    raw = (
        (hedge - force)
        + 0.65 * bureau
        + 0.50 * passive_hits
        + 0.40 * reassure
        + 0.35 * minimize
        + 0.25 * vague
        + 0.30 * phrase_hits
        + 0.12 * nominal
        - 0.35 * arouse
    )

    # LUCIDITY: Scale is tunable; keep it bounded so the lens doesn’t turn into a strobe.
    bias = float(clamp((raw / max(1.0, float(n))) * 24.0, -1.0, 1.0))

    meta = {
        "ok": True,
        "n_tokens": int(n),
        "hedge": int(hedge),
        "force": int(force),
        "bureau": int(bureau),
        "reassure": int(reassure),
        "minimize": int(minimize),
        "vague": int(vague),
        "arouse": int(arouse),
        "passive_hits": int(passive_hits),
        "phrase_hits": int(phrase_hits),
        "nominal": int(nominal),
        "raw": float(raw),
        "bias": float(bias),
    }
    return bias, meta


# LUCIDITY: Public wrapper: old signature, new guts.
def analyze_text_bias(text):
    """
    Returns a bias scalar in [-1, 1]
    Positive => more hedging/bureaucratic
    Negative => more forceful/assertive
    """
    bias, _ = _analyze_text_bias_impl(text)
    return bias

# FIELD NOTE: Entropy proxy is offline-safe.
# LUCIDITY: We’re not “detecting truth.” We’re detecting heterogeneity—where narratives splice languages, scripts, and boilerplate.
def _shannon_entropy_probs(p: np.ndarray) -> float:
    p = p[p > 0]
    if p.size == 0:
        return 0.0
    return float(-np.sum(p * np.log2(p)))


# FIELD NOTE: Minimal stopword sets to approximate code-switching *within* Latin script.
# SHIFT REPORT: This is intentionally tiny (no external language ID library).
_STOPWORDS = {
    "en": {
        "the","and","for","that","with","this","from","have","has","had","not","are","was","were","will","shall","their","they","them","your","you","our","we","which","into","than","also","been","being","about","over","under"
    },
    "es": {
        "que","para","con","por","como","pero","porque","cuando","donde","desde","hasta","entre","sobre","todo","también","tambien","esta","este","estos","estas","fue","han","ser","sus","más","mas","sin","muy","cada","otro","otra"
    },
    "fr": {
        "que","pour","avec","dans","sur","pas","plus","par","comme","mais","entre","aussi","été","ete","être","etre","leurs","sans","tout","toute","tous","cette","ces","est","sont","été","ete","afin","depuis"
    },
    "de": {
        "und","der","die","das","den","von","mit","für","fur","nicht","dass","wie","auch","sind","war","waren","wird","werden","eine","einen","einem","einer","durch","über","uber","unter","diese","dieser","dieses"
    },
    "it": {
        "che","per","con","come","non","sono","una","uno","della","delle","degli","dall","dallo","dalla","nel","nella","nelle","sul","sulla","sulle","anche","più","piu","questa","questo","questi","queste","essere","stato"
    },
    "pt": {
        "que","para","com","não","nao","por","como","mas","entre","sobre","também","tambem","esta","este","estes","estas","foi","são","sao","ser","seus","suas","mais","muito","cada","outro","outra","quando","onde","desde","até","ate"
    },
    "pl": {
        "który","ktory","która","ktora","które","ktore","których","ktorych","oraz","ponieważ","poniewaz","przez","będzie","bedzie","jest","było","bylo","były","byly","się","sie","nie","także","takze","bardzo","wtedy","nawet","może","moze","tylko","zawsze"
    },
    "nl": {
        "dat","niet","voor","met","van","zijn","was","waren","wordt","worden","ook","maar","zoals","tussen","over","onder","deze","dit","die","een","naar","door","geen","meer","minder","welke","wel","samen","zonder","omdat"
    },
}


def _text_language_entropy_impl(text: str, max_chars: int = 40000):
    """
    Offline-safe proxy for "entropy between languages / registers".

    Components:
    1) Script-mix entropy (Latin/Cyrillic/Arabic/Han/etc.) -> 0..1
    2) Stopword language-mix entropy (EN/ES/FR/DE/IT/PT/PL/NL) -> 0..1   (captures code-switching within Latin script)
    3) UTF-8 byte entropy -> 0..1
    4) Boilerplate / repetition score via zlib compressibility -> 0..1  (high means more repetitive / templated)

    Returns:
      score: 0..1 (higher => more heterogeneous / laundered / mixed-signal text surface)
      meta: dict (diagnostic)
    """
    if not text:
        return 0.0, {"ok": False, "reason": "empty"}

    t = strip_html(text)
    if not t:
        return 0.0, {"ok": False, "reason": "empty_after_strip"}

    # FIELD NOTE: Bound work for very long pages.
    if len(t) > max_chars:
        t = t[:max_chars]

    # ---- Script bucket counts (very fast range checks)
    buckets = {
        "latin": 0,
        "cyrillic": 0,
        "greek": 0,
        "arabic": 0,
        "hebrew": 0,
        "devanagari": 0,
        "han": 0,
        "hiragana": 0,
        "katakana": 0,
        "hangul": 0,
        "thai": 0,
        "other": 0,
    }

    # INCIDENT LOG: Counting scripts is counting context collisions.
    for ch in t:
        o = ord(ch)

        # ignore whitespace / digits / basic punctuation
        if ch.isspace() or ch.isdigit():
            continue
        if 0x21 <= o <= 0x2F or 0x3A <= o <= 0x40 or 0x5B <= o <= 0x60 or 0x7B <= o <= 0x7E:
            continue

        if (0x0041 <= o <= 0x024F) or (0x1E00 <= o <= 0x1EFF):
            buckets["latin"] += 1
        elif 0x0400 <= o <= 0x052F:
            buckets["cyrillic"] += 1
        elif 0x0370 <= o <= 0x03FF:
            buckets["greek"] += 1
        elif (0x0600 <= o <= 0x06FF) or (0x0750 <= o <= 0x077F) or (0x08A0 <= o <= 0x08FF):
            buckets["arabic"] += 1
        elif 0x0590 <= o <= 0x05FF:
            buckets["hebrew"] += 1
        elif 0x0900 <= o <= 0x097F:
            buckets["devanagari"] += 1
        elif (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF):
            buckets["han"] += 1
        elif 0x3040 <= o <= 0x309F:
            buckets["hiragana"] += 1
        elif 0x30A0 <= o <= 0x30FF:
            buckets["katakana"] += 1
        elif (0xAC00 <= o <= 0xD7AF) or (0x1100 <= o <= 0x11FF):
            buckets["hangul"] += 1
        elif 0x0E00 <= o <= 0x0E7F:
            buckets["thai"] += 1
        else:
            buckets["other"] += 1

    counts = np.array([v for v in buckets.values()], dtype=np.float32)
    total = float(counts.sum())
    if total < 100:
        script_entropy = 0.0
    else:
        p = counts / (total + 1e-9)
        H = _shannon_entropy_probs(p)
        Hmax = math.log2(len(buckets))
        script_entropy = float(clamp(H / (Hmax + 1e-9), 0.0, 1.0))

    # ---- Byte entropy (0..1)
    b = t.encode("utf-8", errors="ignore")
    if len(b) < 256:
        byte_entropy = 0.0
    else:
        arr = np.frombuffer(b, dtype=np.uint8)
        hist = np.bincount(arr, minlength=256).astype(np.float32)
        p = hist / (hist.sum() + 1e-9)
        H = _shannon_entropy_probs(p)  # 0..8
        byte_entropy = float(clamp(H / 8.0, 0.0, 1.0))

    # ---- Stopword language-mix entropy (0..1)
    # FIELD NOTE: Only meaningful when we have enough stopword hits.
    words = re.findall(r"[^\W\d_]+", t.casefold(), flags=re.UNICODE)
    lang_hits = {k: 0 for k in _STOPWORDS.keys()}
    for w in words:
        if len(w) < 2 or len(w) > 24:
            continue
        for lang, sw in _STOPWORDS.items():
            if w in sw:
                lang_hits[lang] += 1

    hit_counts = np.array(list(lang_hits.values()), dtype=np.float32)
    hit_total = float(hit_counts.sum())
    if hit_total < 40:
        stop_entropy = 0.0
    else:
        p = hit_counts / (hit_total + 1e-9)
        H = _shannon_entropy_probs(p)
        Hmax = math.log2(len(lang_hits))
        stop_entropy = float(clamp(H / (Hmax + 1e-9), 0.0, 1.0))

    # ---- Boilerplate / repetition score (0..1) from compressibility
    # LUCIDITY: The more templated the text, the easier it compresses.
    if len(b) < 1024:
        boilerplate = 0.0
        comp_ratio = 1.0
    else:
        comp = zlib.compress(b, level=9)
        comp_ratio = float(len(comp)) / float(len(b) + 1e-9)  # lower => more repetitive
        # Map common natural-text ratios (~0.30–0.55) into a 0..1 "boilerplate" score.
        boilerplate = float(clamp((0.58 - comp_ratio) / 0.32, 0.0, 1.0))

    # LUCIDITY: Combine. “Mixed signal” can be multilingual, multi-script, or just templated reassurance.
    mix_entropy = float(clamp(0.50 * script_entropy + 0.20 * byte_entropy + 0.30 * stop_entropy, 0.0, 1.0))
    score = float(clamp(0.60 * mix_entropy + 0.40 * boilerplate, 0.0, 1.0))

    meta = {
        "ok": True,
        "script_entropy": float(script_entropy),
        "byte_entropy": float(byte_entropy),
        "stop_entropy": float(stop_entropy),
        "boilerplate": float(boilerplate),
        "zlib_ratio": float(comp_ratio),
        "mix_entropy": float(mix_entropy),
        "score": float(score),
        "lang_hits": {k: int(v) for k, v in lang_hits.items()},
    }
    return score, meta


# SHIFT REPORT: Public wrapper: keep old signature.
def text_language_entropy(text: str, max_chars: int = 40000) -> float:
    score, _ = _text_language_entropy_impl(text, max_chars=max_chars)
    return score

# =========================
# Audio muxing
# =========================

# SHIFT REPORT: The glossy deliverable must have audio.
# SHIFT REPORT: Otherwise someone will call it “silent” and mean “safe.”
def try_mux_audio_ffmpeg(video_silent_path: str, audio_path: str, out_path: str) -> bool:
    """Mux audio into MP4 using ffmpeg. Returns True on success, False on failure."""
    try:
        ff = shutil.which("ffmpeg")
        if not ff:
            return False

        # FIELD NOTE: Copy video stream, encode audio to AAC, cut to shortest. Practical, not sacred.
        cmd = [
            ff,
            "-y",
            "-i",
            video_silent_path,
            "-i",
            audio_path,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            out_path,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


# =========================
# Symbol (radiation trefoil)
# =========================

# LUCIDITY: We do not change the symbol.
# LUCIDITY: You don’t “rebrand” a warning label into something friendlier without telling on yourself.
def draw_trefoil(mask, cx, cy, r, rot_deg):
    """Draw a stylized radiation trefoil into a mask (white=shape)."""
    for ang in (90, 210, 330):
        start = (ang + rot_deg) - 31
        end = (ang + rot_deg) + 31
        cv2.ellipse(mask, (cx, cy), (r, r), 0.0, start, end, 255, -1, lineType=cv2.LINE_AA)
        cv2.ellipse(mask, (cx, cy), (int(r * 0.43), int(r * 0.43)), 0.0, start, end, 0, -1, lineType=cv2.LINE_AA)

    cv2.circle(mask, (cx, cy), int(r * 0.19), 0, -1, lineType=cv2.LINE_AA)
    cv2.circle(mask, (cx, cy), int(r * 0.075), 255, -1, lineType=cv2.LINE_AA)


# FIELD NOTE: Per-blade mask exists for WOW mode.
# FIELD NOTE: Same symbol, more channels. No circus tricks.
def draw_trefoil_blade(mask, cx, cy, r, rot_deg, blade_ang_deg):
    """Draw a single trefoil blade into mask (white=shape)."""
    start = (blade_ang_deg + rot_deg) - 31
    end = (blade_ang_deg + rot_deg) + 31
    cv2.ellipse(mask, (cx, cy), (r, r), 0.0, start, end, 255, -1, lineType=cv2.LINE_AA)
    cv2.ellipse(mask, (cx, cy), (int(r * 0.43), int(r * 0.43)), 0.0, start, end, 0, -1, lineType=cv2.LINE_AA)
    # carve the center hole so per-blade glow doesn't fill the core
    cv2.circle(mask, (cx, cy), int(r * 0.19), 0, -1, lineType=cv2.LINE_AA)


# =========================
# Main
# =========================

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", default="output.mp4")

    ap.add_argument("--text", default=None)
    ap.add_argument("--allow-network", action="store_true")

    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)

    # Both supported; preview-seconds is alias for duration
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--preview-seconds", type=float, default=None)

    # mux controls
    ap.add_argument("--no-mux", action="store_true", help="Skip audio muxing (leave output silent).")
    ap.add_argument("--keep-silent", action="store_true", help="Keep the intermediate .silent.mp4 when muxing.")

    # text entropy controls
    ap.add_argument(
        "--text-entropy-strength",
        type=float,
        default=0.35,
        help="0..1. Extra detector sensitivity from cross-language entropy (VISIBILITY ONLY; never physics). Default 0.35.",
    )
    ap.add_argument(
        "--text-lens-strength",
        type=float,
        default=1.0,
        help="0..3. Strength of text→visibility coupling (0 disables). Default 1.0.",
    )
    # FIELD NOTE: Optional diagnostic readout for text metrics (no visual change).
    ap.add_argument(
        "--text-debug",
        action="store_true",
        help="Print detailed text metric breakdown (bias + entropy components).",
    )


    # palette controls
    ap.add_argument(
        "--palette",
        choices=["auto", "classic", "fluid"],
        default="auto",
        help="Color mapping. auto=classic when no text, fluid when text present. classic=baseline HSV. fluid=wide & smooth.",
    )

    # wow controls (additive, off by default)
    ap.add_argument("--wow", action="store_true", help="Enable extra demoscene-style layers (off by default).")
    ap.add_argument(
        "--wow-strength",
        type=float,
        default=1.0,
        help="0..3. Strength of wow layers (only when --wow). Default 1.0.",
    )
    ap.add_argument(
        "--wow-bloom-strength",
        type=float,
        default=1.0,
        help="0..3. Strength of wow bloom/trail (only when --wow). Default 1.0.",
    )

    args = ap.parse_args()

    # Normalize duration
    limit_seconds = args.preview_seconds if args.preview_seconds is not None else args.duration

    # ---- Load audio
    # SHIFT REPORT: Audio is weather. It owns time.
    # SHIFT REPORT: Everything else gets to be a lens, a dye, or a polite illusion.
    y, sr = librosa.load(args.audio, sr=None, mono=True)
    hop = 1024
    fps = float(sr) / float(hop)

    n_fft = 2048
    S = np.abs(librosa.stft(y, n_fft=n_fft, hop_length=hop)).astype(np.float32)
    total_frames = S.shape[1]

    frames = total_frames
    if limit_seconds:
        frames = min(total_frames, int(limit_seconds * fps))

    # Precompute frequency bins
    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft).astype(np.float32)

    # RMS
    # LUCIDITY: RMS is the “how loud is the room” scalar. Not nuance, just weather pressure.
    rms = ema(norm(librosa.feature.rms(y=y, hop_length=hop)[0].astype(np.float32)), 0.01)

    # Bands
    bass_band = (freqs >= 20) & (freqs < 200)
    mid_band = (freqs >= 600) & (freqs < 2000)
    air_band = (freqs >= 2000) & (freqs < 12000)

    bass_raw = np.mean(S[bass_band, :], axis=0) if np.any(bass_band) else np.zeros(total_frames, dtype=np.float32)
    mid_raw = np.mean(S[mid_band, :], axis=0) if np.any(mid_band) else np.zeros(total_frames, dtype=np.float32)
    air_raw = np.mean(S[air_band, :], axis=0) if np.any(air_band) else np.zeros(total_frames, dtype=np.float32)

    # INCIDENT LOG: Smoothing is where we prevent flicker and preserve intent.
    bass = ema(norm(bass_raw), 0.02)
    mid = ema(norm(mid_raw), 0.02)
    air = ema(norm(air_raw), 0.03)

    # Onset
    # FIELD NOTE: Onset is not “events.” It’s impacts—shock absorbed into continuous motion.
    onset_raw = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop).astype(np.float32)
    onset = ema(norm(onset_raw), 0.03)

    # ---- Text signals (optional; VISIBILITY LENS ONLY — never physics)
    # LUCIDITY: Text is not a force acting on the simulation.
    # LUCIDITY: Text is a calibration layer: “what are we allowed to see today?”
    text = fetch_text(args.text, args.allow_network)

    # FIELD NOTE: We compute metrics once. No per-frame text processing.
    # LUCIDITY: The lens gets a calibration, not a timeline.
    bias_meta = None
    if text and getattr(args, "text_debug", False):
        text_bias, bias_meta = _analyze_text_bias_impl(text)
    else:
        text_bias = analyze_text_bias(text)  # [-1,1]  (+) bureaucratic/hedging, (-) forceful/expressive

    ent_strength = clamp(float(args.text_entropy_strength), 0.0, 1.0)
    lens_strength = clamp(float(args.text_lens_strength), 0.0, 3.0)

    lang_entropy = 0.0
    entropy_meta = None
    if text and (ent_strength > 1e-6 or getattr(args, "text_debug", False)):
        if getattr(args, "text_debug", False):
            lang_entropy, entropy_meta = _text_language_entropy_impl(text)  # 0..1
        else:
            lang_entropy = text_language_entropy(text)  # 0..1

    if text and getattr(args, "text_debug", False):
        # SHIFT REPORT: Diagnostic printout (numbers only). No extra randomness. No new behavior.
        try:
            if bias_meta and bias_meta.get("ok", False):
                print(
                    "[text-debug] bias meta:",
                    f"tokens={bias_meta.get('n_tokens', 0)}",
                    f"hedge={bias_meta.get('hedge', 0)} force={bias_meta.get('force', 0)}",
                    f"bureau={bias_meta.get('bureau', 0)} passive={bias_meta.get('passive_hits', 0)}",
                    f"reassure={bias_meta.get('reassure', 0)} minimize={bias_meta.get('minimize', 0)}",
                    f"phrases={bias_meta.get('phrase_hits', 0)} nominal={bias_meta.get('nominal', 0)}",
                    f"raw={bias_meta.get('raw', 0.0):.1f}",
                )
            if entropy_meta and entropy_meta.get("ok", False):
                print(
                    "[text-debug] entropy meta:",
                    f"script={entropy_meta.get('script_entropy', 0.0):.3f}",
                    f"stopword_mix={entropy_meta.get('stop_entropy', 0.0):.3f}",
                    f"byte={entropy_meta.get('byte_entropy', 0.0):.3f}",
                    f"boilerplate={entropy_meta.get('boilerplate', 0.0):.3f}",
                    f"zlib_ratio={entropy_meta.get('zlib_ratio', 0.0):.3f}",
                    f"mix={entropy_meta.get('mix_entropy', 0.0):.3f}",
                    f"score={entropy_meta.get('score', 0.0):.3f}",
                )
        except Exception:
            pass
# IMPORTANT (non-negotiable):
    # The *simulation* must be identical across text runs.
    # Text changes ONLY the readout (visibility), never the physics.
    field_decay_mul = 0.985  # baseline
    noise_mul = 1.0  # baseline

    lens_active = bool(text) and (lens_strength > 1e-6)

    # Detector-style visibility controls (constant for the full render)
    # Bureaucratic => increase detector sensitivity (reveal micro gradients).
    # Expressive => preserve coherence (reduce artificial amplification).
    det_sense = 0.0  # 0..~4
    det_cohere = 0.0  # 0..~4
    det_entropy = 0.0  # 0..1
    if lens_active:
        det_entropy = clamp(lang_entropy * ent_strength, 0.0, 1.0)

        # SHIFT REPORT: Any non-empty text gets a non-zero lens magnitude.
        # SHIFT REPORT: Otherwise “the memo did nothing” and the memo wins again.
        det_mag = clamp(lens_strength * (0.85 + 1.90 * abs(float(text_bias)) + 1.35 * det_entropy), 0.0, 4.0)

        if text_bias >= 0.0:
            det_sense = det_mag
            det_cohere = clamp(lens_strength * (0.10 + 0.65 * det_entropy), 0.0, 2.2)
        else:
            det_cohere = det_mag
            det_sense = clamp(lens_strength * (0.10 + 0.65 * det_entropy), 0.0, 2.2)

    if text:
        print(
            f"[text] bias={text_bias:+.3f}  lang_entropy={lang_entropy:.3f}  "
            f"lens_strength={lens_strength:.2f}  entropy_strength={ent_strength:.2f}  "
            f"det_sense={det_sense:.3f} det_cohere={det_cohere:.3f} det_entropy={det_entropy:.3f}"
        )

    # ---- Video writer (silent intermediate if muxing)
    do_mux = not args.no_mux
    out_path = args.out
    silent_path = out_path + ".silent.mp4" if do_mux else out_path

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    vw = cv2.VideoWriter(silent_path, fourcc, fps, (args.width, args.height))
    if not vw.isOpened():
        raise RuntimeError("VideoWriter failed to open. Try installing codecs or a different fourcc.")

    cx, cy = args.width // 2, args.height // 2
    W, H = args.width, args.height
    gridx, gridy = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))

    # -------------------------
    # Text lens textures (VISIBILITY ONLY; deterministic from text)
    # -------------------------
    # LUCIDITY: Deterministic lens textures: no per-frame randomness, no “mystical” drift.
    # LUCIDITY: FOIA-friendly: same input, same lens. No surprises. (Only consequences.)
    lens_map_a = None  # very low frequency sensitivity field
    lens_map_b = None  # mid frequency hue/sensitivity field
    lens_grain = None  # fine sensor grain (static)
    if lens_active:
        try:
            seed = zlib.adler32(strip_html(text).encode("utf-8", errors="ignore")) & 0xFFFFFFFF
        except Exception:
            seed = 0
        lrng = np.random.default_rng((seed ^ 0xC0FFEE) & 0xFFFFFFFF)
        lens_map_a = norm(cv2.GaussianBlur(lrng.random((H, W), dtype=np.float32), (0, 0), 28.0))
        lens_map_b = norm(cv2.GaussianBlur(lrng.random((H, W), dtype=np.float32), (0, 0), 12.0))
        lens_grain = norm(cv2.GaussianBlur(lrng.random((H, W), dtype=np.float32), (0, 0), 1.1))

    # Field state
    rng = np.random.default_rng(0)
    field = rng.random((H, W), dtype=np.float32)

    # Prealloc masks/layers (keeps things fast)
    trefoil_mask = np.zeros((H, W), np.uint8)
    ring_layer = np.zeros((H, W, 3), np.uint8)
    hsv_img = np.empty((H, W, 3), dtype=np.uint8)

    # Spectrum ring setup (oscillations)
    # FIELD NOTE: The ring is a seismograph for the audible atmosphere.
    N_RING = 360
    FREQ_MIN = 30.0
    FREQ_MAX = 12000.0
    ring_freqs = np.logspace(np.log10(FREQ_MIN), np.log10(FREQ_MAX), N_RING).astype(np.float32)
    ring_angles = np.linspace(0.0, 2.0 * np.pi, N_RING, endpoint=False).astype(np.float32)
    ring_cos = np.cos(ring_angles)
    ring_sin = np.sin(ring_angles)
    ring_prev = np.zeros((N_RING,), dtype=np.float32)

    # -------------------------
    # Wow layer setup (additive, off by default)
    # -------------------------
    # SHIFT REPORT: WOW is the demoscene grin.
    # SHIFT REPORT: It’s decorative power—still bounded, still anchored, still safe.
    wow_active = bool(args.wow) and (clamp(float(args.wow_strength), 0.0, 3.0) > 1e-6)
    wow_strength = clamp(float(args.wow_strength), 0.0, 3.0) if wow_active else 0.0
    wow_bloom_strength = clamp(float(args.wow_bloom_strength), 0.0, 3.0) if wow_active else 0.0

    # Palette mode (auto keeps baseline identical when no text).
    palette_mode = str(args.palette).lower()
    if palette_mode == "auto":
        palette_mode = "fluid" if lens_active else "classic"
    if palette_mode not in ("classic", "fluid"):
        palette_mode = "classic"
    if text or wow_active:
        print(f"[palette] mode={palette_mode}")

    # Extra symbol/ring layers (allocated only if wow is enabled; baseline stays identical otherwise)
    blade_masks = None
    bass_ring_mask = None
    tick_mask = None
    dot_mask = None
    sym_ring_mask = None
    sweep_mask = None

    # Tick ring geometry (only if wow)
    N_TICKS = 0
    tick_cos0 = None
    tick_sin0 = None
    tick_phase = 0.0

    # State for more expressive wow-symbol motion (only updated when --wow is enabled)
    shock_state = 0.0  # smoothed onset "kick"
    sweep_phase = 0.0  # scanner highlight phase (radians)
    bass_phase = 0.0  # bass ring lobe phase (wow)
    tick_tw_phase = 0.0  # tick shimmer phase (wow)

    # Fixed per-blade phases (deterministic; avoids any RNG consumption)
    blade_phase = (0.00, 2.15, 4.25)
    blade_phase2 = (1.35, 3.55, 5.65)

    # Smoothed control states for wow layers
    wow_bass_state = 0.0
    wow_mid_state = 0.0
    wow_air_state = 0.0

    if wow_active:
        blade_masks = [np.zeros((H, W), np.uint8) for _ in range(3)]
        bass_ring_mask = np.zeros((H, W), np.uint8)
        tick_mask = np.zeros((H, W), np.uint8)
        dot_mask = np.zeros((H, W), np.uint8)
        sym_ring_mask = np.zeros((H, W), np.uint8)
        sweep_mask = np.zeros((H, W), np.uint8)

        N_TICKS = 96
        tick_angles = np.linspace(0.0, 2.0 * np.pi, N_TICKS, endpoint=False).astype(np.float32)
        tick_cos0 = np.cos(tick_angles).astype(np.float32)
        tick_sin0 = np.sin(tick_angles).astype(np.float32)

    # -------------------------
    # Wow bloom / trail buffer (only if wow is enabled)
    # -------------------------
    # FIELD NOTE: Bloom is the afterimage of accountability.
    # FIELD NOTE: Not a flash. A persistence. A stain that refuses to be called “temporary.”
    bloom_buf = None
    if wow_active and (wow_bloom_strength > 1e-6):
        bloom_buf = np.zeros((H, W, 3), np.float32)

    # -------------------------
    # Progress indicator (single-line bar)
    # -------------------------
    # SHIFT REPORT: Progress bars are morale infrastructure.
    # SHIFT REPORT: “Something is happening” is sometimes all you get at 03:12.
    _pb_last = 0.0
    _pb_width = 28

    for i in range(frames):
        b = float(bass[i]) if i < len(bass) else 0.0
        m = float(mid[i]) if i < len(mid) else 0.0
        a = float(air[i]) if i < len(air) else 0.0
        r = float(rms[i]) if i < len(rms) else 0.0
        o = float(onset[i]) if i < len(onset) else 0.0

        # wow control smoothing (extra safety to avoid flicker; does not affect baseline when wow is off)
        if wow_active:
            # LUCIDITY: We smooth the hype. Nobody needs a strobe.
            wow_bass_state += 0.140 * (b - wow_bass_state)
            wow_mid_state += 0.160 * (m - wow_mid_state)
            wow_air_state += 0.200 * (a - wow_air_state)

        # progress bar (no ETA; just % and frame count)
        _now = time.time()
        if (i == 0) or (i == frames - 1) or (_now - _pb_last >= 0.25):
            _pct = (i + 1) / max(1, frames)
            _filled = int(_pb_width * _pct)
            _bar = "#" * _filled + "-" * (_pb_width - _filled)
            sys.stdout.write(f"\rRendering [{_bar}] {100.0*_pct:6.2f}%  ({i+1}/{frames})")
            sys.stdout.flush()
            _pb_last = _now

        # A simple "intensity" scalar (kept stable / non-stroby)
        intensity = clamp(0.55 * r + 0.30 * b + 0.15 * o, 0.0, 1.0)

        # -------------------------
        # Background evolution
        # -------------------------
        # LUCIDITY: Weather passes through geology.
        # LUCIDITY: The field is weather. Text is the instrument settings.
        field *= field_decay_mul

        # turbulence injection (mid-range + intensity)
        # INCIDENT LOG: turbulence is “what happens when you press the system and call it stable.”
        field += (
            (0.02 * noise_mul)
            * rng.standard_normal((H, W), dtype=np.float32)
            * (0.25 + 0.9 * m)
            * (0.70 + 0.60 * intensity)
        )

        gx = cv2.Sobel(field, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(field, cv2.CV_32F, 0, 1, ksize=3)

        warp = 40.0 + 140.0 * (b ** 1.1) + 80.0 * o
        # SHIFT REPORT: warp is audio-only. Text does not touch this. Ever.

        mapx = (gridx + gx * warp).astype(np.float32)
        mapy = (gridy + gy * warp).astype(np.float32)
        field = cv2.remap(field, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)

        field = norm(field)

        # -------------------------
        # Text lens + background color (visibility only; never physics)
        # -------------------------
        field_vis = field
        edge = None
        micro = None
        contour = None
        gxv = None
        gyv = None

        if lens_active:
            # FIELD NOTE: Expressive/coherent => smoother readout (lower artificial amplification).
            if det_cohere > 1e-6:
                sigma_smooth = clamp(0.8 + 2.4 * det_cohere, 0.8, 8.5)
                field_vis = cv2.GaussianBlur(field_vis, (0, 0), sigma_smooth)

            # INCIDENT LOG: Multi-scale bandpass = “what the brochure didn’t show you.”
            blur1 = cv2.GaussianBlur(field, (0, 0), 1.0)
            blur2 = cv2.GaussianBlur(field, (0, 0), 3.5)
            blur3 = cv2.GaussianBlur(field, (0, 0), 8.5)

            hp1 = field - blur1  # finest detail
            hp2 = blur1 - blur2  # mid micro-structure
            hp3 = blur2 - blur3  # coarser structure

            # LUCIDITY: Gain modulation is the “calibration sticker” slapped on the instrument.
            gain_mod = 1.0
            if lens_map_a is not None:
                gain_mod = 1.0 + 0.85 * det_entropy * ((lens_map_a - 0.5) * 2.0)
                gain_mod = np.clip(gain_mod, 0.35, 1.85).astype(np.float32)

            gain1 = (0.90 * det_sense + 0.65 * det_entropy)
            gain2 = (0.70 * det_sense + 0.50 * det_entropy)
            gain3 = (0.38 * det_sense + 0.30 * det_entropy)

            if (gain1 + gain2 + gain3) > 1e-6:
                field_vis = np.clip(field_vis + gain_mod * (gain1 * hp1 + gain2 * hp2 + gain3 * hp3), 0.0, 1.0)

            # SHIFT REPORT: Contrast is “instrument gain,” not reality changing.
            contrast = clamp(1.0 + 1.10 * det_sense - 0.85 * det_cohere + 0.55 * det_entropy, 0.45, 3.20)
            if abs(contrast - 1.0) > 1e-3:
                field_vis = np.clip(0.5 + (field_vis - 0.5) * contrast, 0.0, 1.0)

            # INCIDENT LOG: Gradient magnitude = edges = the cracks you can’t unsee once highlighted.
            gxv = cv2.Sobel(field, cv2.CV_32F, 1, 0, ksize=3)
            gyv = cv2.Sobel(field, cv2.CV_32F, 0, 1, ksize=3)
            grad = np.sqrt(gxv * gxv + gyv * gyv)

            edge_scale = (5.2 + 8.0 * det_sense)
            if lens_map_a is not None:
                edge = np.clip(grad * edge_scale * gain_mod, 0.0, 1.0)
            else:
                edge = np.clip(grad * edge_scale, 0.0, 1.0)

            # FIELD NOTE: Micro-variance proxy, multi-scale.
            micro = np.clip(
                np.abs(hp1) * (6.8 + 6.0 * det_sense)
                + np.abs(hp2) * (4.2 + 3.5 * det_sense)
                + np.abs(hp3) * (2.0 + 1.8 * det_sense),
                0.0,
                1.0,
            )

            # [REDACTED]: “Noise floor” is just the name we give to inconvenient detail.
            if lens_grain is not None:
                grain_amp = clamp(0.12 * det_sense + 0.10 * det_entropy, 0.0, 1.0)
                micro = np.clip(micro + grain_amp * (lens_grain - 0.5), 0.0, 1.0)

            # SHIFT REPORT: Contours are seismograph lines.
            # SHIFT REPORT: Bureaucratic language turns the sensitivity knob up.
            if det_sense > 0.10:
                levels = int(clamp(14 + 70.0 * det_sense + 40.0 * det_entropy, 12, 160))
                q = np.floor(field * float(levels)).astype(np.uint8)
                k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
                edges_u8 = cv2.morphologyEx(q, cv2.MORPH_GRADIENT, k)
                edges_u8 = (edges_u8 > 0).astype(np.uint8) * 255
                edges_u8 = cv2.GaussianBlur(edges_u8, (0, 0), 0.9 + 2.8 * det_sense + 1.6 * det_entropy)
                contour = edges_u8.astype(np.float32) / 255.0

        # -------------------------
        # Background color mapping
        # -------------------------
        if (not lens_active) and (palette_mode == "classic"):
            # FIELD NOTE: Baseline path: fast and stable when text is absent.
            hue_span = (18.0 + 18.0 * intensity)
            h = 62.0 + hue_span * (field_vis * 2.0 - 1.0)

            s_base = 155.0 + 80.0 * m + 25.0 * a
            v_base = 18.0 + 225.0 * (field_vis ** (1.1 + 0.35 * intensity))

            hsv_img[..., 0] = (h % 180.0).astype(np.uint8)
            hsv_img[..., 1] = np.uint8(np.clip(s_base, 0, 255))  # scalar broadcast
            hsv_img[..., 2] = np.clip(v_base, 0, 255).astype(np.uint8)
        else:
            span_mul = 1.0
            if lens_active:
                # LUCIDITY: When language hedges, the instrument “looks harder.”
                span_mul = clamp(1.0 + 0.85 * det_sense - 0.55 * det_cohere + 0.35 * det_entropy, 0.55, 2.80)

            hue_span = (18.0 + 18.0 * intensity) * span_mul
            h_classic = 62.0 + hue_span * (field_vis * 2.0 - 1.0)

            s_base = 155.0 + 80.0 * m + 25.0 * a
            v_base = 18.0 + 225.0 * (field_vis ** (1.1 + 0.35 * intensity))

            # Build S/V arrays (text lens overlays when active)
            if lens_active:
                damp = clamp(1.0 - 0.55 * det_cohere, 0.12, 1.0)

                edge_gain = damp * (1.55 * det_sense + 1.05 * det_entropy)
                micro_gain = damp * (1.25 * det_sense + 0.85 * det_entropy)
                contour_gain = damp * (1.75 * det_sense + 1.10 * det_entropy)

                # FIELD NOTE: Spatial modulation = subconscious “instrument calibration sticker.”
                if lens_map_b is not None:
                    mod2 = 1.0 + 0.55 * det_entropy * ((lens_map_b - 0.5) * 2.0)
                    mod2 = np.clip(mod2, 0.45, 1.55).astype(np.float32)
                else:
                    mod2 = 1.0

                s_img = s_base * (1.0 + 0.22 * det_sense - 0.32 * det_cohere)
                if edge is not None:
                    s_img = s_img + (140.0 * edge_gain) * (edge * mod2)
                if micro is not None:
                    s_img = s_img + (95.0 * micro_gain) * (micro * mod2)
                if contour is not None:
                    s_img = s_img + (135.0 * contour_gain) * (contour * mod2)
                s_img = np.clip(s_img, 0.0, 255.0)

                v_img = v_base * (1.0 - 0.12 * det_cohere)
                if edge is not None:
                    v_img = v_img + (170.0 * edge_gain) * (edge * mod2)
                if micro is not None:
                    v_img = v_img + (115.0 * micro_gain) * (micro * mod2)
                if contour is not None:
                    v_img = v_img + (165.0 * contour_gain) * (contour * mod2)
                v_img = np.clip(v_img, 0.0, 255.0)
            else:
                # no text lens: build S/V arrays only if we need them (fluid palette)
                s_img = np.full((H, W), float(np.clip(s_base, 0.0, 255.0)), dtype=np.float32)
                v_img = np.clip(v_base, 0.0, 255.0).astype(np.float32)

            if palette_mode == "classic":
                hsv_img[..., 0] = (h_classic % 180.0).astype(np.uint8)
                if lens_active:
                    hsv_img[..., 1] = s_img.astype(np.uint8)
                    hsv_img[..., 2] = v_img.astype(np.uint8)
                else:
                    hsv_img[..., 1] = np.uint8(np.clip(s_base, 0, 255))
                    hsv_img[..., 2] = np.clip(v_base, 0, 255).astype(np.uint8)
            else:
                # -------------------------
                # Fluid palette (wide hue + smooth chroma)
                # -------------------------
                # LUCIDITY: Fluid palette is the “widen the story, smooth the edges” aesthetic.
                # LUCIDITY: Because if it looks jagged, people call it “alarmist.”
                macro_sigma = 2.2 + (2.0 * det_cohere if lens_active else 0.6)
                macro = cv2.GaussianBlur(field_vis, (0, 0), macro_sigma)

                edge_b = 0.5
                micro_b = 0.5
                if edge is not None:
                    edge_b = cv2.GaussianBlur(edge.astype(np.float32), (0, 0), 1.2 + 1.0 * det_cohere)
                if micro is not None:
                    micro_b = cv2.GaussianBlur(micro.astype(np.float32), (0, 0), 1.0 + 0.8 * det_cohere)

                lens_hf = 0.0
                if lens_map_b is not None:
                    lens_hf = ((lens_map_b - 0.5) * 2.0).astype(np.float32)

                orient = 0.0
                if lens_active and (gxv is not None) and (gyv is not None):
                    theta = np.arctan2(gyv, gxv).astype(np.float32)
                    orient = np.sin(theta * 3.0 + 0.8 * np.sin(theta * 1.7)).astype(np.float32)
                    orient = cv2.GaussianBlur(orient, (0, 0), 1.4 + 1.2 * det_cohere)

                h_center = 70.0 + 12.0 * math.sin(0.0022 * i + 2.0 * intensity + 1.5 * a) + 18.0 * (a - 0.5)

                span_macro = (32.0 + 70.0 * intensity) * (1.0 + 0.85 * det_sense + 0.35 * det_entropy)
                span_micro = (10.0 + 24.0 * det_sense + 14.0 * det_entropy)
                span_edge = (6.0 + 18.0 * det_sense + 10.0 * det_entropy)
                span_lens = (8.0 + 26.0 * det_entropy + 10.0 * det_sense)
                span_orient = (6.0 + 18.0 * det_sense + 10.0 * det_entropy)

                h_raw = (
                    h_center
                    + span_macro * (macro * 2.0 - 1.0)
                    + span_micro * (micro_b * 2.0 - 1.0)
                    + span_edge * (edge_b * 2.0 - 1.0)
                    + span_lens * lens_hf
                    + span_orient * orient
                )

                # Smooth hue on the circle (avoid wrap artifacts)
                th = (h_raw.astype(np.float32) * (2.0 * math.pi / 180.0))
                hc = np.cos(th).astype(np.float32)
                hs = np.sin(th).astype(np.float32)
                hue_blur = 1.2 + (3.0 * det_cohere if lens_active else 1.0) + 0.8 * det_entropy
                hc = cv2.GaussianBlur(hc, (0, 0), hue_blur)
                hs = cv2.GaussianBlur(hs, (0, 0), hue_blur)
                th2 = np.arctan2(hs, hc)
                h_fluid = (th2 * (180.0 / (2.0 * math.pi))) % 180.0

                # Mild S/V smoothing for a more "liquid" look
                sv_blur = 1.0 + (2.4 * det_cohere if lens_active else 1.1)
                s_bl = cv2.GaussianBlur(s_img.astype(np.float32), (0, 0), sv_blur)
                v_bl = cv2.GaussianBlur(v_img.astype(np.float32), (0, 0), sv_blur)
                s_final = np.clip(0.70 * s_img + 0.30 * s_bl, 0.0, 255.0)
                v_final = np.clip(0.70 * v_img + 0.30 * v_bl, 0.0, 255.0)

                hsv_img[..., 0] = h_fluid.astype(np.uint8)
                hsv_img[..., 1] = s_final.astype(np.uint8)
                hsv_img[..., 2] = v_final.astype(np.uint8)

        frame = cv2.cvtColor(hsv_img, cv2.COLOR_HSV2BGR).astype(np.float32)

        # =========================
        # Trefoil (stronger presence)
        # =========================
        base_r = int(260 * (1.0 + 0.06 * r))
        rot_deg = (i * 0.10) + (18.0 * o) + (6.0 * b)

        if not wow_active:
            trefoil_mask.fill(0)
            draw_trefoil(trefoil_mask, cx, cy, base_r, rot_deg=rot_deg)

            a_mask = trefoil_mask.astype(np.float32) / 255.0

            # SHIFT REPORT: Fill/outline/glow = clarity + weight.
            alpha_over(frame, (245, 245, 245), a_mask * (0.80 + 0.10 * intensity))

            outline_th = int(clamp(2 + 8 * o + 4 * intensity, 2, 14))
            outline_u8 = mask_outline(trefoil_mask, outline_th)
            outline_a = (outline_u8.astype(np.float32) / 255.0) * (0.65 + 0.35 * intensity)
            alpha_add(frame, (10, 10, 10), outline_a, strength=1.0)

            glow_sigma = 9.0 + 10.0 * intensity + 8.0 * o
            glow = cv2.GaussianBlur(trefoil_mask, (0, 0), glow_sigma)
            glow_a = (glow.astype(np.float32) / 255.0) * (0.60 + 0.55 * m + 0.35 * b)
            alpha_add(frame, (60, 255, 90), glow_a, strength=0.70)

        else:
            # LUCIDITY: WOW mode is allowed to be loud.
            # LUCIDITY: It is not allowed to be unsafe, unbounded, or unmoored.
            beat = clamp((float(o) ** 1.35) * 1.15 + 0.35 * max(0.0, float(b) - wow_bass_state), 0.0, 1.0)
            shock_state += 0.14 * (beat - shock_state)

            sweep_phase += (0.008 + 0.030 * (wow_air_state ** 1.1) + 0.012 * shock_state)

            trefoil_mask.fill(0)
            dot_mask.fill(0)
            sym_ring_mask.fill(0)
            sweep_mask.fill(0)
            for bm in blade_masks:
                bm.fill(0)

            bands = (wow_bass_state, wow_mid_state, wow_air_state)
            blade_angs = (90.0, 210.0, 330.0)
            blade_hues = (52.0, 62.0, 86.0)  # bass->warm green, air->cyan
            base_span = 62.0

            for j in range(3):
                band = float(bands[j])
                ph = float(blade_phase[j])
                ph2 = float(blade_phase2[j])

                wob = (0.20 + 0.80 * band)
                off_amp = (6.0 + 12.0 * shock_state) * wow_strength
                offx = int(clamp(off_amp * math.sin(0.017 * i + ph) * wob, -14.0, 14.0))
                offy = int(clamp(off_amp * math.cos(0.015 * i + ph2) * wob, -14.0, 14.0))

                micro_amt = (3.5 + 6.0 * band + 5.0 * shock_state) * wow_strength
                micro_rot = micro_amt * math.sin(0.011 * i + ph)
                micro_rot = clamp(micro_rot, -7.0, 7.0)

                span = base_span * (0.75 + 0.70 * (band ** 1.10) + 0.55 * shock_state + 0.20 * intensity)
                span = clamp(span, 44.0, 112.0)

                ax = int(base_r * (1.00 + 0.08 * band + 0.06 * shock_state + 0.03 * math.sin(0.012 * i + ph2) * wow_strength))
                ay = int(base_r * (1.00 - 0.05 * band + 0.06 * shock_state + 0.03 * math.cos(0.013 * i + ph) * wow_strength))
                ax = int(clamp(ax, int(base_r * 0.92), int(base_r * 1.20)))
                ay = int(clamp(ay, int(base_r * 0.92), int(base_r * 1.20)))

                inner_ratio = 0.43 * (1.0 - 0.14 * band + 0.12 * shock_state)
                inx = max(2, int(ax * inner_ratio))
                iny = max(2, int(ay * inner_ratio))

                blade_rot = rot_deg + micro_rot
                start = blade_angs[j] + blade_rot - span * 0.5
                end = blade_angs[j] + blade_rot + span * 0.5

                cxx = cx + offx
                cyy = cy + offy

                cv2.ellipse(blade_masks[j], (cxx, cyy), (ax, ay), 0.0, start, end, 255, -1, lineType=cv2.LINE_AA)
                cv2.ellipse(blade_masks[j], (cxx, cyy), (inx, iny), 0.0, start, end, 0, -1, lineType=cv2.LINE_AA)

            hole_r = int(max(2, base_r * 0.19 * (1.0 + 0.12 * shock_state)))
            for bm in blade_masks:
                cv2.circle(bm, (cx, cy), hole_r, 0, -1, lineType=cv2.LINE_AA)

            dot_r = int(max(2, base_r * 0.075 * (0.70 + 0.80 * wow_bass_state + 0.35 * r + 0.55 * shock_state)))
            cv2.circle(dot_mask, (cx, cy), dot_r, 255, -1, lineType=cv2.LINE_AA)

            trefoil_mask[:] = blade_masks[0]
            cv2.bitwise_or(trefoil_mask, blade_masks[1], trefoil_mask)
            cv2.bitwise_or(trefoil_mask, blade_masks[2], trefoil_mask)
            cv2.bitwise_or(trefoil_mask, dot_mask, trefoil_mask)

            shadow = cv2.warpAffine(
                trefoil_mask,
                np.float32([[1, 0, 10], [0, 1, 12]]),
                (W, H),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
            shadow_blur = cv2.GaussianBlur(shadow, (0, 0), 7.0 + 5.0 * shock_state)
            shadow_a = (shadow_blur.astype(np.float32) / 255.0) * (0.22 + 0.25 * intensity)
            alpha_over(frame, (0, 0, 0), shadow_a)

            outline_th = int(clamp(3 + 10 * shock_state + 4 * intensity, 3, 18))
            outline_u8 = mask_outline(trefoil_mask, outline_th)
            outline_a = (outline_u8.astype(np.float32) / 255.0) * (0.85 + 0.35 * intensity)
            alpha_add(frame, (10, 10, 10), outline_a, strength=1.0)

            for j in range(3):
                band = float(bands[j])
                col = hsv_to_bgr(blade_hues[j], 235, 255)

                tint = (0.06 + 0.18 * intensity + 0.28 * shock_state) * wow_strength
                base_col = (
                    int((1.0 - tint) * 245 + tint * col[0]),
                    int((1.0 - tint) * 245 + tint * col[1]),
                    int((1.0 - tint) * 245 + tint * col[2]),
                )
                a_fill = blade_masks[j].astype(np.float32) / 255.0
                alpha_over(frame, base_col, a_fill)

                sigma = clamp(7.0 + 14.0 * (band ** 1.15) + 14.0 * shock_state + 6.0 * intensity, 4.0, 36.0)
                g = cv2.GaussianBlur(blade_masks[j], (0, 0), sigma)
                a_g = (g.astype(np.float32) / 255.0) * (wow_strength * (0.35 + 1.05 * band + 0.95 * shock_state))
                alpha_add(frame, col, a_g, strength=1.0)

                rim_th = int(clamp(1 + 3 * band + 6 * shock_state, 1, 10))
                rim = mask_outline(blade_masks[j], rim_th)
                rim_blur = cv2.GaussianBlur(rim, (0, 0), 1.2 + 3.2 * band + 2.4 * shock_state)
                a_rim = (rim_blur.astype(np.float32) / 255.0) * (wow_strength * (0.08 + 0.55 * band + 0.65 * shock_state))
                alpha_add(frame, col, a_rim, strength=1.0)

            a_dot = dot_mask.astype(np.float32) / 255.0
            alpha_over(frame, (245, 245, 245), a_dot)

            dot_glow = cv2.GaussianBlur(dot_mask, (0, 0), 8.0 + 18.0 * shock_state)
            dot_col = hsv_to_bgr(54.0, 180, 255)
            a_dg = (dot_glow.astype(np.float32) / 255.0) * (wow_strength * (0.25 + 0.95 * wow_bass_state + 0.55 * shock_state))
            alpha_add(frame, dot_col, a_dg, strength=1.0)

            ring_r = int(base_r * (1.04 + 0.03 * shock_state))
            ring_th = int(clamp(2 + 6 * (wow_air_state ** 1.2) + 10 * shock_state, 2, 20))
            cv2.circle(sym_ring_mask, (cx, cy), ring_r, 255, ring_th, lineType=cv2.LINE_AA)

            ring_col = hsv_to_bgr(72.0 + 16.0 * wow_air_state, 210, 255)
            a_ring = (sym_ring_mask.astype(np.float32) / 255.0) * (wow_strength * (0.22 + 0.55 * wow_air_state + 0.75 * shock_state))
            alpha_add(frame, ring_col, a_ring, strength=1.0)

            ring_glow = cv2.GaussianBlur(sym_ring_mask, (0, 0), 5.0 + 12.0 * shock_state + 4.0 * wow_air_state)
            a_rg = (ring_glow.astype(np.float32) / 255.0) * (wow_strength * (0.18 + 0.50 * wow_air_state + 0.65 * shock_state))
            alpha_add(frame, ring_col, a_rg, strength=1.0)

            sweep_deg = (sweep_phase * 180.0 / math.pi) % 360.0
            sweep_span = 18.0 + 20.0 * wow_air_state + 20.0 * shock_state
            sw_start = sweep_deg - sweep_span * 0.5
            sw_end = sweep_deg + sweep_span * 0.5
            cv2.ellipse(
                sweep_mask,
                (cx, cy),
                (ring_r, ring_r),
                0.0,
                sw_start,
                sw_end,
                255,
                max(1, ring_th // 2),
                lineType=cv2.LINE_AA,
            )
            sweep_glow = cv2.GaussianBlur(sweep_mask, (0, 0), 2.0 + 4.0 * shock_state)
            a_sw = (sweep_glow.astype(np.float32) / 255.0) * (wow_strength * (0.12 + 0.45 * wow_air_state + 0.65 * shock_state))
            alpha_add(frame, (255, 255, 255), a_sw, strength=1.0)

        # =========================
        # WOW layers (additive, optional)
        # Bass pressure ring (wavy containment ring)
        # =========================
        if wow_active:
            bass_ring_mask.fill(0)

            bass_phase += (0.016 + 0.135 * (wow_bass_state ** 1.05) + 0.110 * shock_state)

            bass_p = (wow_bass_state ** 1.55)
            pr = float(base_r) * 1.14 + 120.0 * bass_p * wow_strength + 85.0 * shock_state * wow_strength
            pth = int(clamp(3 + 18.0 * (bass_p ** 1.10) * wow_strength + 14.0 * shock_state * wow_strength, 3, 26))

            # FIELD NOTE: Dual-frequency scallop = interference pattern = “alive.”
            l1 = np.sin(12.0 * ring_angles + bass_phase)
            l2 = np.sin(7.0 * ring_angles - 0.73 * bass_phase + 1.70 * shock_state)
            lobes = 0.65 * l1 + 0.35 * l2

            scallop_amp = (18.0 + 84.0 * (bass_p ** 1.05) + 72.0 * shock_state) * wow_strength
            rr_bass = (pr + scallop_amp * lobes).astype(np.float32)

            xs_b = (cx + rr_bass * ring_cos).astype(np.int32)
            ys_b = (cy + rr_bass * ring_sin).astype(np.int32)
            pts_b = np.stack([xs_b, ys_b], axis=1).reshape(-1, 1, 2)
            cv2.polylines(bass_ring_mask, [pts_b], isClosed=True, color=255, thickness=pth, lineType=cv2.LINE_AA)

            pr_sigma = clamp(8.0 + 22.0 * (bass_p ** 1.05) + 18.0 * shock_state, 5.0, 48.0)
            pr_glow = cv2.GaussianBlur(bass_ring_mask, (0, 0), pr_sigma)

            a_pr = (pr_glow.astype(np.float32) / 255.0) * (wow_strength * (0.30 + 1.15 * bass_p + 0.95 * shock_state))
            alpha_add(frame, (55, 255, 85), a_pr, strength=1.0)

            a_pr_core = (bass_ring_mask.astype(np.float32) / 255.0) * (wow_strength * (0.10 + 0.35 * bass_p + 0.28 * shock_state))
            alpha_add(frame, (255, 255, 255), a_pr_core, strength=1.0)

        # =========================
        # Spectrum ring (oscillating ring around symbol)
        # =========================
        ring_layer.fill(0)

        lo = max(0, i - 1)
        hi = min(total_frames, i + 2)
        fft_frame = np.mean(S[:, lo:hi], axis=1).astype(np.float32)
        fft_frame /= (np.max(fft_frame) + 1e-9)

        ring_vals = np.interp(ring_freqs, freqs, fft_frame).astype(np.float32)
        ring_vals /= (np.max(ring_vals) + 1e-9)

        # INCIDENT LOG: Smooth to avoid strobe.
        ring_vals = 0.60 * ring_prev + 0.40 * ring_vals
        ring_prev[:] = ring_vals

        ring_gain = 70.0 * (0.55 + 0.70 * intensity) + 95.0 * o + 55.0 * a
        disp = (ring_vals ** 1.25) * ring_gain
        rr = (float(base_r) * 1.08 + disp).astype(np.float32)

        xs = (cx + rr * ring_cos).astype(np.int32)
        ys = (cy + rr * ring_sin).astype(np.int32)
        pts = np.stack([xs, ys], axis=1).reshape(-1, 1, 2)

        cv2.polylines(ring_layer, [pts], isClosed=True, color=(255, 255, 255), thickness=2, lineType=cv2.LINE_AA)
        ring_glow = cv2.GaussianBlur(ring_layer, (0, 0), 4.0 + 3.0 * intensity)

        frame = np.clip(
            frame + ring_glow.astype(np.float32) * (0.40 + 0.35 * intensity) + ring_layer.astype(np.float32) * 0.85,
            0,
            255,
        )

        # =========================
        # WOW layer: Air tick/shimmer ring (thin vector detail)
        # =========================
        if wow_active:
            tick_mask.fill(0)

            tick_phase += (0.0024 + 0.0075 * (wow_air_state ** 1.1) + 0.0055 * shock_state)
            tick_tw_phase += (0.010 + 0.070 * (wow_air_state ** 1.05) + 0.060 * shock_state)

            cph = math.cos(tick_phase)
            sph = math.sin(tick_phase)
            cosr = tick_cos0 * cph - tick_sin0 * sph
            sinr = tick_sin0 * cph + tick_cos0 * sph

            air_p = (wow_air_state ** 1.45)
            r_tick = float(base_r) * 1.22 + 22.0 * air_p * wow_strength + 14.0 * shock_state * wow_strength
            len_in = 10.0 + 10.0 * air_p
            base_out = 18.0 + 30.0 * air_p * wow_strength + 18.0 * shock_state * wow_strength
            amp_out = 26.0 * (0.35 + 1.25 * air_p + 1.10 * shock_state) * wow_strength

            stride = max(1, N_RING // max(1, N_TICKS))
            for k in range(N_TICKS):
                idx = (k * stride) % N_RING
                spec = float(ring_prev[idx])  # already time-smoothed
                tw = 0.55 + 0.45 * math.sin(0.55 * k + tick_tw_phase + 2.4 * spec)

                out_len = base_out + amp_out * tw + 36.0 * (spec ** 1.25) * wow_strength
                thick = 2 if (air_p + shock_state + spec) > 0.55 else 1

                x0 = int(cx + (r_tick - len_in) * float(cosr[k]))
                y0 = int(cy + (r_tick - len_in) * float(sinr[k]))
                x1 = int(cx + (r_tick + out_len) * float(cosr[k]))
                y1 = int(cy + (r_tick + out_len) * float(sinr[k]))
                cv2.line(tick_mask, (x0, y0), (x1, y1), 255, thick, lineType=cv2.LINE_AA)

            tick_sigma = clamp(1.6 + 3.8 * (air_p ** 1.05) + 1.6 * shock_state, 1.2, 7.0)
            tick_glow = cv2.GaussianBlur(tick_mask, (0, 0), tick_sigma)

            tick_col = hsv_to_bgr(92.0 + 10.0 * wow_air_state, 180, 255)
            a_tick = (tick_glow.astype(np.float32) / 255.0) * (wow_strength * (0.22 + 0.88 * air_p + 0.75 * shock_state))
            alpha_add(frame, tick_col, a_tick, strength=1.0)

            a_tick_core = (tick_mask.astype(np.float32) / 255.0) * (wow_strength * (0.10 + 0.28 * air_p + 0.30 * shock_state))
            alpha_add(frame, (255, 255, 255), a_tick_core, strength=1.0)

        # -------------------------
        # WOW bloom / trail
        # -------------------------
        if wow_active and (bloom_buf is not None):
            lum = (0.114 * frame[..., 0] + 0.587 * frame[..., 1] + 0.299 * frame[..., 2]) / 255.0

            thr = 0.78 - 0.10 * intensity - 0.08 * shock_state
            denom = max(1e-6, 1.0 - thr)
            mask = np.clip((lum - thr) / denom, 0.0, 1.0).astype(np.float32)

            sigma = 4.0 + 10.0 * shock_state + 3.0 * wow_air_state
            mask = cv2.GaussianBlur(mask, (0, 0), sigma)

            decay = clamp(0.90 + 0.04 * (1.0 - intensity), 0.88, 0.95)
            bloom_buf *= decay

            inj_gain = (0.55 + 0.85 * shock_state) * (0.30 + 0.35 * wow_strength) * wow_bloom_strength
            bloom_buf += frame * (mask[:, :, None] * inj_gain)
            np.clip(bloom_buf, 0.0, 255.0, out=bloom_buf)

            add_gain = (0.10 + 0.18 * shock_state) * (0.25 + 0.35 * wow_strength) * wow_bloom_strength
            frame = np.clip(frame + bloom_buf * add_gain, 0, 255)

        vw.write(frame.astype(np.uint8))

    print()
    vw.release()

    # -------------------------
    # Mux audio into output MP4 (optional)
    # -------------------------
    # SHIFT REPORT: Export is where art becomes “deliverable.”
    # SHIFT REPORT: This is also where people stop asking what it means and start asking if it plays on phones.
    if do_mux:
        ok = try_mux_audio_ffmpeg(silent_path, args.audio, out_path)
        if ok:
            print("DONE (muxed):", out_path)
            if not args.keep_silent:
                try:
                    os.remove(silent_path)
                except Exception:
                    pass
        else:
            print("DONE (silent video; audio mux failed or ffmpeg missing):", silent_path)
            print("If you want muxing, install ffmpeg and re-run, or run:")
            print(f"  ffmpeg -y -i \"{silent_path}\" -i \"{args.audio}\" -c:v copy -c:a aac -shortest \"{out_path}\"")
    else:
        print("DONE:", out_path)
        print("Mux audio manually if needed:")
        print(f"  ffmpeg -y -i \"{out_path}\" -i \"{args.audio}\" -c:v copy -c:a aac -shortest \"final.mp4\"")


if __name__ == "__main__":
    main()
