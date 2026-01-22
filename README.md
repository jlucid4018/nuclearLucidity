# Nuclear Lucidity

**Nuclear Lucidity** is a batch/offline, audio‑reactive video renderer that treats:

- **Audio = Weather** (fast, dominant, motion/energy/turbulence)
- **Text = A lens** (slow, diagnostic, *visibility only* — never the force acting on the simulation)

It outputs an **MP4** with a central **radiation trefoil** and an audio‑reactive oscillation ring.  
Optional text input changes how the background is *revealed* (detector gain / micro‑gradient emphasis / coherence), without changing the underlying audio‑driven field evolution.

This repo/script is generative art, not analytics software.

---

## What this script does

### Always (baseline behavior)

Given an audio file, the script:

1. Loads audio with **librosa**
2. Computes audio features (RMS, bass/mid/air energy bands, onset strength, spectrum)
3. Evolves a 2D background field (a “weather map”)
4. Color-maps the field into a stylized palette
5. Draws the central trefoil symbol and an oscillating **spectrum ring**
6. Writes an MP4 video (and by default **muxes audio** into the final MP4 using **ffmpeg**, if available)

### Optional (off by default)

- **Text lens** (`--text ...`)  
  Produces slow parameters that alter **visibility** of the background:
  micro-contrast, edge gain, contour lines, grain, and (optionally) a wider fluid palette.

- **WOW mode** (`--wow`)  
  Adds additive demoscene-style “reactor” layers around the symbol:
  per‑blade glow/motion, bass scalloped ring, air tick ring, and bloom/trail.

---

## Design constraints (non‑negotiable)

These are architectural guardrails the code is built around:

- **Audio drives time and motion.**
- **Text never changes audio features.**
- **Text never directly changes symbol identity** (the trefoil remains the trefoil).
- **Text does not create events** (no new triggers, no sync points).
- **Text is processed once** and becomes constant scalars/textures for the whole render.
- The system aims to be **deterministic**: text uses a *separate* seeded RNG so it does not consume the simulation RNG.

---

## Installation

### Python dependencies

```bash
pip install numpy opencv-python librosa
```

### Optional: ffmpeg (recommended)

The script will try to mux audio into the MP4 with `ffmpeg`.  
If `ffmpeg` is not on your `PATH`, the script will still render video, but may leave you with a `.silent.mp4` and print the mux command to run manually.

---

## Quick start

### 1) Baseline render (no text, no wow)

```bash
python render.py --audio music.wav --out output.mp4
```

### 2) Preview only (faster iteration)

```bash
python render.py --audio music.wav --out preview.mp4 --preview-seconds 15
```

### 3) Add text lens (file path)

```bash
python render.py --audio music.wav --out with_text.mp4 --text article.txt
```

### 4) Add text lens (URL)

Network fetch is **off by default**:

```bash
python render.py --audio music.wav --out with_text.mp4 --text "https://example.com/page" --allow-network
```

### 5) Turn on demoscene layers

```bash
python render.py --audio music.wav --out wow.mp4 --wow
```

Combine text + wow:

```bash
python render.py --audio music.wav --out wow_text.mp4 --text article.txt --wow --wow-strength 1.4 --wow-bloom-strength 1.1
```

---

## Command-line options

### Inputs / outputs

- `--audio PATH` (required)  
  Audio file path (anything librosa can load: WAV/MP3/FLAC/etc.)

- `--out PATH` (default: `output.mp4`)  
  Output MP4 path (final file, with audio if mux succeeds)

- `--width N` (default: `1280`)  
- `--height N` (default: `720`)

- `--duration SECONDS` or `--preview-seconds SECONDS`  
  Render only the first N seconds. (`--preview-seconds` is an alias.)

### Audio muxing

- `--no-mux`  
  Do not mux audio; output will be silent video.

- `--keep-silent`  
  When muxing succeeds, keep the intermediate `*.silent.mp4` instead of deleting it.

### Text lens controls

- `--text SOURCE`  
  Source can be:
  - a **file path**
  - a **URL** (only fetched when `--allow-network` is set)
  - raw text/HTML (treated as payload)

- `--allow-network`  
  Enables URL fetching.

- `--text-lens-strength 0..3` (default: `1.0`)  
  Overall strength of the visibility lens.  
  Set to `0` to effectively disable the lens even if text is provided.

- `--text-entropy-strength 0..1` (default: `0.35`)  
  How much cross-language / mixed-signal entropy contributes to detector sensitivity.

- `--text-debug`  
  Prints a detailed breakdown of the text metrics (bias counts + entropy components).  
  **No visual change** — diagnostics only.

### Palette

- `--palette auto|classic|fluid` (default: `auto`)
  - `classic`: baseline HSV look (stable, less hue range)
  - `fluid`: wider hue range with hue smoothing (“liquid” color field)
  - `auto`: `classic` when no text is active; `fluid` when text lens is active

### WOW mode

- `--wow`  
  Enables additive “reactor / demoscene” layers.

- `--wow-strength 0..3` (default: `1.0`)  
  Strength of wow layers (symbol extras + rings).

- `--wow-bloom-strength 0..3` (default: `1.0`)  
  Strength of the bloom/trail persistence layer.

---

## Text metrics v2

The current text pipeline is **heuristic** and **offline-safe** by design.  
It is not a classifier, not a language-ID system, and not “propaganda detection.”

It produces two core signals:

### 1) Posture bias: `bias ∈ [-1, +1]`

- `+1` → more **bureaucratic / hedging / reassurance / passive voice / minimizers**
- `-1` → more **forceful / assertive / commitment / alarm language**

Implementation (high-level):

- Tokenizes cleaned text into simple `[a-z]{3,}` tokens
- Counts:
  - hedges (“may”, “might”, “suggests”…)
  - force/commitment (“must”, “will”, “guarantee”…)
  - bureau/memo language (“framework”, “stakeholder”, “implementation”…)
  - reassurance boilerplate (“safe”, “strict standards”, “experts”…)
  - minimizers (“minor”, “limited”, “temporary”…)
  - vague quantifiers (“some”, “several”, “appropriate”…)
  - arousal/alarm words (“urgent”, “warning”, “danger”…)
  - passive voice patterns (regex heuristics)
  - a small set of multi-word boilerplate phrases
  - nominalizations (suffix heuristics: `-tion`, `-ment`, `-ization`, etc.)
- Combines these counts into a bounded scalar (scaled + clamped)

Why this matters:
- The lens uses the bias direction to decide whether to
  **increase detector sensitivity** (micro-gradients) or
  **increase coherence** (smoothing).

### 2) Mixed-signal entropy: `entropy ∈ [0, 1]`

This is an “entropy between languages/registers” proxy composed of:

1. **Script-mix entropy** (Latin/Cyrillic/Arabic/Han/…)
2. **Stopword language-mix entropy** (EN/ES/FR/DE/IT/PT/PL/NL)  
   Helps detect code-switching even *within* Latin script.
3. **UTF‑8 byte entropy**
4. **Boilerplate/repetition score** via **zlib compressibility**  
   More templated text compresses more easily.

These are combined into a single 0..1 “mixed-signal” score.

Why this matters:
- Higher entropy nudges the lens toward a stronger “instrument gain”
  (more microstructure revealed) — still clamped to avoid strobing.

---

## How the text lens affects visuals (without changing physics)

**Key point:** the background simulation state (`field`) is updated from audio only.

When the text lens is active, the script derives `field_vis` from `field`:

- Optionally blur for coherence (expressive/forceful posture → smoother readout)
- Multi-scale high-pass / band-pass emphasis (bureaucratic posture → reveal micro gradients)
- Contrast gain around mid-grey (instrument gain)
- Edge magnitude overlay + contour “seismograph” lines
- Static, text-seeded grain (deterministic, no per-frame randomness)

Then `field_vis` is color-mapped:
- `classic` palette: more stable, narrower hue range
- `fluid` palette: wider hue + circular hue smoothing + SV smoothing

---

## WOW mode: what it adds

When `--wow` is enabled, the script adds:

- A more expressive trefoil treatment:
  - per-blade motion + glow routed to bass/mid/air
  - containment ring + sweep highlight (“scanner”)
- **Bass scalloped ring** (dual-frequency lobes for interference complexity)
- **Air tick ring** (thin radial ticks with shimmer)
- **Bloom/trail buffer** (persistence that makes motion feel alive)

All wow layers are additive and clamped/smoothed to avoid runaway motion.

---

## Progress reporting

Renders can take a while. The script prints a single-line progress bar that updates ~4 times per second:

```
Rendering [##########--------------]  37.52%  (1234/3289)
```

No ETA (by design), just activity and frame count.

---

## Output & muxing behavior

By default, the script tries to produce a final MP4 with audio:

- Writes a silent intermediate: `your_out.mp4.silent.mp4`
- Runs `ffmpeg` to mux audio into `your_out.mp4`
- Deletes the silent intermediate unless `--keep-silent` is set

If muxing fails (no ffmpeg, or error), you’ll keep the silent file and see a printed ffmpeg command you can run manually.

---

## Practical tuning suggestions

If you want “more subconscious background differentiation” from text:

- Increase `--text-lens-strength` (try 1.4 → 2.2)
- Increase `--text-entropy-strength` slightly (try 0.35 → 0.55)
- Use `--palette fluid` (or leave `--palette auto` with text enabled)
- Use `--text-debug` to confirm you’re getting non-trivial bias/entropy signals

If you want “more alive” symbol motion:

- Enable `--wow`
- Increase `--wow-strength` (try 1.2 → 1.8)
- Increase `--wow-bloom-strength` modestly (try 1.0 → 1.4)

---

## Safety note (photosensitivity)

Even with smoothing/clamping, this is still a flashing-light visualizer.  
If you are sensitive to flashing imagery, keep `--wow` off and avoid extreme strength settings.

---

## File naming

The script’s internal title is “Nuclear Lucidity — render.py”.  
You can keep it as `render.py` for convenience:

```bash
mv nuclearLucidity_textmetrics_v2.py render.py
```

---

## License / usage

This README does not declare a license by itself. Use whatever license you intend for the project/repo.

