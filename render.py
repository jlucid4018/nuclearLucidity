#!/usr/bin/env python3

# EXPERIMENTAL: text-geology branch

"""
render.py

Batch/offline audio-reactive visualizer:
- Audio = primary timebase and motion driver
- Optional text = slow "climate" bias (never displayed, never time-aligned)

v7 focuses on *expressive range*:
1) Background has 3 independent channels:
   - pressure (bass + sub + bursts) -> flow
   - dye (lowmid/mid) -> pigment/height
   - structure warp (centroid/bandwidth/flatness + bursts) -> shear/folding/topology changes
2) Trefoil symbol decomposed into blades/dot/ring with different band routing.
3) Palette expands conditionally (non-strobing) during intense passages.
4) Event-driven onset burst layer drives shock-like topology changes.
5) Audio muxing is integrated (ffmpeg subprocess) with safe fallback.

Dependencies: numpy, opencv-python, librosa
"""

import os
import math
import re
import zlib
import argparse
import shutil
import subprocess
from html import unescape
from urllib.parse import urlparse

import numpy as np
import cv2
import librosa


# =========================
# Helpers
# =========================

def smoothstep(x: float, edge0: float, edge1: float) -> float:
    t = clamp((x - edge0) / (edge1 - edge0 + 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def clamp(x: float, lo: float, hi: float) -> float:
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x


def norm_robust(x: np.ndarray, p_lo: float = 5.0, p_hi: float = 95.0) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    lo = float(np.percentile(x, p_lo))
    hi = float(np.percentile(x, p_hi))
    return np.clip((x - lo) / (hi - lo + 1e-9), 0.0, 1.0).astype(np.float32)


def ema_array(x: np.ndarray, alpha: float) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    out = np.empty_like(x, dtype=np.float32)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = out[i - 1] + alpha * (x[i] - out[i - 1])
    return out


def hsv_to_bgr_tuple(h: float, s: float, v: float):
    """h in [0,180), s,v in [0,255] -> BGR tuple ints"""
    h8 = int(clamp(h, 0.0, 179.999))
    s8 = int(clamp(s, 0.0, 255.0))
    v8 = int(clamp(v, 0.0, 255.0))
    hsv = np.uint8([[[h8, s8, v8]]])
    bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)[0, 0]
    return int(bgr[0]), int(bgr[1]), int(bgr[2])


def alpha_over(frame_f32: np.ndarray, color_bgr, alpha_0_1: np.ndarray):
    """Standard 'over' blend: out = frame*(1-a) + color*a"""
    a = np.clip(alpha_0_1, 0.0, 1.0)[:, :, None]
    color = np.array(color_bgr, dtype=np.float32).reshape(1, 1, 3)
    frame_f32[:] = frame_f32 * (1.0 - a) + color * a


def alpha_add(frame_f32: np.ndarray, color_bgr, alpha_0_1: np.ndarray, strength: float = 1.0):
    color = np.array(color_bgr, dtype=np.float32).reshape(1, 1, 3)
    frame_f32[:] = np.clip(frame_f32 + color * (np.clip(alpha_0_1, 0.0, 1.0)[:, :, None] * strength), 0, 255)


def alpha_dark(frame_f32: np.ndarray, alpha_0_1: np.ndarray, strength: float = 1.0):
    m = np.clip(1.0 - np.clip(alpha_0_1, 0.0, 1.0) * strength, 0.0, 1.0)
    frame_f32[:] = frame_f32 * m[:, :, None]


def gaussian_blur_u8(mask_u8: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return mask_u8
    return cv2.GaussianBlur(mask_u8, (0, 0), sigmaX=sigma, sigmaY=sigma)


def mask_outline(mask_u8: np.ndarray, thickness: int) -> np.ndarray:
    if thickness <= 0:
        return np.zeros_like(mask_u8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (thickness * 2 + 1, thickness * 2 + 1))
    dil = cv2.dilate(mask_u8, k, iterations=1)
    er = cv2.erode(mask_u8, k, iterations=1)
    return cv2.subtract(dil, er)


def polar_xy(cx: int, cy: int, r: int, ang_rad: float):
    return int(cx + r * math.cos(ang_rad)), int(cy + r * math.sin(ang_rad))


def add_splat(field: np.ndarray, x: int, y: int, radius: int, amount: float):
    cv2.circle(field, (int(x), int(y)), int(radius), float(amount), -1, lineType=cv2.LINE_AA)


# =========================
# Optional spectrum EQ (static)
# =========================

def load_spectrum_eq(path: str):
    try:
        if not path or (not os.path.exists(path)):
            return None
        freqs, db = [], []
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                if line.lower().startswith("frequency"):
                    continue
                parts = line.replace(",", ".").split()
                if len(parts) < 2:
                    parts = line.split("\t")
                if len(parts) < 2:
                    continue
                try:
                    fr = float(parts[0])
                    lv = float(parts[1])
                except Exception:
                    continue
                freqs.append(fr)
                db.append(lv)
        if len(freqs) < 8:
            return None
        freqs = np.asarray(freqs, dtype=np.float32)
        db = np.asarray(db, dtype=np.float32)
        order = np.argsort(freqs)
        return freqs[order], db[order]
    except Exception:
        return None


def make_eq_weights(eq_freqs, eq_db, target_freqs, strength: float, clamp_range):
    db_ref = float(np.percentile(eq_db, 90))
    interp_db = np.interp(target_freqs, eq_freqs, eq_db).astype(np.float32)
    w_raw = 10.0 ** ((db_ref - interp_db) / 20.0)
    w = w_raw / (np.mean(w_raw) + 1e-9)
    w = np.clip(w, clamp_range[0], clamp_range[1])
    return 1.0 + strength * (w - 1.0)


# =========================
# Text climate (offline-safe)
# =========================

def looks_like_url(s: str) -> bool:
    try:
        p = urlparse(s)
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def fetch_url_text(url: str, allow_network: bool, timeout_sec: float = 8.0) -> str:
    if not allow_network:
        return ""
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (text-climate-channel)"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read()
            charset = None
            try:
                charset = resp.headers.get_content_charset()
            except Exception:
                charset = None
            if not charset:
                charset = "utf-8"
            try:
                return raw.decode(charset, errors="ignore")
            except Exception:
                return raw.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def read_file_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return ""


def strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)\b.*?>.*?</\1>", " ", html)
    html = re.sub(r"(?is)<(nav|header|footer|aside)\b.*?>.*?</\1>", " ", html)
    html = re.sub(r"(?is)<!--.*?-->", " ", html)
    html = re.sub(r"(?is)<br\s*/?>", "\n", html)
    html = re.sub(r"(?is)</p\s*>", "\n", html)
    text = re.sub(r"(?is)<[^>]+>", " ", html)
    text = unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_article_body_heuristic(html: str) -> str:
    """Heuristic extraction; returns '' if unclear. Silent failure."""
    try:
        if not html or len(html) < 200:
            return ""

        h = html
        h = re.sub(r"(?is)<(script|style|noscript)\b.*?>.*?</\1>", " ", h)
        h = re.sub(r"(?is)<(nav|header|footer|aside)\b.*?>.*?</\1>", " ", h)

        candidates = []

        def consider_block(inner_html: str):
            if not inner_html:
                return
            ps = re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", inner_html)
            if ps:
                txt = " ".join(strip_html(p) for p in ps)
            else:
                txt = strip_html(inner_html)

            words = len(txt.split())
            if words < 90:
                return
            density = len(txt) / (len(inner_html) + 1.0)
            score = density * len(txt)
            candidates.append((score, txt))

        for tag in ("article", "main", "section", "div"):
            for m in re.finditer(rf"(?is)<{tag}\b[^>]*>(.*?)</{tag}>", h):
                consider_block(m.group(1))

        ps_all = re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", h)
        if ps_all:
            txt_all = " ".join(strip_html(p) for p in ps_all)
            if len(txt_all.split()) >= 140:
                density = len(txt_all) / (len(h) + 1.0)
                score = density * len(txt_all)
                candidates.append((score, txt_all))

        if not candidates:
            return ""
        best_txt = max(candidates, key=lambda x: x[0])[1]
        if len(best_txt) < 600:
            return ""
        return best_txt
    except Exception:
        return ""


def get_text_source_text(source: str, allow_network: bool) -> str:
    try:
        if not source:
            return ""
        src = str(source).strip()
        if not src:
            return ""
        if looks_like_url(src):
            return fetch_url_text(src, allow_network=allow_network)
        if os.path.exists(src):
            return read_file_text(src)
        return src  # treat as raw payload
    except Exception:
        return ""


def tokenize(text: str):
    t = text.lower()
    t = re.sub(r"[^a-z0-9'\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t.split() if t else []


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def analyze_text_bias(text: str):
    """Slow bias parameters. Never displayed. Never triggers events."""
    try:
        if not text:
            return None
        tokens = tokenize(text)
        n = len(tokens)
        if n < 140:
            return None

        POS = {"improve","benefit","successful","stable","growth","efficient","secure","progress","support","achieve","strong","robust","solution","opportunity"}
        NEG = {"risk","crisis","failure","overrun","overruns","cost","costs","delay","delays","disaster","collapse","harm","danger","pollution","corruption","problem","problems","warning","threat","toxic","leak","accident","shortage","debt"}
        AROUSE = {"urgent","immediately","critical","emergency","alarm","warning","severe","catastrophic","devastating","collapse","threat","escalate","explosion","leak","deadly","danger"}
        CALM = {"policy","framework","committee","regulation","regulatory","consultation","procedure","implementation","schedule","timeline","draft","report","meeting","budget","planning"}
        ASSERT = {"must","will","shall","require","requires","mandate","mandatory","ensure","enforce","certainly","clearly","undeniably","guarantee","definitely"}
        HEDGE = {"may","might","could","perhaps","possibly","likely","unlikely","reportedly","allegedly","suggests","suggested","indicates","appears","seems","estimate","estimated","roughly"}

        # Institutional / PR / minimizer language proxies (heuristic)
        BUREAU = {"stakeholder","stakeholders","framework","roadmap","pathway","implementation","governance","compliance","regulatory","consultation","engagement","mitigation","assessment","evaluation","capacity","resilience","sustainable","transition","strategy","strategic","alignment","deliver","deliverable","deployment","coordination","oversight","monitoring","process"}
        REASSURE = {"safe","safety","strict","stringent","standards","world","class","world-class","state","art","state-of-the-art","transparent","transparency","priority","committed","commitment","best","practice","independent","experts","expert","oversight","monitoring","address","concerns","misinformation","unfounded","reassure"}
        MINIMIZE = {"manageable","minor","limited","temporary","expected","normal","routine","rare","unlikely","as","planned","within","budget","on","track"}

        pos = sum(1 for w in tokens if w in POS)
        neg = sum(1 for w in tokens if w in NEG)
        ar = sum(1 for w in tokens if w in AROUSE)
        calm = sum(1 for w in tokens if w in CALM)
        ass = sum(1 for w in tokens if w in ASSERT)
        hed = sum(1 for w in tokens if w in HEDGE)

        bureau = sum(1 for w in tokens if w in BUREAU)
        reassure = sum(1 for w in tokens if w in REASSURE)
        minimize = sum(1 for w in tokens if w in MINIMIZE)

        nominal = sum(1 for w in tokens if re.search(r"(tion|sion|ment|ance|ence|ity|ization|isation)$", w))
        longw = sum(1 for w in tokens if len(w) >= 10)

        low = text.lower()
        passive_hits = 0
        passive_hits += len(re.findall(r"\b(it is|it was|there is|there was)\b", low))
        passive_hits += len(re.findall(r"\b(has been|have been|had been)\b", low))
        passive_hits += len(re.findall(r"\b(was|were)\s+\w+ed\b", low))
        passive_hits += len(re.findall(r"\b(is|are)\s+\w+ed\b", low))

        inv = 1.0 / float(n)

        val_raw = (pos - neg) * inv * 6.0
        valence = math.tanh(val_raw)

        ar_raw = ((ar - 0.7 * calm) * inv) * 10.0
        arousal = _sigmoid(ar_raw)

        dom_raw = ((ass - 1.1 * hed) * inv) * 10.0
        dominance = _sigmoid(dom_raw)

        unc_raw = ((hed * inv) - 0.02) * 18.0
        uncertainty = _sigmoid(unc_raw)

        bure_raw = ((bureau + 0.65 * nominal + 0.45 * longw) * inv - 0.015) * 22.0
        bureaucracy = _sigmoid(bure_raw)

        pass_raw = ((passive_hits / max(1.0, n)) - 0.010) * 30.0
        passive = _sigmoid(pass_raw)

        reas_raw = ((reassure * inv) - 0.010) * 26.0
        reassurance = _sigmoid(reas_raw)

        min_raw = ((minimize * inv) - 0.008) * 28.0
        minimizer = _sigmoid(min_raw)

        obfuscation = clamp(0.40 * bureaucracy + 0.35 * passive + 0.30 * reassurance + 0.25 * minimizer + 0.20 * uncertainty, 0.0, 1.0)

        return {
            "valence": float(valence),          # [-1,1]
            "arousal": float(arousal),          # [0,1]
            "dominance": float(dominance),      # [0,1]
            "uncertainty": float(uncertainty),  # [0,1]
            "bureaucracy": float(bureaucracy),  # [0,1]
            "passive": float(passive),          # [0,1]
            "reassurance": float(reassurance),  # [0,1]
            "minimizer": float(minimizer),      # [0,1]
            "obfuscation": float(obfuscation),  # [0,1]
        }
    except Exception:
        return None


# =========================
# ffmpeg muxing
# =========================

def try_mux_audio_ffmpeg(video_silent_path: str, audio_path: str, out_path: str) -> bool:
    """Mux audio into MP4 using ffmpeg. Returns True on success, False on failure."""
    try:
        ff = shutil.which("ffmpeg")
        if not ff:
            return False

        cmd = [
            ff, "-y",
            "-i", video_silent_path,
            "-i", audio_path,
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            out_path
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


# =========================
# Main
# =========================


def main():
    parser = argparse.ArgumentParser(description="Expressive audio visualizer (batch/offline) with optional text climate bias")
    parser.add_argument("--audio", default="poland.wav", help="Audio input file")
    parser.add_argument("--out", default="poland_v7_expressive.mp4", help="Output MP4 path (final, with audio if mux succeeds)")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)

    parser.add_argument("--n-fft", type=int, default=2048)
    parser.add_argument("--hop", type=int, default=1024)

    parser.add_argument("--spectrum", default="spectrum.txt", help="Optional spectrum.txt for static EQ weighting")
    parser.add_argument("--no-spectrum-eq", action="store_true")

    parser.add_argument("--text", default=None, help="Optional: URL, file path, or raw HTML/text")
    parser.add_argument("--allow-network", action="store_true", help="Allow URL fetching (default off)")
    parser.add_argument("--no-text", action="store_true")
    parser.add_argument("--text-strength", type=float, default=0.75, help="0..1")
    parser.add_argument("--seed", type=int, default=0, help="Deterministic seed. Use -1 for random.")

    parser.add_argument("--preview-seconds", type=float, default=None)

    parser.add_argument("--no-mux", action="store_true", help="Do not mux audio into the output MP4")
    parser.add_argument("--keep-silent", action="store_true", help="Keep the intermediate silent mp4")

    parser.add_argument("--no-particles", action="store_true")
    parser.add_argument("--no-contours", action="store_true")

    # --- Additive response fields (all default to 0 => baseline output unchanged)
    parser.add_argument("--alpha-field", type=float, default=0.0, help="0..1 Alpha Field (local mass/weight). Default 0.")
    parser.add_argument("--beta-field", type=float, default=0.0, help="0..1 Beta Field (procedural anisotropy). Default 0.")
    parser.add_argument("--gamma-field", type=float, default=0.0, help="0..1 Gamma Field (global normalization). Default 0.")
    parser.add_argument("--neutron-field", type=float, default=0.0, help="0..1 Neutron Field (rare topology stress). Default 0.")
    parser.add_argument("--debug-fields", action="store_true", help="Log numeric field values (no visuals, no text).")

    args = parser.parse_args()

    alpha_strength = clamp(float(args.alpha_field), 0.0, 1.0)
    beta_strength = clamp(float(args.beta_field), 0.0, 1.0)
    gamma_strength = clamp(float(args.gamma_field), 0.0, 1.0)
    neutron_strength = clamp(float(args.neutron_field), 0.0, 1.0)
    debug_fields = bool(args.debug_fields)

    W = int(args.width)
    H = int(args.height)

    audio_file = args.audio
    out_file = args.out

    if not os.path.exists(audio_file):
        raise FileNotFoundError(f"Missing audio file: {audio_file}")

    # -------------------------
    # Text climate (silent, optional)
    # -------------------------

    text_bias_target = None
    text_seed = None

    if (not args.no_text) and args.text:
        raw = get_text_source_text(args.text, allow_network=bool(args.allow_network))
        low = raw.lower() if raw else ""
        if raw and ("<html" in low or "<article" in low or "<p" in low or "</div" in low):
            article = extract_article_body_heuristic(raw)
        else:
            article = raw

        text_bias_target = analyze_text_bias(article)
        if text_bias_target is not None:
            try:
                text_seed = zlib.adler32(article.encode("utf-8", errors="ignore")) & 0xFFFFFFFF
            except Exception:
                text_seed = None

    # -------------------------
    # Deterministic "process direction" seed for Beta field (no RNG consumption)
    # -------------------------

    beta_theta = 0.0
    if beta_strength > 1e-6:
        seed_for_angle = int(text_seed) if (text_seed is not None) else 0
        beta_theta = ((seed_for_angle % 1000003) / 1000003.0) * (2.0 * math.pi)

    # -------------------------
    # RNG (deterministic)
    # -------------------------

    # IMPORTANT:
    # - Main RNG is seeded ONLY by --seed. This keeps symbol timing/phasing identical
    #   with and without text, so text can shape *background only*.
    # - A separate geo_rng is derived from the article hash and is used ONLY for
    #   background geology fields (slow, persistent, offline).
    if args.seed == -1:
        rng = np.random.default_rng()
        geo_rng = np.random.default_rng()
    else:
        base_seed = int(args.seed) & 0xFFFFFFFF
        rng = np.random.default_rng(base_seed)

        geo_rng = None
        if text_seed is not None:
            geo_seed = (base_seed ^ int(text_seed) ^ 0xA5A5A5A5) & 0xFFFFFFFF
            geo_rng = np.random.default_rng(geo_seed)

    # -------------------------
    # Load audio + features
    # -------------------------

    y, sr = librosa.load(audio_file, sr=None, mono=True)
    n_fft = int(args.n_fft)
    hop = int(args.hop)
    fps = float(sr) / float(hop)

    S = np.abs(librosa.stft(y, n_fft=n_fft, hop_length=hop)).astype(np.float32)
    n_total = S.shape[1]

    if args.preview_seconds is not None and args.preview_seconds > 0:
        n_frames = int(min(n_total, math.ceil(args.preview_seconds * fps)))
    else:
        n_frames = n_total

    rms = librosa.feature.rms(y=y, hop_length=hop)[0].astype(np.float32)
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop).astype(np.float32)

    centroid = librosa.feature.spectral_centroid(S=S, sr=sr)[0].astype(np.float32)
    bandwidth = librosa.feature.spectral_bandwidth(S=S, sr=sr)[0].astype(np.float32)
    flatness = librosa.feature.spectral_flatness(S=S)[0].astype(np.float32)

    # robust normalize
    rms_n = norm_robust(rms)
    onset_n = norm_robust(onset)
    cent_n = norm_robust(centroid)
    bw_n = norm_robust(bandwidth)
    flat_n = norm_robust(flatness)

    # derivatives (variance-ish)
    cent_d = np.abs(np.diff(cent_n, prepend=cent_n[0])).astype(np.float32)
    bw_d = np.abs(np.diff(bw_n, prepend=bw_n[0])).astype(np.float32)

    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft).astype(np.float32)

    def band_env(f_lo, f_hi):
        idx = np.where((freqs >= f_lo) & (freqs < f_hi))[0]
        if idx.size == 0:
            return np.zeros((n_total,), dtype=np.float32)
        b = np.mean(S[idx, :], axis=0)
        return np.log1p(b).astype(np.float32)

    sub_raw = band_env(20.0, 60.0)
    bass_raw = band_env(60.0, 200.0)
    lowmid_raw = band_env(200.0, 600.0)
    mid_raw = band_env(600.0, 2000.0)
    highmid_raw = band_env(2000.0, 6000.0)
    air_raw = band_env(6000.0, 12000.0)

    sub_n = norm_robust(sub_raw)
    bass_n = norm_robust(bass_raw)
    lowmid_n = norm_robust(lowmid_raw)
    mid_n = norm_robust(mid_raw)
    highmid_n = norm_robust(highmid_raw)
    air_n = norm_robust(air_raw)

    # slow (background) smoothing
    sub_bg = ema_array(sub_n, 0.010)
    bass_bg = ema_array(bass_n, 0.010)
    lowmid_bg = ema_array(lowmid_n, 0.012)
    mid_bg = ema_array(mid_n, 0.012)
    highmid_bg = ema_array(highmid_n, 0.015)
    air_bg = ema_array(air_n, 0.020)

    rms_bg = ema_array(rms_n, 0.010)
    onset_bg = ema_array(onset_n, 0.030)
    cent_bg = ema_array(cent_n, 0.020)
    flat_bg = ema_array(flat_n, 0.020)
    centd_bg = ema_array(cent_d, 0.060)
    bwd_bg = ema_array(bw_d, 0.060)

    # faster (symbol) smoothing
    bass_sym = ema_array(bass_n, 0.060)
    mid_sym = ema_array(mid_n, 0.070)
    air_sym = ema_array(air_n, 0.090)
    onset_sym = ema_array(onset_n, 0.120)

    # crescendo (positive derivative of slow rms)
    rms_slow = ema_array(rms_n, 0.004)
    cresc = np.maximum(0.0, np.diff(rms_slow, prepend=rms_slow[0])).astype(np.float32)
    cresc_bg = ema_array(cresc, 0.080)

    # -------------------------
    # Event burst state (onset-driven, but decays smoothly)
    # -------------------------

    burst = 0.0
    BURST_DECAY = 0.965  # per-frame

    # -------------------------
    # Ring setup + optional EQ
    # -------------------------

    N_RING = 360
    FREQ_MIN = 30.0
    FREQ_MAX = 12000.0
    ring_freqs = np.logspace(np.log10(FREQ_MIN), np.log10(FREQ_MAX), N_RING).astype(np.float32)

    ring_angles = np.linspace(0.0, 2.0 * np.pi, N_RING, endpoint=False).astype(np.float32)
    ring_cos = np.cos(ring_angles)
    ring_sin = np.sin(ring_angles)

    eq_weights = np.ones((N_RING,), dtype=np.float32)
    if (not args.no_spectrum_eq):
        eq_data = load_spectrum_eq(args.spectrum)
        if eq_data is not None:
            eq_f, eq_db = eq_data
            eq_weights = make_eq_weights(eq_f, eq_db, ring_freqs, strength=0.55, clamp_range=(0.35, 3.5)).astype(np.float32)

    ring_prev = np.zeros((N_RING,), dtype=np.float32)

    # -------------------------
    # Video writer (silent intermediate if mux enabled)
    # -------------------------

    do_mux = (not args.no_mux)
    if do_mux:
        # write to a temporary silent file, then mux
        silent_path = out_file + ".silent.mp4"
    else:
        silent_path = out_file

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    video = cv2.VideoWriter(silent_path, fourcc, fps, (W, H))
    if not video.isOpened():
        raise RuntimeError("cv2.VideoWriter failed to open. Try a different codec/fourcc.")

    # -------------------------
    # Precompute grids
    # -------------------------

    cx, cy = W // 2, H // 2
    grid_x, grid_y = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))

    dx = (grid_x - cx) / (0.5 * W)
    dy = (grid_y - cy) / (0.5 * H)
    dist = np.sqrt(dx * dx + dy * dy)
    vignette = np.clip(1.0 - dist ** 1.6, 0.0, 1.0).astype(np.float32)

    rdist = np.sqrt((grid_x - cx) ** 2 + (grid_y - cy) ** 2).astype(np.float32)

    hsv_img = np.empty((H, W, 3), dtype=np.uint8)

    # -------------------------
    # Background state fields
    # -------------------------

    pressure = np.zeros((H, W), dtype=np.float32)
    structure = np.zeros((H, W), dtype=np.float32)

    dye = rng.random((H, W)).astype(np.float32)
    dye = cv2.GaussianBlur(dye, (0, 0), 6.0)

    detail = rng.random((H, W)).astype(np.float32)
    detail = cv2.GaussianBlur(detail, (0, 0), 2.0)

    bg_prev = None  # float32 BGR

    # palette expansion state (slow, non-strobing)
    palette_open = 0.0

    # -------------------------
    # Particles
    # -------------------------

    enable_particles = (not args.no_particles)
    N_PART = 4200
    if enable_particles:
        px = (rng.random(N_PART) * (W - 1)).astype(np.float32)
        py = (rng.random(N_PART) * (H - 1)).astype(np.float32)
        trail = np.zeros((H, W), dtype=np.float32)

    # -------------------------
    # Contours
    # -------------------------

    enable_contours = (not args.no_contours)
    contour_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))

    # -------------------------
    # Symbol masks (prealloc)
    # -------------------------

    blade_masks = [np.zeros((H, W), dtype=np.uint8) for _ in range(3)]
    dot_mask = np.zeros((H, W), dtype=np.uint8)
    ring_mask = np.zeros((H, W), dtype=np.uint8)
    combined_mask = np.zeros((H, W), dtype=np.uint8)

    # per-blade phases for desync
    blade_phase = rng.random(3).astype(np.float32) * 10.0
    blade_phase2 = rng.random(3).astype(np.float32) * 10.0

    # -------------------------
    # Text bias state
    # -------------------------

    text_strength = clamp(float(args.text_strength), 0.0, 1.0)
    bias_active = (text_bias_target is not None) and (text_strength > 1e-6)
    bias = {
        "valence": 0.0,
        "arousal": 0.5,
        "dominance": 0.5,
        "uncertainty": 0.5,
        "bureaucracy": 0.0,
        "passive": 0.0,
        "reassurance": 0.0,
        "minimizer": 0.0,
        "obfuscation": 0.0,
    }
    # Start the climate at its target so the effect is visible immediately (short previews).
    if bias_active and (text_bias_target is not None):
        for k in bias.keys():
            if k in text_bias_target:
                try:
                    bias[k] = float(text_bias_target[k])
                except Exception:
                    pass

    # Very slow climate drift (much slower than audio). Usually a no-op since we start at target.
    BIAS_ALPHA = 0.00035

    # -------------------------
    # Look constants (base)
    # -------------------------

    SYMBOL_RADIUS = 260
    BASE_ROT_SPEED = 0.10
    ROT_BURST_BOOST = 14.0
    PULSE_SCALE = 0.060

    BLADE_INNER_RATIO = 0.43
    HOLE_RATIO = 0.19
    DOT_RATIO = 0.075
    BASE_SPAN = 62.0

    OUTLINE_COLOR = (10, 10, 10)

    # Background palette base
    HUE_BASE = 62.0
    HUE_SPAN_BASE = 14.0
    HUE_DRIFT = 0.08
    HUE_DRIFT_BASS = 0.25
    SAT_BASE = 170.0
    VAL_BASE = 18.0

    # Background dynamics base
    PRESSURE_DECAY = 0.985
    PRESSURE_DIFFUSE = 2.2
    PRESSURE_CLIP = 2.6

    STRUCT_DECAY = 0.992
    STRUCT_DIFFUSE = 3.0
    STRUCT_CLIP = 2.2

    FLOW_SCALE_BASE = 32.0
    FLOW_BASS_GAIN = 140.0
    FLOW_MID_GAIN = 52.0

    FLOW_CURL_BASE = 0.52

    INJECT_BASE = 0.0035
    INJECT_AIR = 0.0030
    INJECT_BLUR = 8.0

    DETAIL_INJECT_BASE = 0.006
    DETAIL_INJECT_AIR = 0.012
    DETAIL_BLUR = 2.2

    DYE_SIGMA_BASE = 1.35
    DETAIL_SIGMA_BASE = 2.20

    BG_ALPHA_BASE = 0.060  # temporal smoothing

    # Depth shading
    BUMP_BASE = 1.05
    SHADE_MIX = 0.58
    SPEC_STRENGTH = 22.0
    SPEC_POWER = 26.0

    # Vignette
    VIGNETTE_BASE = 0.20
    VIGNETTE_BASS = 0.42

    # Ripple (hue-only)
    RIPPLE_STRENGTH = 0.11
    RIPPLE_FREQ = 0.020
    RIPPLE_SPEED = 0.22

    # ============================================================
    # ADDITIVE RESPONSE FIELDS (defaults = 0 influence)
    # ============================================================

    # ---- Caps (tight by design, to "emerge" not announce)
    ALPHA_DECAY_BOOST_MAX = 0.012   # adds to local pressure decay near core
    ALPHA_BUMP_BOOST_MAX = 0.55     # bump multiplier near core (max +55%)

    BETA_ANISO_MAX = 0.10           # flow anisotropy amount (renormalized => no speed gain)
    BETA_TRAIL_BOOST_MAX = 0.012    # extra trail persistence (closer to 1)
    BETA_TRAIL_BLUR_BOOST = 0.90    # extra blur to avoid linear streaks

    GAMMA_SAT_COMP_MAX = 0.35         # compress saturation variation
    GAMMA_HUESPAN_TIGHTEN_MAX = 0.30  # tighten palette span
    GAMMA_BG_ALPHA_REDUCE_MAX = 0.35  # reduce bg alpha => more smoothing
    GAMMA_RAMP_ALPHA = 0.0006         # extremely slow

    NEUTRON_DECAY = 0.992
    NEUTRON_WARP_BOOST_MAX = 0.35
    NEUTRON_CONTOUR_BLUR_BOOST = 1.6
    NEUTRON_CONTOUR_FADE_MAX = 0.35

    # ---- Field states (slow, deterministic)
    alpha_state = 0.0
    beta_state = 0.0
    gamma_state = 0.0
    neutron_state = 0.0

    # ---- Alpha radial mask (computed once; spatially limited, core-only)
    alpha_mask = None
    if alpha_strength > 1e-6:
        alpha_r = float(SYMBOL_RADIUS) * 0.75
        alpha_mask = np.clip(1.0 - (rdist / (alpha_r + 1e-9)), 0.0, 1.0).astype(np.float32)
        alpha_mask *= alpha_mask  # soften falloff


    # -------------------------
    # Text geology (BACKGROUND-ONLY): slow latent fields
    # -------------------------

    # Refactor goal:
    # - Text influences ONLY background fields (topology, color drift, entropy, memory).
    # - Text is constant "climate/geology": no spikes, no sync points, no new event timing.
    # - With/without text: symbol timing/phasing stays the same; the *background* becomes
    #   structurally different, even in silence.

    geo_active = bias_active and (text_strength > 1e-6) and (text_bias_target is not None)

    geo_phase = 0.0
    geo_phase_rate = 0.0

    # Per-frame rotated vector fields (allocated only if geo_active)
    geo_fx = geo_fy = None
    geo_wx = geo_wy = None

    # Static latent fields + climate scalars
    geo_entropy_mask = None
    geo_hue_offset = None
    geo_strata = None
    geo_flow_vx0 = geo_flow_vy0 = None
    geo_warp_vx0 = geo_warp_vy0 = None

    GEO_ENTROPY = 0.0
    GEO_MEMORY = 0.0
    GEO_PROCEDURE = 0.0
    GEO_RIGIDITY = 0.0
    GEO_VALENCE = 0.0
    GEO_AROUSAL = 0.0

    GEO_FLOW_BG_AMP = 0.0
    GEO_FLOW_STRUCT_AMP = 0.0
    GEO_WARP_BG_AMP = 0.0
    GEO_WARP_STRUCT_AMP = 0.0
    GEO_STRUCT_INJECT = 0.0

    GEO_BG_ALPHA_MUL = 1.0
    GEO_INJECT_VAR = 0.0
    GEO_CONTRAST_BOOST = 0.0

    GEO_HUE_GLOBAL = 0.0
    GEO_HUE_FIELD_AMP = 0.0
    GEO_HUE_DRIFT_RATE = 0.0
    GEO_HUE_SPAN_MUL = 1.0

    GEO_STRATA_AMP = 0.0

    if geo_active:
        t = float(text_strength)
        tp = text_bias_target

        val = float(tp.get("valence", 0.0))
        aro = float(tp.get("arousal", 0.5))
        dom = float(tp.get("dominance", 0.5))
        unc = float(tp.get("uncertainty", 0.5))
        bur = float(tp.get("bureaucracy", 0.0))
        pas = float(tp.get("passive", 0.0))
        rea = float(tp.get("reassurance", 0.0))
        mini = float(tp.get("minimizer", 0.0))
        obf = float(tp.get("obfuscation", 0.0))

        GEO_VALENCE = clamp(val, -1.0, 1.0)
        GEO_AROUSAL = clamp(aro, 0.0, 1.0)

        # Core "geology" knobs derived from text (slow, persistent).
        GEO_ENTROPY = clamp(0.55 * obf + 0.35 * unc + 0.25 * aro, 0.0, 1.0)
        GEO_MEMORY = clamp(0.55 * (0.5 * (rea + mini)) + 0.45 * pas, 0.0, 1.0)
        GEO_PROCEDURE = clamp(bur, 0.0, 1.0)
        GEO_RIGIDITY = clamp(0.65 * dom + 0.35 * (1.0 - unc), 0.0, 1.0)

        grng = geo_rng if (geo_rng is not None) else rng

        # Low-frequency latent fields (computed once; reused every frame).
        geo_low = cv2.GaussianBlur(grng.random((H, W)).astype(np.float32), (0, 0), 22.0)
        geo_mid = cv2.GaussianBlur(grng.random((H, W)).astype(np.float32), (0, 0), 9.0)
        geo_hi = cv2.GaussianBlur(grng.random((H, W)).astype(np.float32), (0, 0), 3.0)

        geo_strata = np.clip(0.55 * geo_low + 0.35 * geo_mid + 0.10 * geo_hi, 0.0, 1.0).astype(np.float32)
        geo_entropy_mask = norm_robust(geo_mid, 10.0, 90.0)

        # Hue offset field in [-1, 1] (very low-frequency, never strobing).
        geo_hue_offset = np.clip((geo_low - 0.5) * 2.0, -1.0, 1.0).astype(np.float32)

        # Vector field for drift (curl-ish) + for warp (gradient-ish).
        gpx = cv2.Sobel(geo_strata, cv2.CV_32F, 1, 0, ksize=3)
        gpy = cv2.Sobel(geo_strata, cv2.CV_32F, 0, 1, ksize=3)

        geo_flow_vx0 = np.tanh(gpy * 1.8).astype(np.float32)
        geo_flow_vy0 = np.tanh(-gpx * 1.8).astype(np.float32)
        mag = np.sqrt(geo_flow_vx0 * geo_flow_vx0 + geo_flow_vy0 * geo_flow_vy0) + 1e-6
        geo_flow_vx0 /= mag
        geo_flow_vy0 /= mag

        geo_warp_vx0 = np.tanh(gpx * 2.2).astype(np.float32)
        geo_warp_vy0 = np.tanh(gpy * 2.2).astype(np.float32)
        magw = np.sqrt(geo_warp_vx0 * geo_warp_vx0 + geo_warp_vy0 * geo_warp_vy0) + 1e-6
        geo_warp_vx0 /= magw
        geo_warp_vy0 /= magw

        # Background-only multipliers (clamped for safety).
        flow_base = (4.0 + 18.0 * GEO_PROCEDURE + 14.0 * GEO_ENTROPY) * (0.65 + 0.55 * (1.0 - GEO_MEMORY))
        GEO_FLOW_BG_AMP = clamp(t * flow_base, 0.0, 28.0)

        flow_s = (2.0 + 10.0 * GEO_PROCEDURE + 8.0 * GEO_ENTROPY) * (0.70 + 0.50 * (1.0 - GEO_MEMORY))
        GEO_FLOW_STRUCT_AMP = clamp(t * flow_s, 0.0, 18.0)

        warp_base = 5.0 + 22.0 * GEO_ENTROPY + 10.0 * (1.0 - GEO_RIGIDITY)
        GEO_WARP_BG_AMP = clamp(t * warp_base, 0.0, 26.0)
        GEO_WARP_STRUCT_AMP = clamp(t * (0.35 * warp_base), 0.0, 10.0)

        # Keep structure alive even in silence (smooth, extremely small).
        GEO_STRUCT_INJECT = clamp(t * (0.0012 + 0.0048 * GEO_ENTROPY), 0.0, 0.008)

        # Temporal memory: normalization language => stronger persistence.
        GEO_BG_ALPHA_MUL = clamp(1.0 - t * (0.65 * GEO_MEMORY), 0.30, 1.15)

        # Spatial entropy shaping (modulates injection spatially; no flashes).
        GEO_INJECT_VAR = clamp(t * (0.75 * GEO_ENTROPY), 0.0, 0.75)
        GEO_CONTRAST_BOOST = clamp(t * (0.55 * GEO_ENTROPY), 0.0, 0.65)

        # Color drift (background only): strong but slow.
        GEO_HUE_GLOBAL = clamp(t * (18.0 * GEO_VALENCE - 10.0 * GEO_ENTROPY + 6.0 * (0.5 - GEO_MEMORY)), -26.0, 26.0)
        GEO_HUE_FIELD_AMP = clamp(t * (8.0 + 18.0 * GEO_ENTROPY), 0.0, 28.0)
        GEO_HUE_DRIFT_RATE = clamp(t * (0.010 + 0.040 * GEO_AROUSAL + 0.020 * GEO_ENTROPY), 0.0, 0.06)
        GEO_HUE_SPAN_MUL = clamp(1.0 + t * (0.35 * GEO_ENTROPY - 0.20 * GEO_MEMORY), 0.70, 1.55)

        # Static strata added to height (persistent topology/contrast shift).
        GEO_STRATA_AMP = clamp(t * (0.035 + 0.060 * GEO_PROCEDURE + 0.035 * GEO_ENTROPY), 0.0, 0.13)

        # Very slow phase drift (radians per frame).
        geo_phase_rate = (0.00035 + 0.00135 * GEO_AROUSAL) * (0.70 + 0.30 * (1.0 - GEO_MEMORY))

        # Prealloc for per-frame rotated vectors (avoid large per-frame allocations).
        geo_fx = np.zeros((H, W), dtype=np.float32)
        geo_fy = np.zeros((H, W), dtype=np.float32)
        geo_wx = np.zeros((H, W), dtype=np.float32)
        geo_wy = np.zeros((H, W), dtype=np.float32)

        if debug_fields:
            print(
                f"GEOLOGY active strength={t:.2f} entropy={GEO_ENTROPY:.3f} memory={GEO_MEMORY:.3f} "
                f"procedure={GEO_PROCEDURE:.3f} rigidity={GEO_RIGIDITY:.3f} "
                f"valence={GEO_VALENCE:.3f} arousal={GEO_AROUSAL:.3f}"
            )
    # -------------------------
    # Render loop
    # -------------------------

    hue_phase = 0.0
    light_angle = 0.0

    for i in range(n_frames):
        if i % 200 == 0:
            print(f"Rendering {i}/{n_frames} ({100.0 * i / max(1, n_frames):.1f}%)")

        # --- update text bias (slow)
        if bias_active:
            for k in bias.keys():
                bias[k] += BIAS_ALPHA * (text_bias_target[k] - bias[k])

            # compress to modifiers (0..1), scaled by text_strength
            O = clamp(bias["obfuscation"] * text_strength, 0.0, 1.0)
            B = clamp(bias["bureaucracy"] * text_strength, 0.0, 1.0)
            P = clamp(bias["passive"] * text_strength, 0.0, 1.0)
            R = clamp(bias["reassurance"] * text_strength, 0.0, 1.0)
            U = clamp(bias["uncertainty"] * text_strength, 0.0, 1.0)
            Vv = clamp(bias["valence"] * text_strength, -1.0, 1.0)
        else:
            O = B = P = R = U = 0.0
            Vv = 0.0

        # --- audio controls (slow)
        a_sub = float(sub_bg[i])
        a_bass = float(bass_bg[i])
        a_lowmid = float(lowmid_bg[i])
        a_mid = float(mid_bg[i])
        a_highmid = float(highmid_bg[i])
        a_air = float(air_bg[i])

        a_rms = float(rms_bg[i])
        a_onset = float(onset_bg[i])
        a_cent = float(cent_bg[i])
        a_flat = float(flat_bg[i])
        a_centd = float(centd_bg[i])
        a_bwd = float(bwd_bg[i])
        a_cresc = float(cresc_bg[i])

        # --- audio controls (fast / symbol)
        s_bass = float(bass_sym[i])
        s_mid = float(mid_sym[i])
        s_air = float(air_sym[i])
        s_onset = float(onset_sym[i])

        # --- event burst (onset-driven)
        # thresholded onset turns into a shock that decays smoothly
        event = clamp((onset_n[i] - 0.72) / 0.28, 0.0, 1.0)
        burst = max(burst * BURST_DECAY, event ** 0.65)

        # --- derived "intensity" / "density" scalars
        intensity = clamp(0.50 * a_rms + 0.18 * a_bass + 0.18 * a_highmid + 0.14 * a_onset, 0.0, 1.0)
        energy = intensity ** 2.2  # expands range: quiet stays quiet; loud becomes much larger
        aggression = clamp(0.45 * a_highmid + 0.35 * a_air + 0.20 * a_flat, 0.0, 1.0) ** 1.6
        instability = clamp(0.55 * a_centd + 0.45 * a_bwd, 0.0, 1.0) ** 1.3
        crescendo = clamp(a_cresc * 18.0, 0.0, 1.0) ** 1.2


        # -------------------------
        # Text geology update (BACKGROUND ONLY, ultra-slow)
        # -------------------------

        if geo_active:
            # Very slow drift: no spikes, no thresholds, no sync points.
            # Slight coupling to energy preserves "single organism" feel without creating events.
            geo_phase += geo_phase_rate * (0.85 + 0.15 * energy)

            c = np.float32(math.cos(geo_phase))
            s = np.float32(math.sin(geo_phase))

            # Drift vectors -> geo_fx/geo_fy (in-place)
            np.multiply(geo_flow_vx0, c, out=geo_fx)
            geo_fx -= geo_flow_vy0 * s
            np.multiply(geo_flow_vx0, s, out=geo_fy)
            geo_fy += geo_flow_vy0 * c

            # Warp vectors -> geo_wx/geo_wy with a very slow modulation
            mod = np.float32(0.70 + 0.30 * math.sin(0.55 * geo_phase + 1.7))
            np.multiply(geo_warp_vx0, c * mod, out=geo_wx)
            geo_wx -= geo_warp_vy0 * (s * mod)
            np.multiply(geo_warp_vx0, s * mod, out=geo_wy)
            geo_wy += geo_warp_vy0 * (c * mod)

        # ============================================================
        # ADDITIVE FIELDS (computed once per frame; audio triggers only)
        # ============================================================

        alpha_val = 0.0
        beta_val = 0.0
        gamma_val = 0.0
        neutron_val = 0.0

        # Text-derived targets (no time gating; no events)
        if bias_active:
            dom = float(bias.get("dominance", 0.5))
            unc = float(bias.get("uncertainty", 0.5))
            bur = float(bias.get("bureaucracy", 0.0))
            pas = float(bias.get("passive", 0.0))
            rea = float(bias.get("reassurance", 0.0))
            mini = float(bias.get("minimizer", 0.0))
            obf = float(bias.get("obfuscation", 0.0))
        else:
            dom = 0.5
            unc = 0.5
            bur = pas = rea = mini = obf = 0.0

        alpha_target = smoothstep(dom, 0.45, 0.65) * (1.0 - unc)  # assertive/absolute proxy
        beta_target = clamp(bur, 0.0, 1.0)  # procedural proxy
        gamma_target = clamp(0.35 * unc + 0.25 * rea + 0.25 * pas + 0.15 * mini, 0.0, 1.0)  # normalization proxy
        obf_target = clamp(obf, 0.0, 1.0)

        # Very slow ramps (no spikes)
        if alpha_strength > 1e-6:
            alpha_state += 0.0015 * ((alpha_target * alpha_strength) - alpha_state)
            alpha_val = clamp(alpha_state, 0.0, 1.0)

        if beta_strength > 1e-6:
            beta_state += 0.0012 * ((beta_target * beta_strength) - beta_state)
            beta_val = clamp(beta_state, 0.0, 1.0)

        if gamma_strength > 1e-6:
            gamma_state += GAMMA_RAMP_ALPHA * ((gamma_target * gamma_strength) - gamma_state)
            gamma_val = clamp(gamma_state, 0.0, 1.0)

        # Beta direction drift (audio-driven integrator; no new oscillator/timebase)
        if beta_val > 1e-6:
            drift = 0.012 * beta_val * (0.10 + 0.90 * energy) * (0.15 + a_lowmid + 0.60 * a_mid)
            beta_theta = (beta_theta + drift) % (2.0 * math.pi)

        # Neutron field (rare): audio gates; text scales only
        if neutron_strength > 1e-6:
            trig = smoothstep(burst, 0.55, 0.90) * smoothstep(instability, 0.40, 0.80)  # AUDIO ONLY
            neutron_in = trig * obf_target * neutron_strength
            neutron_state = clamp(
                neutron_state * NEUTRON_DECAY + (1.0 - NEUTRON_DECAY) * neutron_in,
                0.0, 1.0
            )
            neutron_val = neutron_state

        if debug_fields and (i % 200 == 0):
            print(
                f"FIELDS alpha={alpha_val:.3f} beta={beta_val:.3f} "
                f"gamma={gamma_val:.3f} neutron={neutron_val:.3f} "
                f"beta_theta={beta_theta:.2f}"
            )

        # -------------------------
        # Conditional palette expansion (safe, smoothed)
        # -------------------------

        palette_target = clamp((energy - 0.35) * 1.25 + 0.85 * burst + 0.35 * aggression, 0.0, 1.0)
        # hysteresis: open faster than close
        if palette_target > palette_open:
            palette_open += 0.020 * (palette_target - palette_open)
        else:
            palette_open += 0.008 * (palette_target - palette_open)

        # -------------------------
        # Effective parameters (audio + optional text bias)
        # -------------------------

        pressure_decay = clamp(PRESSURE_DECAY + 0.006 * R + 0.008 * P + 0.006 * U, 0.972, 0.997)
        struct_decay = clamp(STRUCT_DECAY + 0.010 * R + 0.010 * B, 0.970, 0.998)

        # more expression: flow scales nonlinearly with energy + burst
        flow_scale = (
            FLOW_SCALE_BASE
            + FLOW_BASS_GAIN * (a_bass ** 1.1) * (0.55 + 0.95 * energy)
            + FLOW_MID_GAIN * (a_mid ** 1.0) * (0.40 + 0.80 * energy)
            + 70.0 * burst
        )

        # curl increases with instability for more folding
        flow_curl = clamp(FLOW_CURL_BASE + 0.22 * instability + 0.10 * aggression, 0.34, 0.80)

        # Text geology: biases the *strength* of folding without creating events.
        if geo_active:
            flow_scale *= (1.0 + 0.18 * GEO_ENTROPY - 0.10 * GEO_MEMORY)
            flow_curl = clamp(flow_curl + 0.10 * GEO_ENTROPY - 0.08 * GEO_MEMORY, 0.34, 0.86)

        inject_rate = clamp(
            INJECT_BASE * (1.0 + 0.9 * energy + 1.1 * burst) * (1.0 + 0.35 * U - 0.25 * P),
            0.0015, 0.020
        )

        if geo_active:
            inject_rate = clamp(inject_rate * (1.0 + 0.22 * GEO_ENTROPY - 0.18 * GEO_MEMORY), 0.0010, 0.030)

        dye_sigma = clamp(DYE_SIGMA_BASE * (1.0 + 0.25 * R + 0.10 * B - 0.35 * energy), 0.75, 2.40)
        detail_sigma = clamp(DETAIL_SIGMA_BASE * (1.0 + 0.30 * R - 0.15 * energy), 1.20, 3.10)

        if geo_active:
            dye_sigma = clamp(dye_sigma * (1.0 + 0.35 * GEO_MEMORY - 0.25 * GEO_ENTROPY), 0.65, 2.90)
            detail_sigma = clamp(detail_sigma * (1.0 + 0.25 * GEO_MEMORY - 0.18 * GEO_ENTROPY), 1.00, 3.60)

        # less smoothing during intense sections, but clamped to avoid strobe
        bg_alpha = clamp(
            BG_ALPHA_BASE * (0.90 + 0.85 * energy + 0.65 * burst) * (1.0 - 0.35 * O),
            0.040, 0.160
        )
        # Gamma field: more smoothing, globally, extremely slow
        if gamma_val > 1e-6:
            bg_alpha = clamp(bg_alpha * (1.0 - gamma_val * GAMMA_BG_ALPHA_REDUCE_MAX), 0.03, 0.16)

        # Text geology: background temporal memory (slow, persistent)
        if geo_active:
            bg_alpha = clamp(bg_alpha * GEO_BG_ALPHA_MUL, 0.02, 0.18)

        # -------------------------
        # Channel 1: Pressure field (bass + sub + burst)
        # -------------------------

        if alpha_val > 1e-6 and (alpha_mask is not None):
            local_decay = np.clip(
                pressure_decay + (ALPHA_DECAY_BOOST_MAX * alpha_val) * alpha_mask,
                0.0, 0.999
            ).astype(np.float32)
            pressure *= local_decay
        else:
            pressure *= pressure_decay

        pressure = cv2.GaussianBlur(pressure, (0, 0), PRESSURE_DIFFUSE)

        rot_bg = (i * 0.007) + (0.015 * a_bass) + (0.020 * burst)
        a0 = math.radians(90.0) + rot_bg
        a1 = math.radians(210.0) + rot_bg
        a2 = math.radians(330.0) + rot_bg

        inj_r = int(SYMBOL_RADIUS * (0.58 + 0.08 * energy))

        add_splat(pressure, *polar_xy(cx, cy, inj_r, a0), radius=int(SYMBOL_RADIUS * 0.24), amount=0.34 * a_bass + 0.18 * burst)
        add_splat(pressure, *polar_xy(cx, cy, inj_r, a1), radius=int(SYMBOL_RADIUS * 0.22), amount=0.26 * a_mid + 0.12 * burst)
        add_splat(pressure, *polar_xy(cx, cy, inj_r, a2), radius=int(SYMBOL_RADIUS * 0.19), amount=0.20 * a_air + 0.10 * burst)

        add_splat(
            pressure, cx, cy,
            radius=int(SYMBOL_RADIUS * (0.10 + 0.24 * a_sub + 0.10 * a_rms)),
            amount=0.12 * a_sub + 0.09 * a_rms + 0.10 * burst
        )

        if burst > 0.01:
            ring_r = int(SYMBOL_RADIUS * (0.75 + 0.55 * burst))
            add_splat(pressure, cx, cy, radius=ring_r, amount=0.12 * burst)
            add_splat(pressure, cx, cy, radius=max(2, ring_r - int(SYMBOL_RADIUS * 0.18)), amount=-0.12 * burst)

        pressure = np.clip(pressure, -PRESSURE_CLIP, PRESSURE_CLIP)

        p_gx = cv2.Sobel(pressure, cv2.CV_32F, 1, 0, ksize=3)
        p_gy = cv2.Sobel(pressure, cv2.CV_32F, 0, 1, ksize=3)

        flow_x = (p_gx * (1.0 - flow_curl) + p_gy * flow_curl) * flow_scale
        flow_y = (p_gy * (1.0 - flow_curl) - p_gx * flow_curl) * flow_scale

        # Beta field: anisotropy with magnitude preservation (no speed increase)
        if beta_val > 1e-6:
            ux = math.cos(beta_theta)
            uy = math.sin(beta_theta)

            proj = flow_x * ux + flow_y * uy
            perp_x = flow_x - proj * ux
            perp_y = flow_y - proj * uy

            k = beta_val * BETA_ANISO_MAX
            proj2 = proj * (1.0 + k)
            perp_x2 = perp_x * (1.0 - k)
            perp_y2 = perp_y * (1.0 - k)

            fx2 = proj2 * ux + perp_x2
            fy2 = proj2 * uy + perp_y2

            mag = np.sqrt(flow_x * flow_x + flow_y * flow_y) + 1e-9
            mag2 = np.sqrt(fx2 * fx2 + fy2 * fy2) + 1e-9
            flow_x = fx2 * (mag / mag2)
            flow_y = fy2 * (mag / mag2)

        # -------------------------
        # Channel 2: Structure warp field (centroid/bw/flatness + burst)
        # -------------------------

        structure *= struct_decay
        structure = cv2.GaussianBlur(structure, (0, 0), 3.0)

        if geo_active:
            map_xs = (grid_x + flow_x * 0.22 + geo_fx * GEO_FLOW_STRUCT_AMP + geo_wx * GEO_WARP_STRUCT_AMP).astype(np.float32)
            map_ys = (grid_y + flow_y * 0.22 + geo_fy * GEO_FLOW_STRUCT_AMP + geo_wy * GEO_WARP_STRUCT_AMP).astype(np.float32)
        else:
            map_xs = (grid_x + flow_x * 0.22).astype(np.float32)
            map_ys = (grid_y + flow_y * 0.22).astype(np.float32)

        structure = cv2.remap(structure, map_xs, map_ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)

        # Text geology keeps the structural field alive even in silence (slow, smooth).
        if geo_active and (GEO_STRUCT_INJECT > 1e-8) and (geo_strata is not None):
            structure += (geo_strata - 0.5) * (2.0 * GEO_STRUCT_INJECT)

        s_inj = (0.22 * instability + 0.18 * aggression + 0.28 * burst)
        if s_inj > 0.0001:
            rot_s = (i * 0.004) + 0.010 * a_cent + 0.040 * burst
            for kk, ang_deg in enumerate((20.0, 140.0, 260.0)):
                ang = math.radians(ang_deg) + rot_s
                rr = int(SYMBOL_RADIUS * (1.05 + 0.35 * energy))
                xk, yk = polar_xy(cx, cy, rr, ang)
                add_splat(structure, xk, yk, radius=int(SYMBOL_RADIUS * (0.18 + 0.05 * kk)), amount=(0.10 + 0.20 * kk) * s_inj)

            add_splat(structure, cx, cy, radius=int(SYMBOL_RADIUS * (0.55 + 0.45 * burst)), amount=0.20 * s_inj)

        structure = np.clip(structure, -2.2, 2.2)

        s_gx = cv2.Sobel(structure, cv2.CV_32F, 1, 0, ksize=3)
        s_gy = cv2.Sobel(structure, cv2.CV_32F, 0, 1, ksize=3)

        warp_amp = 8.0 + 52.0 * energy + 90.0 * burst + 32.0 * instability
        if neutron_val > 1e-6:
            warp_amp *= (1.0 + neutron_val * NEUTRON_WARP_BOOST_MAX)

        warp_x = np.tanh(s_gx * 0.65) * warp_amp
        warp_y = np.tanh(s_gy * 0.65) * warp_amp

        shear = (0.020 * crescendo + 0.028 * energy + 0.040 * burst)
        shear_ang = (i * 0.0025) + 2.0 * a_cent + 0.8 * (Vv)
        shx = shear * math.cos(shear_ang)
        shy = shear * math.sin(shear_ang)

        shear_x = shx * (grid_y - cy)
        shear_y = shy * (grid_x - cx)

        if geo_active:
            map_x = (grid_x + flow_x + warp_x + shear_x + geo_fx * GEO_FLOW_BG_AMP + geo_wx * GEO_WARP_BG_AMP).astype(np.float32)
            map_y = (grid_y + flow_y + warp_y + shear_y + geo_fy * GEO_FLOW_BG_AMP + geo_wy * GEO_WARP_BG_AMP).astype(np.float32)
        else:
            map_x = (grid_x + flow_x + warp_x + shear_x).astype(np.float32)
            map_y = (grid_y + flow_y + warp_y + shear_y).astype(np.float32)

        # -------------------------
        # Channel 3: Dye + detail fields
        # -------------------------

        adv_dye = cv2.remap(dye, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)

        dye_inject = inject_rate + (0.010 * (a_lowmid ** 1.2) + 0.010 * (a_mid ** 1.1)) * (0.25 + 0.85 * energy) + 0.012 * burst
        dye_inject = clamp(dye_inject, 0.0015, 0.060)

        inj_noise = cv2.GaussianBlur(rng.random((H, W)).astype(np.float32), (0, 0), 8.0)

        # Text geology: spatial entropy (background-only, static mask, no flicker)
        if geo_active and (GEO_INJECT_VAR > 1e-6) and (geo_entropy_mask is not None):
            em = (geo_entropy_mask * 2.0 - 1.0).astype(np.float32)  # [-1,1]
            dye_inj_map = (dye_inject * (1.0 + GEO_INJECT_VAR * em)).astype(np.float32)
            dye_inj_map = np.clip(dye_inj_map, 0.0010, 0.090).astype(np.float32)
            dye = adv_dye + dye_inj_map * (inj_noise - adv_dye)
        else:
            dye = (1.0 - dye_inject) * adv_dye + dye_inject * inj_noise

        dye = cv2.GaussianBlur(dye, (0, 0), dye_sigma)

        adv_detail = cv2.remap(detail, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        d_inj = 0.006 + 0.012 * (a_air ** 1.1) + 0.014 * aggression + 0.010 * burst
        d_inj = clamp(d_inj, 0.003, 0.080)

        dnoise = cv2.GaussianBlur(rng.random((H, W)).astype(np.float32), (0, 0), 2.2)

        if geo_active and (GEO_INJECT_VAR > 1e-6) and (geo_entropy_mask is not None):
            em = (geo_entropy_mask * 2.0 - 1.0).astype(np.float32)  # [-1,1]
            d_inj_map = (d_inj * (1.0 + 0.55 * GEO_INJECT_VAR * em)).astype(np.float32)
            d_inj_map = np.clip(d_inj_map, 0.0020, 0.110).astype(np.float32)
            detail = adv_detail + d_inj_map * (dnoise - adv_detail)
        else:
            detail = (1.0 - d_inj) * adv_detail + d_inj * dnoise

        detail = cv2.GaussianBlur(detail, (0, 0), detail_sigma)

        contrast = 1.0 + 1.10 * energy + 1.35 * burst

        if geo_active:
            contrast *= (1.0 + GEO_CONTRAST_BOOST)
        dye = np.clip((dye - 0.5) * contrast + 0.5, 0.0, 1.0)
        detail = np.clip((detail - 0.5) * (0.85 + 0.55 * aggression + 0.45 * burst) + 0.5, 0.0, 1.0)

        struct_norm = np.clip((structure / (2.2 + 1e-9)) * 0.5 + 0.5, 0.0, 1.0).astype(np.float32)
        height = np.clip(0.70 * dye + 0.22 * detail + (0.08 + 0.12 * energy) * (struct_norm - 0.5), 0.0, 1.0).astype(np.float32)

        if geo_active and (GEO_STRATA_AMP > 1e-8) and (geo_strata is not None):
            height = np.clip(height + GEO_STRATA_AMP * ((geo_strata - 0.5) * 2.0), 0.0, 1.0).astype(np.float32)

        # -------------------------
        # Shading for depth
        # -------------------------

        light_angle += 0.006 + 0.040 * a_mid + 0.020 * instability + 0.060 * burst
        lx = math.cos(light_angle)
        ly = math.sin(light_angle)
        lz = 0.76

        hx = cv2.Sobel(height, cv2.CV_32F, 1, 0, ksize=3)
        hy = cv2.Sobel(height, cv2.CV_32F, 0, 1, ksize=3)

        bump = 1.05 + 2.6 * a_mid + 1.2 * aggression + 2.0 * burst
        bump = clamp(bump, 0.8, 6.0)

        # Alpha field: increase "weight" near core only (no direction changes)
        if alpha_val > 1e-6 and (alpha_mask is not None):
            bump_map = (1.0 + (ALPHA_BUMP_BOOST_MAX * alpha_val) * alpha_mask).astype(np.float32)
            nx = -hx * bump * bump_map
            ny = -hy * bump * bump_map
        else:
            nx = -hx * bump
            ny = -hy * bump

        nz = np.ones_like(nx, dtype=np.float32)

        inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz + 1e-9)
        nx *= inv_len
        ny *= inv_len
        nz *= inv_len

        shade = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)

        hxv = lx
        hyv = ly
        hzv = lz + 1.0
        inv_h = 1.0 / math.sqrt(hxv * hxv + hyv * hyv + hzv * hzv)
        hxv *= inv_h
        hyv *= inv_h
        hzv *= inv_h
        spec = np.clip(nx * hxv + ny * hyv + nz * hzv, 0.0, 1.0) ** 26.0

        # -------------------------
        # HSV background composition
        # -------------------------

        hue_phase += (0.08 + 0.25 * a_bass) * (1.0 + 0.45 * energy + 0.55 * burst)
        if geo_active:
            hue_phase += GEO_HUE_DRIFT_RATE

        hue_span = 14.0 * (1.0 + 0.75 * palette_open)
        if geo_active:
            hue_span *= GEO_HUE_SPAN_MUL
        if gamma_val > 1e-6:
            hue_span *= (1.0 - gamma_val * GAMMA_HUESPAN_TIGHTEN_MAX)

        # Background hue base (audio-driven) + optional text geology offsets (BACKGROUND ONLY).
        # Keep a separate sym_hue_base for the trefoil so text never alters symbol hue.
        sym_hue_base = 62.0 + 34.0 * palette_open * math.sin(0.0009 * i + 2.2 * a_cent)

        bg_hue_base = sym_hue_base
        if geo_active:
            bg_hue_base += GEO_HUE_GLOBAL
        else:
            bg_hue_base += 6.0 * Vv

        ripple = 0.0
        if burst > 0.001:
            ripple = 0.11 * (burst ** 1.2) * np.sin(rdist * 0.020 - i * 0.22)

        geo_hue = 0.0
        if geo_active and (geo_hue_offset is not None):
            geo_hue = GEO_HUE_FIELD_AMP * geo_hue_offset

        h = (bg_hue_base + geo_hue + (hue_span * (height * 2.0 - 1.0)) + hue_phase + 10.0 * ripple) % 180.0
        h8 = h.astype(np.uint8)

        sat_base = 170.0 * (1.0 + 0.35 * palette_open) * (1.0 - 0.10 * a_flat)

        if geo_active:
            sat_base = sat_base * (1.0 - 0.22 * GEO_MEMORY) + 18.0 * GEO_ENTROPY
        sat = sat_base + 60.0 * a_mid + 35.0 * a_air + 40.0 * palette_open * (aggression + 0.6 * burst)
        sat_img = np.clip(sat * (0.78 + 0.22 * height), 0, 255).astype(np.uint8)

        if geo_active and (geo_entropy_mask is not None):
            sat_f = sat_img.astype(np.float32)
            sat_f += (22.0 * GEO_ENTROPY) * ((geo_entropy_mask - 0.5) * 2.0)
            sat_img = np.clip(sat_f, 0, 255).astype(np.uint8)

        # Gamma field: global saturation compression (slow, non-pulsing)
        if gamma_val > 1e-6:
            sat_floor = float(sat_base)
            sat_f = sat_img.astype(np.float32)
            sat_f = sat_floor + (sat_f - sat_floor) * (1.0 - gamma_val * GAMMA_SAT_COMP_MAX)
            sat_img = np.clip(sat_f, 0, 255).astype(np.uint8)

        val_base = 18.0 + 12.0 * (palette_open ** 1.2) - 8.0 * max(0.0, -Vv)
        val = val_base + 210.0 * (height ** 1.35)
        val *= (1.0 - 0.58) + 0.58 * (0.52 + 0.48 * shade)
        val += 18.0 * a_rms + (22.0 * (0.7 + 0.8 * palette_open) * spec)
        val = np.clip(val, 0, 255).astype(np.uint8)

        hsv_img[..., 0] = h8
        hsv_img[..., 1] = sat_img
        hsv_img[..., 2] = val

        bg = cv2.cvtColor(hsv_img, cv2.COLOR_HSV2BGR).astype(np.float32)

        vig = clamp(0.20 + 0.42 * (a_bass ** 1.1), 0.0, 0.85)
        bg *= (1.0 - vig) + (vig * vignette[:, :, None])

        if bg_prev is None:
            bg_prev = bg.copy()
        else:
            bg_prev = (1.0 - bg_alpha) * bg_prev + bg_alpha * bg

        frame_f = bg_prev.copy()

        # -------------------------
        # Contours
        # -------------------------

        if enable_contours:
            levels = int(clamp(12 + 30 * (a_mid ** 1.1) + 18 * energy + 22 * burst, 10, 70))
            q = np.floor(height * float(levels)).astype(np.uint8)
            edges = cv2.morphologyEx(q, cv2.MORPH_GRADIENT, contour_kernel)
            edges = (edges > 0).astype(np.uint8) * 255

            sigma = 1.15 + 1.20 * palette_open
            if neutron_val > 1e-6:
                sigma += neutron_val * NEUTRON_CONTOUR_BLUR_BOOST
            edges_blur = gaussian_blur_u8(edges, sigma)

            contour_alpha = (edges_blur.astype(np.float32) / 255.0)
            contour_alpha *= (0.06 + 0.20 * a_highmid + 0.20 * energy + 0.25 * burst)
            contour_alpha *= (0.70 + 1.10 * palette_open)

            if neutron_val > 1e-6:
                contour_alpha *= (1.0 - neutron_val * NEUTRON_CONTOUR_FADE_MAX)

            alpha_add(frame_f, (220, 255, 230), contour_alpha, strength=1.0)

        # -------------------------
        # Particles
        # -------------------------

        if enable_particles:
            trail_decay = clamp(0.945 + 0.020 * palette_open + 0.020 * energy + 0.030 * burst, 0.90, 0.985)
            if beta_val > 1e-6:
                trail_decay = clamp(trail_decay + beta_val * BETA_TRAIL_BOOST_MAX, 0.90, 0.995)

            trail *= trail_decay

            xi = np.clip(px.astype(np.int32), 0, W - 1)
            yi = np.clip(py.astype(np.int32), 0, H - 1)

            fx = flow_x[yi, xi] + warp_x[yi, xi]
            fy = flow_y[yi, xi] + warp_y[yi, xi]

            speed = (0.40 + 1.20 * (a_bass ** 1.1) + 0.85 * energy + 1.10 * burst)

            jitter = (0.22 * a_air + 0.18 * aggression) * (0.25 + 0.75 * palette_open)
            if jitter > 1e-6:
                px += rng.normal(0.0, jitter, size=px.shape).astype(np.float32)
                py += rng.normal(0.0, jitter, size=py.shape).astype(np.float32)

            px = (px + fx * (0.006 * speed)).astype(np.float32)
            py = (py + fy * (0.006 * speed)).astype(np.float32)

            px %= float(W)
            py %= float(H)

            xi2 = np.clip(px.astype(np.int32), 0, W - 1)
            yi2 = np.clip(py.astype(np.int32), 0, H - 1)

            deposit = (0.06 + 0.38 * a_highmid + 0.22 * a_air + 0.28 * energy + 0.45 * burst)
            np.add.at(trail, (yi2, xi2), deposit)
            np.clip(trail, 0.0, 1.0, out=trail)

            trail_u8 = np.clip(trail * 255.0, 0, 255).astype(np.uint8)
            trail_sigma = 1.25 + 1.10 * palette_open
            if beta_val > 1e-6:
                trail_sigma += beta_val * BETA_TRAIL_BLUR_BOOST

            trail_blur = gaussian_blur_u8(trail_u8, trail_sigma)
            trail_alpha = (trail_blur.astype(np.float32) / 255.0) * (0.08 + 0.22 * a_air + 0.18 * palette_open)
            alpha_add(frame_f, (60, 255, 90), trail_alpha, strength=1.0)

        # -------------------------
        # Aura from pressure
        # -------------------------

        aura = np.clip(np.abs(pressure) / 2.6, 0.0, 1.0)
        aura_u8 = np.clip(aura * 255.0, 0, 255).astype(np.uint8)
        aura_blur = cv2.GaussianBlur(aura_u8, (0, 0), 10.0)
        aura_alpha = (aura_blur.astype(np.float32) / 255.0) * (0.08 + 0.25 * a_mid + 0.20 * energy + 0.25 * burst)
        alpha_add(frame_f, (60, 255, 90), aura_alpha, strength=0.70)

        # =========================
        # Reactive trefoil symbol
        # =========================

        rot_base = (i * 0.10) + (burst * 14.0)

        pulse = (0.55 * s_bass + 0.25 * s_onset + 0.20 * a_rms)
        scale = 1.0 + 0.060 * pulse
        sym_r = int(260 * scale)

        for bm in blade_masks:
            bm.fill(0)
        dot_mask.fill(0)
        ring_mask.fill(0)
        combined_mask.fill(0)

        blade_band = [s_bass, s_mid, s_air]
        blade_hue_offsets = [-18.0, 0.0, +18.0]

        for j in range(3):
            band = float(blade_band[j])
            phase = float(blade_phase[j])
            phase2 = float(blade_phase2[j])

            wob = (0.15 + 0.85 * band)
            offx = int(8.0 * math.sin(0.017 * i + phase) * wob + 6.0 * burst * math.sin(0.033 * i + phase2))
            offy = int(8.0 * math.cos(0.015 * i + phase2) * wob + 6.0 * burst * math.cos(0.029 * i + phase))

            cxx = cx + offx
            cyy = cy + offy

            micro_rot = (4.5 * band + 3.0 * burst) * math.sin(0.010 * i + phase)
            blade_rot = rot_base + micro_rot

            span = 62.0 * (0.80 + 0.50 * (band ** 1.1) + 0.35 * burst + 0.15 * energy)
            span = clamp(span, 44.0, 98.0)

            base_angle = [90.0, 210.0, 330.0][j]
            start = base_angle + blade_rot - span * 0.5
            end = base_angle + blade_rot + span * 0.5

            ax = int(sym_r * (1.0 + 0.05 * band + 0.04 * burst + 0.03 * math.sin(0.011 * i + phase2)))
            ay = int(sym_r * (1.0 - 0.03 * band + 0.03 * burst + 0.03 * math.cos(0.013 * i + phase)))

            inner = int(sym_r * 0.43 * (1.0 - 0.10 * band + 0.08 * burst))
            inner = max(3, inner)
            inx = int(ax * (inner / max(1, sym_r)))
            iny = int(ay * (inner / max(1, sym_r)))

            cv2.ellipse(blade_masks[j], (cxx, cyy), (ax, ay), 0.0, start, end, 255, -1, lineType=cv2.LINE_AA)
            cv2.ellipse(blade_masks[j], (cxx, cyy), (inx, iny), 0.0, start, end, 0, -1, lineType=cv2.LINE_AA)

        hole_r = int(sym_r * 0.19 * (1.0 + 0.10 * burst))
        hole_r = max(2, hole_r)
        for j in range(3):
            cv2.circle(blade_masks[j], (cx, cy), hole_r, 0, -1, lineType=cv2.LINE_AA)

        dot_r = int(sym_r * 0.075 * (0.75 + 0.55 * a_sub + 0.35 * a_rms + 0.35 * burst))
        dot_r = max(2, dot_r)
        cv2.circle(dot_mask, (cx, cy), dot_r, 255, -1, lineType=cv2.LINE_AA)

        ring_th = int(clamp(2 + 6 * (a_air ** 1.2) + 7 * burst + 3 * palette_open, 2, 14))
        ring_r = int(sym_r * (1.03 + 0.03 * (a_air + burst)))
        cv2.circle(ring_mask, (cx, cy), ring_r, 255, ring_th, lineType=cv2.LINE_AA)

        combined_mask[:] = blade_masks[0]
        cv2.bitwise_or(combined_mask, blade_masks[1], combined_mask)
        cv2.bitwise_or(combined_mask, blade_masks[2], combined_mask)
        cv2.bitwise_or(combined_mask, dot_mask, combined_mask)

        shadow = cv2.warpAffine(
            combined_mask,
            np.float32([[1, 0, 8], [0, 1, 10]]),
            (W, H),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0
        )
        shadow_blur = gaussian_blur_u8(shadow, 7.0)
        shadow_alpha = (shadow_blur.astype(np.float32) / 255.0) * (0.55 + 0.35 * energy)
        alpha_dark(frame_f, shadow_alpha, strength=0.55)

        outline_th = int(clamp(3 + 6 * (a_highmid ** 1.1) + 7 * burst, 3, 16))
        outline_u8 = mask_outline(combined_mask, outline_th)
        outline_alpha = (outline_u8.astype(np.float32) / 255.0) * (0.75 + 0.55 * palette_open)
        alpha_add(frame_f, (10, 10, 10), outline_alpha, strength=1.0)

        for j in range(3):
            band = float(blade_band[j])

            blade_h = (sym_hue_base + blade_hue_offsets[j] * palette_open) % 180.0
            blade_col = hsv_to_bgr_tuple(blade_h, 220.0, 255.0)

            tint = 0.10 + 0.25 * palette_open * (0.35 + 0.65 * band)
            base_col = (
                int((1.0 - tint) * 245 + tint * blade_col[0]),
                int((1.0 - tint) * 245 + tint * blade_col[1]),
                int((1.0 - tint) * 245 + tint * blade_col[2]),
            )

            a_mask = (blade_masks[j].astype(np.float32) / 255.0)
            alpha_over(frame_f, base_col, a_mask)

            glow_sigma = 8.0 + 9.0 * palette_open + 6.0 * band + 10.0 * burst
            glow_u8 = gaussian_blur_u8(blade_masks[j], glow_sigma)
            glow_alpha = (glow_u8.astype(np.float32) / 255.0) * (0.40 + 0.90 * band + 1.00 * burst + 0.55 * palette_open)
            alpha_add(frame_f, blade_col, glow_alpha, strength=1.0)

        dot_col = hsv_to_bgr_tuple((sym_hue_base - 8.0) % 180.0, 180.0, 255.0)
        a_dot = (dot_mask.astype(np.float32) / 255.0)
        alpha_over(frame_f, (245, 245, 245), a_dot)

        dot_glow = gaussian_blur_u8(dot_mask, 9.0 + 12.0 * burst)
        dot_glow_a = (dot_glow.astype(np.float32) / 255.0) * (0.45 + 0.95 * a_sub + 0.55 * burst)
        alpha_add(frame_f, dot_col, dot_glow_a, strength=1.0)

        ring_col = hsv_to_bgr_tuple((sym_hue_base + 30.0 * palette_open) % 180.0, 210.0, 255.0)
        a_ring = (ring_mask.astype(np.float32) / 255.0) * (0.55 + 0.35 * palette_open + 0.55 * burst)
        alpha_add(frame_f, ring_col, a_ring, strength=1.0)

        ring_glow = gaussian_blur_u8(ring_mask, 6.0 + 10.0 * burst + 6.0 * palette_open)
        ring_glow_a = (ring_glow.astype(np.float32) / 255.0) * (0.25 + 0.55 * a_air + 0.75 * burst + 0.40 * palette_open)
        alpha_add(frame_f, ring_col, ring_glow_a, strength=1.0)

        # -------------------------
        # Spectrum ring
        # -------------------------

        lo = max(0, i - 1)
        hi = min(n_total, i + 2)
        fft_frame = np.mean(S[:, lo:hi], axis=1).astype(np.float32)
        fft_frame /= (np.max(fft_frame) + 1e-9)

        ring_vals = np.interp(ring_freqs, freqs, fft_frame).astype(np.float32)
        ring_vals *= eq_weights
        ring_vals /= (np.max(ring_vals) + 1e-9)

        ring_vals = 0.60 * ring_prev + 0.40 * ring_vals
        ring_prev[:] = ring_vals

        ring_gain = 110.0 * (0.60 + 0.55 * energy + 0.65 * burst + 0.40 * a_air)
        disp = (ring_vals ** 1.25) * ring_gain
        rr = (float(sym_r) + disp).astype(np.float32)

        xs = (cx + rr * ring_cos).astype(np.int32)
        ys = (cy + rr * ring_sin).astype(np.int32)
        pts = np.stack([xs, ys], axis=1).reshape(-1, 1, 2)

        ring_layer = np.zeros((H, W, 3), dtype=np.uint8)
        cv2.polylines(ring_layer, [pts], isClosed=True, color=(255, 255, 255), thickness=2, lineType=cv2.LINE_AA)
        ring_glow2 = cv2.GaussianBlur(ring_layer, (0, 0), 4.0 + 2.0 * palette_open)

        frame_f = np.clip(
            frame_f + ring_glow2.astype(np.float32) * (0.45 + 0.35 * burst) + ring_layer.astype(np.float32) * 0.85,
            0, 255
        )

        video.write(frame_f.astype(np.uint8))

    video.release()

    # -------------------------
    # Mux audio into output MP4 (optional)
    # -------------------------

    if do_mux:
        ok = try_mux_audio_ffmpeg(silent_path, audio_file, out_file)
        if ok:
            print("DONE (muxed):", out_file)
            if not args.keep_silent:
                try:
                    os.remove(silent_path)
                except Exception:
                    pass
        else:
            print("DONE (silent video; audio mux failed or ffmpeg missing):", silent_path)
            print("If you want muxing, install ffmpeg and re-run, or run:")
            print(f"  ffmpeg -y -i \"{silent_path}\" -i \"{audio_file}\" -c:v copy -c:a aac -shortest \"{out_file}\"")
    else:
        print("DONE:", out_file)


if __name__ == "__main__":
    main()
