import os
import re
import sys
import glob
import json
import time
import asyncio
import random
import urllib.parse
import textwrap
import requests
import subprocess

from pathlib import Path

import soundfile as sf
import numpy as np


# ============================================================================
# 1. CLOUDINARY CONFIGURATION
# ============================================================================

raw_cloud_url = os.environ.get("CLOUDINARY_URL", "").strip()

if raw_cloud_url.startswith("CLOUDINARY_URL="):
    raw_cloud_url = raw_cloud_url.split("CLOUDINARY_URL=", 1)[1].strip()

raw_cloud_url = (
    raw_cloud_url.replace("<", "")
    .replace(">", "")
    .strip('"')
    .strip("'")
    .strip()
)

if raw_cloud_url:
    os.environ["CLOUDINARY_URL"] = raw_cloud_url

import cloudinary
import cloudinary.uploader

if raw_cloud_url.startswith("cloudinary://") and "@" in raw_cloud_url:
    try:
        creds_part, cloud_name = raw_cloud_url.replace(
            "cloudinary://", "", 1
        ).split("@", 1)
        api_key, api_secret = creds_part.split(":", 1)
        cloudinary.config(
            cloud_name=cloud_name.strip(),
            api_key=api_key.strip(),
            api_secret=api_secret.strip(),
            secure=True
        )
    except Exception as e:
        print(f"Cloudinary URL parse warning: {e}")


# ============================================================================
# 2. GOOGLE SHEETS / MAKE.COM PAYLOAD
# ============================================================================

raw_payload = os.environ.get("PAYLOAD_JSON", "{}")

try:
    payload = json.loads(raw_payload) if raw_payload else {}
except Exception:
    payload = {}

row_id = str(payload.get("row_id", "1")).strip()
title = str(payload.get("title", "Komorebi")).strip()
subtitle = str(payload.get("subtitle", "")).strip()  # Optional origin/language tag e.g. "Japanese"
niche = str(payload.get("niche", "forest")).lower().strip()

overlay_text = str(
    payload.get(
        "overlay_text",
        "Sunlight filtering softly through the leaves of trees.\n\nA reminder that even in dense shade, warmth still finds a way through."
    )
).strip()

search_keyword = str(
    payload.get(
        "search_keyword",
        "sunlight through forest leaves nature calm"
    )
).strip()

caption = str(
    payload.get(
        "caption",
        "Words the English language forgot to invent. #wordsoftheworld #poetry #relaxing #reels"
    )
).strip()

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
FREESOUND_API_KEY = os.environ.get("FREESOUND_API_KEY", "").strip()
MAKE_WEBHOOK_URL = os.environ.get("MAKE_WEBHOOK_URL", "").strip()
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "").strip()

# Upload priority: "auto" (Cloudinary -> GitHub Release -> Litterbox -> Catbox),
# "github" (GitHub Release first), or "cloudinary" (Cloudinary first)
UPLOAD_PROVIDER = os.environ.get("UPLOAD_PROVIDER", "auto").strip().lower()


# ============================================================================
# 3. ENVIRONMENT HELPERS
# ============================================================================

def _env_float(name, default):
    try:
        val = os.environ.get(name, "").strip()
        return float(val) if val != "" else default
    except Exception:
        return default


def _env_int(name, default):
    try:
        val = os.environ.get(name, "").strip()
        return int(val) if val != "" else default
    except Exception:
        return default


# ============================================================================
# 4. VOICE GENERATION SETTINGS (CHATTERBOX STANDARD)
# ============================================================================

VOICE_MODEL = os.environ.get("VOICE_MODEL", "standard").strip().lower()

VOICE_TEMPERATURE = _env_float("VOICE_TEMPERATURE", 0.72)
VOICE_EXAGGERATION = _env_float("VOICE_EXAGGERATION", 0.36)
VOICE_CFG_WEIGHT = _env_float("VOICE_CFG_WEIGHT", 0.45)

VOICE_CANDIDATES = max(1, _env_int("VOICE_CANDIDATES", 2))
VOICE_SEED = _env_int("VOICE_SEED", 1234)

# Strict voice matching: 0 = fail fast instead of switching to Edge-TTS
ALLOW_VOICE_FALLBACK = os.environ.get("ALLOW_VOICE_FALLBACK", "0").strip() == "1"
DEFAULT_VOICE_GENDER = str(payload.get("voice_preset", "male")).strip().lower()
VOICE_REPORT = os.environ.get("VOICE_REPORT", "1").strip() != "0"

# Speak the yellow title word first before reading the meaning (auto-skipped if body already starts with it)
SPEAK_TITLE_FIRST = os.environ.get("SPEAK_TITLE_FIRST", "1").strip() != "0"


# ============================================================================
# 5. VOICE REFERENCE SETTINGS
# ============================================================================

VOICE_REFERENCE_FILE = os.environ.get("VOICE_REFERENCE_FILE", "").strip()

REFERENCE_CANDIDATES = [
    "voice_ref - Copy (3).mp3",
    "voice_ref.mp3",
    "voice_ref.wav",
    "voice_ref_clean.wav",
    "voice_ref_clean.mp3",
    "voice_ref.m4a",
    "ref.wav",
    "ref.mp3",
    "audio/voice_ref - Copy (3).mp3",
    "audio/voice_ref.wav",
    "audio/voice_ref.mp3",
]


# ============================================================================
# 6. PACING, MASTERING & STUDIO TIMING
# ============================================================================

VOICE_SPEED = min(1.0, max(0.6, _env_float("VOICE_SPEED", 0.94)))
TITLE_PAUSE_SEC = _env_float("TITLE_PAUSE_SEC", 0.95)
STANZA_PAUSE_SEC = _env_float("STANZA_PAUSE_SEC", 1.05)
FINAL_STANZA_PAUSE_SEC = _env_float("FINAL_PAUSE_SEC", 1.45)

SPECTRAL_MATCH_STRENGTH = _env_float("SPECTRAL_MATCH_STRENGTH", 0.35)
SPECTRAL_MATCH_MAX_DB = 2.5
VOICE_ROOM = max(0.0, min(0.3, _env_float("VOICE_ROOM", 0.0)))

VO_START_DELAY = 0.30
EXTRA_TAIL_SECONDS = 2.8
AUDIO_FADE_DURATION = 1.50
VIDEO_FADE_DURATION = 0.35
ASMR_VOLUME = 0.05

# Words of the World visual styling
TITLE_COLOR = "#FFD166"       # Warm golden-yellow title
SUBTITLE_COLOR = "#E8D7A8"    # Soft muted gold for optional origin label
BODY_COLOR = "#F5F5F3"        # Classic off-white book ink


# ============================================================================
# 7. VISUAL FILTERING & ASMR QUERIES
# ============================================================================

BANNED_VISUAL_TAGS = {
    "animation", "animated", "cartoon", "anime",
    "3d", "cgi", "render", "illustration",
    "drawing", "sketch", "painting", "art",
    "abstract", "fractal", "vj", "neon",
    "cyberpunk", "sci-fi", "fantasy", "ai",
    "generated", "digital", "graphic",
    "motion graphics", "particles",
    "matrix", "tunnel", "kaleidoscope",
    "geometry", "game", "virtual"
}

ASMR_QUERY_MAP = {
    "rain": "gentle rain falling window ambient asmr",
    "ocean": "calm ocean waves beach water ambient",
    "water": "gentle stream river flowing water nature",
    "forest": "forest wind birds leaves nature ambient",
    "fire": "cozy fireplace crackling wood fire asmr",
    "night": "night crickets calm wind ambient",
    "snow": "soft winter wind snow ambient",
    "wind": "soft wind trees meadow calm ambient",
    "city": "distant soft rain street night ambient"
}

PARALINGUISTIC_TAG_RE = re.compile(
    r'\[(?:sigh|gasp|chuckle|laugh|cough|clear throat|groan|sniff|shush)\]',
    flags=re.IGNORECASE
)


# ============================================================================
# 8. WORDS OF THE WORLD — PHONETIC PRONUNCIATION MAP (TTS-ONLY)
# ============================================================================
# Applied ONLY to spoken text fed to Chatterbox Standard so foreign words
# sound natural and smooth, while real spelling & native script stay on screen.

PHONETIC_PRONUNCIATION_MAP = {
    # Japanese
    "komorebi": "ko-mo-reh-bee",
    "wabi-sabi": "wah-bee sah-bee",
    "wabi sabi": "wah-bee sah-bee",
    "ikigai": "ee-kee-guy",
    "kintsugi": "keen-tsoo-gee",
    "tsundoku": "tsoon-doh-koo",
    "yugen": "yoo-gen",
    "yūgen": "yoo-gen",
    "shinrin-yoku": "sheen-reen yoh-koo",
    "shinrin yoku": "sheen-reen yoh-koo",
    "mono no aware": "moh-noh noh ah-wah-reh",
    "natsukashii": "nah-tsoo-kah-shee",
    "koi no yokan": "koy noh yoh-kahn",
    "omoiyari": "oh-moy-yah-ree",
    "kuchisabishii": "koo-chee-sah-bee-shee",
    "boketto": "boh-ket-toh",
    "ukiyo": "oo-kee-yoh",
    "shoganai": "shoh-gah-nye",
    "shōganai": "shoh-gah-nye",
    "yutori": "yoo-toh-ree",
    "kaizen": "kye-zen",
    "ganbaru": "gahn-bah-roo",
    "majime": "mah-jee-meh",
    "kogarashi": "koh-gah-rah-shee",
    "hanafubuki": "hah-nah-foo-boo-kee",
    "satori": "sah-toh-ree",
    "senobi": "seh-noh-bee",
    # German
    "fernweh": "fairn-vay",
    "waldeinsamkeit": "vahld-ine-zahm-kite",
    "sehnsucht": "zayn-zookht",
    "weltschmerz": "velt-shmairts",
    "schadenfreude": "shah-den-froy-duh",
    "geborgenheit": "geh-bor-gen-hite",
    "gemütlichkeit": "geh-moot-likh-kite",
    "gemutlichkeit": "geh-moot-likh-kite",
    "vorfreude": "for-froy-duh",
    "feierabend": "fye-er-ah-bend",
    "kummerspeck": "koo-mer-shpek",
    "torschlusspanik": "tor-shloos-pah-nik",
    "luftschloss": "looft-shloss",
    "kopfkino": "kopf-kee-noh",
    "lebensmüde": "lay-benz-moo-duh",
    "heimweh": "hime-vay",
    "frühjahrsmüdigkeit": "froo-yahrs-moo-dik-kite",
    "schnapsidee": "shnahps-ee-day",
    # Portuguese & Spanish
    "saudade": "sow-dah-jee",
    "cafuné": "kah-foo-neh",
    "cafune": "kah-foo-neh",
    "desenrascanço": "deh-zen-rahs-kahn-soh",
    "sobremesa": "soh-breh-meh-sah",
    "duende": "dwen-deh",
    "querencia": "keh-ren-see-ah",
    "madrugada": "mah-droo-gah-dah",
    "estrenar": "ehs-treh-nar",
    "desvelado": "dehs-veh-lah-doh",
    "apapachar": "ah-pah-pah-char",
    "enamoramiento": "eh-nah-moh-rah-myen-toh",
    # French
    "dépaysement": "deh-pay-eez-mahn",
    "depaysement": "deh-pay-eez-mahn",
    "flâneur": "flah-nur",
    "flaneur": "flah-nur",
    "retrouvailles": "reh-troo-vye",
    "l'appel du vide": "lah-pel doo veed",
    "l'esprit de l'escalier": "less-pree duh less-kah-lyay",
    "jolie-laide": "zhoh-lee led",
    "sillage": "see-yahzh",
    "frisson": "free-sohn",
    "insouciance": "an-soo-syahns",
    "rêverie": "reh-vuh-ree",
    # Nordic & Dutch
    "hygge": "hoo-gah",
    "lagom": "lah-gom",
    "fika": "fee-kah",
    "mys": "mees",
    "koselig": "koo-shuh-lee",
    "utepils": "oo-teh-pils",
    "forelsket": "for-el-sket",
    "sisu": "see-soo",
    "kalsarikännit": "kahl-sah-ree-kan-nit",
    "gezelligheid": "heh-zel-ikh-hite",
    "uitwaaien": "out-vye-en",
    "niksen": "nik-sen",
    "gökotta": "yuh-kot-tah",
    "mångata": "mohn-gah-tah",
    "mangata": "mohn-gah-tah",
    # Greek & Italian
    "meraki": "meh-rah-kee",
    "filotimo": "fee-loh-tee-moh",
    "philotimo": "fee-loh-tee-moh",
    "kefi": "keh-fee",
    "eudaimonia": "yoo-dye-moh-nee-ah",
    "ataraxia": "ah-tah-rak-see-ah",
    "sprezzatura": "spret-sah-too-rah",
    "dolce far niente": "dohl-cheh far nyen-teh",
    "passeggiata": "pah-seh-jah-tah",
    "culaccino": "koo-lah-chee-noh",
    "chiaroscuro": "kee-ah-roh-skoo-roh",
    "abbiocco": "ah-byoh-koh",
    "commuovere": "kom-mwoh-veh-reh",
    # Sanskrit, Hindi, Urdu & Bengali
    "dharma": "dhar-mah",
    "karuna": "kah-roo-nah",
    "ananda": "ah-nahn-dah",
    "moksha": "mohk-shah",
    "shanti": "shahn-tee",
    "prana": "prah-nah",
    "ahimsa": "ah-heem-sah",
    "mudita": "moo-dee-tah",
    "upekkha": "oo-pek-khah",
    "viraha": "vee-rah-hah",
    "jugaad": "joo-gahd",
    "goya": "goh-yah",
    "fanaa": "fah-nah",
    "sukoon": "soo-koon",
    "ishq": "eeshk",
    "abhiman": "oh-bhee-mahn",
    "obhiman": "oh-bhee-mahn",
    "adda": "ahd-dah",
    "bhalobasha": "bhah-loh-bah-shah",
    # Arabic, Korean, Slavic, Celtic & Others
    "ya'aburnee": "yah-ah-boor-nee",
    "yaaburnee": "yah-ah-boor-nee",
    "tarab": "tah-rahb",
    "samar": "sah-mar",
    "qalb": "kahlb",
    "nunchi": "noon-chee",
    "inyeon": "een-yun",
    "jeong": "jung",
    "toska": "tohs-kah",
    "razbliuto": "rahz-blyoo-toh",
    "pochemuchka": "poh-cheh-mooch-kah",
    "hiraeth": "hee-ryeth",
    "cwtch": "kutch",
    "ubuntu": "oo-boon-too",
    "kilig": "kee-leeg",
    "gigil": "gee-geel",
    "sonder": "sohn-der",
    "petrichor": "peh-trih-kor",
    "vellichor": "veh-lih-kor",
    "mamihlapinatapai": "mah-mee-hlah-pee-nah-tah-pye",
    "tingo": "teen-goh",
}

_PHONETIC_KEYS = sorted(PHONETIC_PRONUNCIATION_MAP.keys(), key=len, reverse=True)
_PHONETIC_RE = re.compile(
    r'(?<!\w)(' + '|'.join(re.escape(k) for k in _PHONETIC_KEYS) + r')(?!\w)',
    flags=re.IGNORECASE
)


def apply_phonetic_map(text):
    """
    Replaces known foreign words with natural phonetic spellings ONLY for TTS audio,
    and strips non-Latin script parentheticals like '(木漏れ日)' or '(सुकून)' so
    the English Chatterbox model speaks cleanly while the real script stays on screen.
    """
    spoken = re.sub(r'\s*[\(\[（][^A-Za-z0-9\s\-\'.,!?]*[\)\]）]', '', text)
    spoken = re.sub(r'[\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]+', '', spoken)
    spoken = _PHONETIC_RE.sub(lambda m: PHONETIC_PRONUNCIATION_MAP[m.group(0).lower()], spoken)
    spoken = re.sub(r'\s{2,}', ' ', spoken).strip()
    return spoken


# ============================================================================
# 9. FONT DOWNLOAD & MULTILINGUAL FONT SELECTION
# ============================================================================

def ensure_assets():
    """Downloads Classic Poetic Serif fonts for video text."""
    font_path = "PoetrySerif.ttf"
    if not os.path.exists(font_path) or os.path.getsize(font_path) < 40_000:
        font_urls = [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Regular.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/lora/Lora%5Bwght%5D.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf"
        ]
        for f_url in font_urls:
            try:
                r = requests.get(f_url, timeout=25)
                if r.status_code == 200 and len(r.content) > 40_000:
                    with open(font_path, "wb") as f:
                        f.write(r.content)
                    print(f"Downloaded poetic serif font from {f_url}")
                    break
            except Exception as e:
                print(f"Font download skipped: {e}")


def _find_first_font(exact_paths, glob_patterns=()):
    for p in exact_paths:
        if os.path.exists(p) and os.path.getsize(p) > 20_000:
            return p
    for pat in glob_patterns:
        matches = sorted(glob.glob(pat, recursive=True))
        for m in matches:
            if os.path.isfile(m) and os.path.getsize(m) > 20_000:
                return m
    return None


def get_font_for_text(line_text, prefer_title=False):
    """Selects native fonts per script: CJK, Devanagari, Bengali, Arabic, or Poetic Latin Serif."""
    if re.search(r'[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]', line_text):
        f = _find_first_font(
            [
                "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
            ],
            ["/usr/share/fonts/**/*NotoSerifCJK*", "/usr/share/fonts/**/*NotoSansCJK*"]
        )
        if f:
            return f

    if re.search(r'[\u0900-\u097f]', line_text):
        f = _find_first_font(
            [
                "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Regular.ttf",
                "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
            ],
            ["/usr/share/fonts/**/*Devanagari*.ttf"]
        )
        if f:
            return f

    if re.search(r'[\u0980-\u09ff]', line_text):
        f = _find_first_font(
            [
                "/usr/share/fonts/truetype/noto/NotoSerifBengali-Regular.ttf",
                "/usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf",
            ],
            ["/usr/share/fonts/**/*Bengali*.ttf"]
        )
        if f:
            return f

    if re.search(r'[\u0600-\u06ff]', line_text):
        f = _find_first_font(
            [
                "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
                "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
            ],
            ["/usr/share/fonts/**/*Arabic*.ttf"]
        )
        if f:
            return f

    if prefer_title:
        latin_candidates = [
            "CormorantGaramond.ttf",
            "PoetrySerif.ttf",
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Regular.ttf",
            "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
            "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        ]
    else:
        latin_candidates = [
            "PoetrySerif.ttf",
            "CormorantGaramond.ttf",
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Regular.ttf",
            "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
            "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        ]

    return _find_first_font(latin_candidates) or "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"


# ============================================================================
# 10. TEXT FORMATTING (YELLOW TITLE + MULTILINGUAL POETIC BODY)
# ============================================================================

NON_LATIN_SEGMENT_RE = re.compile(
    r'([\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]+'
    r'(?:[\s\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]*'
    r'[\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af])?[.,!?()（）]*)'
)


def wrap_stanza_lines(raw_line, width=28):
    """
    Wraps lines cleanly and isolates non-Latin script runs (Devanagari, Bengali, CJK, Arabic)
    onto their own line when mixed with Latin text so each line uses its exact native serif font.
    """
    has_non_lat = bool(re.search(r'[\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]', raw_line))
    has_lat = bool(re.search(r'[A-Za-z]', raw_line))
    if has_non_lat and has_lat:
        parts = NON_LATIN_SEGMENT_RE.split(raw_line)
        out_lines = []
        for p in parts:
            p = p.strip().strip("()（）").strip()
            if not p:
                continue
            if re.search(r'[\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]', p):
                out_lines.append(p)
            else:
                out_lines.extend(textwrap.wrap(p, width=width))
        return out_lines
    return textwrap.wrap(raw_line, width=width)


def strip_audio_tags(text):
    cleaned = PARALINGUISTIC_TAG_RE.sub("", text)
    return re.sub(r'[ \t]{2,}', ' ', cleaned).strip()


def split_stanzas(body_text):
    cleaned = (
        (body_text or "")
        .replace("\r\n", "\n")
        .replace("\u2028", "\n")
        .replace("\u2029", "\n")
        .strip()
    )
    if not cleaned:
        return [
            "Sunlight filtering softly through the leaves of trees.",
            "A reminder that even in dense shade, warmth still finds a way through."
        ]

    raw_lines = [line.strip() for line in cleaned.split("\n") if line.strip()]
    if len(raw_lines) == 1 and ". " in cleaned:
        return [s.strip() for s in re.split(r'(?<=[.!?])\s+', cleaned) if s.strip()]

    return [s.strip() for s in re.split(r'\n\s*\n', cleaned) if s.strip()]


def prepare_words_of_world_layout(title_text, body_text, sentence_start_times=None, subtitle_text=""):
    """
    Builds the Words of the World vertical typography layout:
      - Large golden-yellow title locked on at Frame 0 (t=0.00s) for an instant scroll-stopping cover
      - Optional muted-gold subtitle/origin line right beneath the title
      - Opening body stanza locked at Frame 0 (t=0.00s) alongside the title
      - Subsequent body stanzas fade in smoothly, 1-to-1 synced with Chatterbox narration
    """
    clean_title = strip_audio_tags(title_text or "").strip()
    clean_sub = strip_audio_tags(subtitle_text or "").strip()
    stanzas = [strip_audio_tags(s) for s in split_stanzas(body_text)]

    body_fontsize = 44
    body_line_height = 58
    stanza_gap = 38

    title_len = len(clean_title)
    if title_len <= 14:
        title_fontsize = 74
        title_wrap_w = 16
        title_line_height = 84
    elif title_len <= 22:
        title_fontsize = 64
        title_wrap_w = 20
        title_line_height = 74
    else:
        title_fontsize = 56
        title_wrap_w = 24
        title_line_height = 66

    current_y = 0
    line_items = []
    file_idx = 0

    # 1. Yellow Title Block (always locked at t=0.00s)
    if clean_title:
        title_lines = wrap_stanza_lines(clean_title, width=title_wrap_w)
        for t_line in title_lines:
            fname = f"quote_line_{file_idx}.txt"
            with open(fname, "w", encoding="utf-8", newline="\n") as f:
                f.write(t_line.strip())
            is_non_lat = bool(re.search(r'[\u0600-\u06ff\u0900-\u09ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]', t_line))
            line_items.append({
                "fname": fname,
                "rel_y": current_y,
                "fontfile": get_font_for_text(t_line, prefer_title=True),
                "fontsize": max(52, title_fontsize - 8) if is_non_lat else title_fontsize,
                "fontcolor": TITLE_COLOR,
                "start_t": 0.00,
                "instant_hook": True,
            })
            current_y += title_line_height
            file_idx += 1

        if clean_sub:
            sub_lines = wrap_stanza_lines(clean_sub, width=32)
            for s_line in sub_lines:
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="\n") as f:
                    f.write(s_line.strip())
                line_items.append({
                    "fname": fname,
                    "rel_y": current_y,
                    "fontfile": get_font_for_text(s_line, prefer_title=False),
                    "fontsize": 34,
                    "fontcolor": SUBTITLE_COLOR,
                    "start_t": 0.00,
                    "instant_hook": True,
                })
                current_y += 46
                file_idx += 1

        current_y += 38

    # 2. Body Stanzas (Stanza 0 visible from t=0.00s; Stanzas 1..N fade in synced to voice)
    for s_idx, stanza in enumerate(stanzas):
        if sentence_start_times and s_idx < len(sentence_start_times):
            stanza_base_t = sentence_start_times[s_idx]
        elif sentence_start_times:
            stanza_base_t = sentence_start_times[-1] + ((s_idx - len(sentence_start_times) + 1) * 3.0)
        else:
            stanza_base_t = VO_START_DELAY + (s_idx * 3.0)

        line_in_stanza = 0
        for subline in stanza.split("\n"):
            subline = subline.strip()
            if not subline:
                continue
            wrapped = wrap_stanza_lines(subline, width=28)
            for w_line in wrapped:
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="\n") as f:
                    f.write(w_line.strip())
                is_opening_hook = (s_idx == 0)
                line_items.append({
                    "fname": fname,
                    "rel_y": current_y,
                    "fontfile": get_font_for_text(w_line, prefer_title=False),
                    "fontsize": body_fontsize,
                    "fontcolor": BODY_COLOR,
                    "start_t": 0.00 if is_opening_hook else round(stanza_base_t + (line_in_stanza * 0.28), 2),
                    "instant_hook": is_opening_hook,
                })
                current_y += body_line_height
                file_idx += 1
                line_in_stanza += 1

        if s_idx < len(stanzas) - 1:
            current_y += stanza_gap

    total_height = max(body_line_height, current_y - body_line_height)
    return line_items, total_height


# ============================================================================
# 11. AUDIO UTILITIES
# ============================================================================

def get_duration(filename):
    try:
        cmd = [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", filename
        ]
        return float(subprocess.check_output(cmd).decode().strip())
    except Exception:
        return 10.0


def apply_edge_fade(samples, sr=24000, fade_ms=25):
    audio = np.asarray(samples, dtype=np.float32).copy()
    n = min(int(sr * fade_ms / 1000.0), len(audio) // 4)
    if n > 1:
        audio[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return audio


# ============================================================================
# 12. VOICE REFERENCE DETECTION & PREPARATION (UNPROCESSED)
# ============================================================================

def find_reference_file():
    candidates = []
    if VOICE_REFERENCE_FILE:
        candidates.append(VOICE_REFERENCE_FILE)
    candidates.extend(REFERENCE_CANDIDATES)
    for candidate in candidates:
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 5000:
            return candidate
    return None


def prepare_reference_voice_clip():
    """
    Preserves the uploaded reference completely unprocessed (no silence removal,
    no EQ, no de-essing) and converts cleanly to 24 kHz mono PCM WAV for Chatterbox.
    """
    found = find_reference_file()
    out = "voice_ref_24k.wav"

    if found:
        print(f"Using voice reference: {found}")
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", found,
                    "-vn", "-t", "20", "-af", "anull",
                    "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
                    out
                ],
                check=True, capture_output=True
            )
            dur = get_duration(out)
            if os.path.exists(out) and os.path.getsize(out) > 5000 and dur > 5.5:
                print(f"Reference ready: {out} ({dur:.2f}s)")
                return out
        except Exception as e:
            print(f"Reference preparation failed: {e}")

        raise RuntimeError(
            "Voice reference could not be prepared or is too short (<5.5s). "
            "Please check the uploaded reference audio file."
        )

    if not ALLOW_VOICE_FALLBACK:
        raise FileNotFoundError(
            "No voice reference found. Upload 'voice_ref - Copy (3).mp3' or 'voice_ref.mp3' "
            "to the repository root, or set ALLOW_VOICE_FALLBACK=1."
        )

    try:
        import edge_tts
        is_female = ("female" in DEFAULT_VOICE_GENDER)
        seed_voice = "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"
        seed_text = (
            "Sometimes the quietest moments in life carry the deepest meaning. "
            "Take a slow breath, let the noise fade away, and listen closely to what your heart has been trying to tell you."
        )
        print(f"Creating temporary reference using {seed_voice}")
        communicate = edge_tts.Communicate(seed_text, voice=seed_voice, rate="-8%", pitch="-2Hz")
        asyncio.run(communicate.save("seed_ref.mp3"))
        subprocess.run(
            ["ffmpeg", "-y", "-i", "seed_ref.mp3", "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", out],
            check=True
        )
        if os.path.exists(out) and os.path.getsize(out) > 5000:
            return out
    except Exception as e:
        print(f"Automatic reference creation failed: {e}")

    return None


# ============================================================================
# 13. SPEAKER EMBEDDING, 1-OCTAVE SPECTRAL MATCHING, PITCH & CRISP SPEED
# ============================================================================

def _unit(v):
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def load_reference_embedding(tts_model, ref_clip):
    try:
        import librosa
        ref16, _ = librosa.load(ref_clip, sr=16000)
        emb = tts_model.ve.embeds_from_wavs([ref16], sample_rate=16000, as_spk=True)
        return _unit(emb)
    except Exception as e:
        print(f"Reference embedding skipped: {e}")
        return None


def voice_similarity(tts_model, ref_emb, wav_np, sr):
    if ref_emb is None:
        return None
    try:
        import librosa
        w16 = (
            librosa.resample(wav_np.astype(np.float32), orig_sr=sr, target_sr=16000)
            if sr != 16000 else wav_np.astype(np.float32)
        )
        emb = tts_model.ve.embeds_from_wavs([w16], sample_rate=16000, as_spk=True)
        return float(np.dot(ref_emb, _unit(emb)))
    except Exception as e:
        print(f"Similarity calculation skipped: {e}")
        return None


# Non-overlapping 1-octave bands prevent bell-filter stacking in the 6-7 kHz sibilance zone
MATCH_BAND_CENTERS = [125, 250, 500, 1000, 2000, 4000, 8000]


def _speech_band_levels(path):
    y, sr = sf.read(path, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    n_fft, hop = 2048, 512
    if len(y) < n_fft * 4:
        return None
    win = np.hanning(n_fft).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop] * win
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    frame_energy = power.sum(axis=1)
    peak = float(frame_energy.max())
    if peak <= 0:
        return None
    keep = frame_energy > peak * 10 ** (-3.5)
    if int(keep.sum()) < 10:
        return None
    ltas = power[keep].mean(axis=0)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    levels = {}
    for fc in MATCH_BAND_CENTERS:
        lo, hi = fc / (2 ** 0.5), fc * (2 ** 0.5)
        if hi > (sr / 2) * 0.95:
            continue
        sel = (freqs >= lo) & (freqs < hi)
        if sel.any():
            levels[fc] = 10.0 * np.log10(float(ltas[sel].mean()) + 1e-12)
    return levels


def build_spectral_match_filter(ref_path, gen_path):
    if SPECTRAL_MATCH_STRENGTH <= 0:
        return ""
    try:
        ref = _speech_band_levels(ref_path)
        gen = _speech_band_levels(gen_path)
        if not ref or not gen:
            return ""
        common = [f for f in MATCH_BAND_CENTERS if f in ref and f in gen]
        if len(common) < 4:
            return ""
        raw_diffs = {f: ref[f] - gen[f] for f in common}
        offset = float(np.median(list(raw_diffs.values())))
        filters = []
        for f in common:
            diff = raw_diffs[f] - offset
            gain = float(np.clip(diff * SPECTRAL_MATCH_STRENGTH, -SPECTRAL_MATCH_MAX_DB, SPECTRAL_MATCH_MAX_DB))
            print(f"Tone match {f} Hz: {gain:+.2f} dB")
            if abs(gain) >= 0.4:
                filters.append(f"equalizer=f={f}:width_type=o:w=0.7:g={gain:.2f}")
        return ",".join(filters)
    except Exception as e:
        print(f"Spectral matching skipped: {e}")
        return ""


def median_pitch_hz(path):
    try:
        import librosa
        y, sr = librosa.load(path, sr=16000)
        f0, _, _ = librosa.pyin(y, fmin=50, fmax=350, sr=sr)
        f0 = f0[~np.isnan(f0)]
        return float(np.median(f0)) if len(f0) else None
    except Exception:
        return None


def pitch_variation(wav, sr):
    try:
        import librosa
        w = (
            librosa.resample(wav.astype(np.float32), orig_sr=sr, target_sr=16000)
            if sr != 16000 else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=60, fmax=300, sr=16000, frame_length=1024)
        rms = librosa.feature.rms(y=w, frame_length=1024, hop_length=256)[0]
        n = min(len(f0), len(rms))
        f0, rms = f0[:n], rms[:n]
        if not n:
            return 0.0
        ok = (rms > 0.1 * rms.max()) & (f0 > 62) & (f0 < 295)
        if int(ok.sum()) < 20:
            return 0.0
        lf = np.log(f0[ok])
        return float(np.percentile(lf, 95) - np.percentile(lf, 5))
    except Exception:
        return 0.0


def slow_down(samples, sr, speed):
    """
    Slows down audio without changing pitch.
    Uses rubberband with crisp transients to keep consonant attacks sharp,
    falling back to FFmpeg atempo if rubberband is unavailable.
    """
    if speed >= 0.995:
        return samples
    try:
        sf.write("_slow_in.wav", samples.astype(np.float32), sr)
        filters = [
            f"rubberband=tempo={speed:.3f}:formant=preserved:transients=crisp",
            f"atempo={speed:.3f}"
        ]
        for af in filters:
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-i", "_slow_in.wav", "-af", af, "_slow_out.wav"],
                    check=True, capture_output=True
                )
                out, _ = sf.read("_slow_out.wav", dtype="float32")
                if out.ndim > 1:
                    out = out.mean(axis=1)
                return out
            except Exception as e:
                print(f"Speed filter skipped: {e}")
    except Exception as e:
        print(f"Speed adjustment skipped: {e}")
    return samples


def prepare_tts_text(text):
    """Strips tags, normalizes punctuation, and applies phonetic pronunciation mapping for TTS only."""
    text = strip_audio_tags(text)
    text = text.replace("…", "...").replace("\u2014", ", ").replace("\u2013", ", ")
    text = apply_phonetic_map(text)
    return re.sub(r"\s+", " ", text).strip()


# ============================================================================
# 14. MAIN CHATTERBOX STANDARD VOICE GENERATOR (WORDS OF THE WORLD)
# ============================================================================

def generate_chatterbox_voiceover(title_text, body_text):
    """
    Generates Words of the World narration using Chatterbox Standard:
      - Speaks the title word first (phonetically pronounced) if SPEAK_TITLE_FIRST=1
        and the first body stanza does not already start with the title word
      - Synthesizes each body stanza in one continuous pass with best-of-N speaker similarity
      - Preserves exact timestamps for every body stanza so visual reveals stay 1-to-1 synced
      - Clarity EQ mastering (75Hz HPF, -1.8dB @ 280Hz, +1.8dB @ 3kHz, +1.2dB @ 10kHz,
        1-octave spectral match, gentle compressor, deesser=i=0.22, -14 LUFS)
    """
    ensure_assets()

    raw_stanzas = split_stanzas(body_text)
    body_phrases = [prepare_tts_text(s.replace("\n", " ")) for s in raw_stanzas]
    body_phrases = [p for p in body_phrases if p]
    if not body_phrases:
        body_phrases = ["Sunlight filtering softly through the leaves of trees."]

    clean_title_for_check = re.sub(r'[^a-zA-Z0-9]+', '', apply_phonetic_map(title_text or "")).lower()
    first_body_alpha = re.sub(r'[^a-zA-Z0-9]+', '', body_phrases[0]).lower()
    spoken_title = prepare_tts_text(title_text or "")
    if spoken_title and spoken_title[-1] not in ".!?":
        spoken_title = f"{spoken_title}."

    include_spoken_title = (
        SPEAK_TITLE_FIRST
        and bool(spoken_title)
        and bool(clean_title_for_check)
        and not first_body_alpha.startswith(clean_title_for_check)
    )

    tts_units = []
    if include_spoken_title:
        tts_units.append(("title", spoken_title))
    for p in body_phrases:
        tts_units.append(("body", p))

    ref_clip = prepare_reference_voice_clip()
    sentence_start_times = []
    raw_generated = False
    similarities = []

    try:
        if VOICE_MODEL not in ("standard", "turbo"):
            raise ValueError("VOICE_MODEL must be standard or turbo.")

        use_standard = (VOICE_MODEL == "standard")
        if use_standard:
            from chatterbox.tts import ChatterboxTTS
            print("Loading Chatterbox Standard on CPU...")
            tts_model = ChatterboxTTS.from_pretrained(device="cpu")
        else:
            from chatterbox.tts_turbo import ChatterboxTurboTTS
            print("Loading Chatterbox Turbo on CPU...")
            tts_model = ChatterboxTurboTTS.from_pretrained(device="cpu")

        sr = int(getattr(tts_model, "sr", 24000))
        ref_emb = None

        if ref_clip and os.path.exists(ref_clip):
            print("Preparing reference speaker conditionals...")
            if use_standard:
                tts_model.prepare_conditionals(ref_clip, exaggeration=VOICE_EXAGGERATION)
            else:
                tts_model.prepare_conditionals(ref_clip, norm_loudness=True)
            ref_emb = load_reference_embedding(tts_model, ref_clip)
        else:
            print("WARNING: Chatterbox will use its default voice.")

        if use_standard:
            gen_kwargs = dict(
                temperature=VOICE_TEMPERATURE,
                repetition_penalty=1.20,
                min_p=0.05,
                top_p=1.0,
                exaggeration=VOICE_EXAGGERATION,
                cfg_weight=VOICE_CFG_WEIGHT
            )
        else:
            gen_kwargs = dict(
                temperature=VOICE_TEMPERATURE,
                repetition_penalty=1.18,
                top_p=0.95
            )

        try:
            import torch
        except Exception:
            torch = None

        segments = []
        cumulative_samples = 0
        total_units = len(tts_units)
        pause_rng = random.Random(VOICE_SEED)

        for idx, (kind, phrase) in enumerate(tts_units):
            unit_start_sec = round(VO_START_DELAY + (cumulative_samples / float(sr)), 2)
            if kind == "body":
                sentence_start_times.append(unit_start_sec)

            print(f"\nGenerating {kind} {idx + 1}/{total_units}")
            print(f"Start: {unit_start_sec:.2f}s")
            print(f"Spoken text: {phrase}")

            n_takes = VOICE_CANDIDATES if ref_emb is not None else 1
            takes = []

            for c in range(n_takes):
                if torch is not None:
                    torch.manual_seed(VOICE_SEED + idx * 101 + c * 13)

                wav_tensor = tts_model.generate(phrase, **gen_kwargs)
                wav_np = wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)
                if wav_np.ndim > 1:
                    wav_np = wav_np.mean(axis=0)

                if len(wav_np) < int(sr * 0.20):
                    raise RuntimeError("Generated speech segment is unexpectedly short.")

                score = voice_similarity(tts_model, ref_emb, wav_np, sr)
                var = pitch_variation(wav_np, sr) if n_takes > 1 else 0.0
                print(
                    f"Take {c + 1}/{n_takes}: "
                    f"similarity={score if score is None else round(score, 4)}, "
                    f"pitch variation={var:.3f}"
                )
                takes.append((wav_np, score, var))

            scored = [t for t in takes if t[1] is not None]
            if scored:
                top = max(t[1] for t in scored)
                close = [t for t in scored if t[1] >= top - 0.01]
                best_wav, best_score, best_var = max(close, key=lambda t: t[2])
                similarities.append(best_score)
                print(f"Selected take: similarity={best_score:.4f}, pitch variation={best_var:.3f}")
            else:
                best_wav = takes[0][0]

            best_wav = slow_down(best_wav, sr, VOICE_SPEED)
            best_wav = apply_edge_fade(best_wav, sr=sr, fade_ms=25)
            segments.append(best_wav)
            cumulative_samples += len(best_wav)

            if idx < total_units - 1:
                if kind == "title":
                    pause_sec = TITLE_PAUSE_SEC
                else:
                    next_is_final = (idx + 1 == total_units - 1)
                    pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
                pause_sec *= pause_rng.uniform(0.94, 1.06)
                pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
                segments.append(pause_samples)
                cumulative_samples += len(pause_samples)

        segments.append(np.zeros(int(sr * 0.50), dtype=np.float32))
        sf.write("voice_raw.wav", np.concatenate(segments), sr)

        if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
            print("\nChatterbox voice generation completed.")
            raw_generated = True
            if VOICE_REPORT and similarities:
                print(
                    "VOICE MATCH REPORT: "
                    f"mean similarity={np.mean(similarities):.4f}; "
                    f"minimum similarity={np.min(similarities):.4f}; "
                    f"total takes selected={len(similarities)}"
                )

    except Exception as e:
        if not ALLOW_VOICE_FALLBACK:
            raise RuntimeError(
                f"Chatterbox voice cloning failed: {e}. Strict voice matching is enabled. "
                "Set ALLOW_VOICE_FALLBACK=1 to permit Edge-TTS fallback."
            ) from e
        print(f"Chatterbox error: {e}\nAttempting Edge-TTS fallback...")

    if not raw_generated and ALLOW_VOICE_FALLBACK:
        sentence_start_times = []
        try:
            import edge_tts
            is_female = ("female" in DEFAULT_VOICE_GENDER)
            fb_voice = "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"
            clean_fb = " ... ".join(p for _, p in tts_units)
            print(f"Using Edge-TTS fallback: {fb_voice}")
            communicate = edge_tts.Communicate(clean_fb, voice=fb_voice, rate="-8%", pitch="-2Hz")
            asyncio.run(communicate.save("voice_edge.mp3"))
            subprocess.run(
                ["ffmpeg", "-y", "-i", "voice_edge.mp3", "-ar", "24000", "-ac", "1", "voice_raw.wav"],
                check=True
            )
            if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
                raw_generated = True
        except Exception as e:
            print(f"Edge-TTS fallback failed: {e}")

    # Clarity EQ + Leveling + Gentle De-Esser Mastering
    if raw_generated:
        match_eq = ""
        if ref_clip and os.path.exists(ref_clip):
            print("\nComparing reference and generated voice tone...")
            match_eq = build_spectral_match_filter(ref_clip, "voice_raw.wav")
            if VOICE_REPORT:
                f_ref = median_pitch_hz(ref_clip)
                f_gen = median_pitch_hz("voice_raw.wav")
                if f_ref and f_gen:
                    print(f"PITCH REPORT: reference={f_ref:.1f} Hz, generated={f_gen:.1f} Hz")

        chain = [
            "aformat=sample_rates=44100:channel_layouts=mono",
            "highpass=f=75",
            "equalizer=f=280:width_type=o:w=1.1:g=-1.8",
            "equalizer=f=3000:width_type=o:w=1.2:g=1.8",
            "treble=g=1.2:f=10000",
        ]
        if match_eq:
            chain.append(match_eq)
        if VOICE_ROOM > 0:
            chain.append(f"aecho=0.9:0.9:40|85:{VOICE_ROOM:.3f}|{VOICE_ROOM / 2:.3f}")
        chain += [
            "acompressor=threshold=0.14:ratio=1.8:attack=18:release=200:makeup=1.1",
            "deesser=i=0.22:m=0.35:f=0.50:s=o",
            "loudnorm=I=-14:TP=-1.5:LRA=8",
            "pan=stereo|c0=c0|c1=c0",
        ]

        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", "voice_raw.wav", "-af", ",".join(chain), "-ar", "44100", "-ac", "2", "voice.mp3"],
                check=True
            )
        except Exception as e:
            print(f"Mastering fallback: {e}")
            subprocess.run(
                ["ffmpeg", "-y", "-i", "voice_raw.wav", "-af", "loudnorm=I=-14", "-ar", "44100", "-ac", "2", "voice.mp3"],
                check=True
            )
    else:
        raise RuntimeError("No usable voiceover was generated.")

    if len(sentence_start_times) != len(body_phrases):
        vo_dur = get_duration("voice.mp3")
        title_est = 2.0 if include_spoken_title else 0.0
        body_dur = max(vo_dur - title_est, 1.0)
        total_chars = max(sum(len(p) for p in body_phrases), 1)
        elapsed = title_est
        sentence_start_times = []
        for p in body_phrases:
            sentence_start_times.append(round(VO_START_DELAY + elapsed, 2))
            elapsed += (len(p) / total_chars) * body_dur

    return sentence_start_times


# ============================================================================
# 15. PIXABAY REAL CAMERA FOOTAGE
# ============================================================================

def detect_niche_keyword():
    combined = f"{niche} {search_keyword}".lower()
    for key in ASMR_QUERY_MAP:
        if key in combined:
            return key
    return "rain"


def is_real_camera_footage(hit):
    hit_type = str(hit.get("type", "")).lower()
    if "animation" in hit_type or "illustration" in hit_type:
        return False
    tags_str = str(hit.get("tags", "")).lower()
    tag_tokens = {t.strip() for t in tags_str.split(",") if t.strip()}
    for banned in BANNED_VISUAL_TAGS:
        if banned in tag_tokens or re.search(rf'\b{re.escape(banned)}\b', tags_str):
            return False
    return True


def download_visual_background(target_duration):
    if PIXABAY_API_KEY:
        try:
            real_footage_queries = [
                urllib.parse.quote(search_keyword),
                urllib.parse.quote(niche),
                "calm+nature+forest+sunlight",
                "rain+drops+window",
                "ocean+waves+beach",
                "forest+trees+wind",
                "river+stream+water",
                "sunset+clouds+sky"
            ]
            for orientation_param in ["&orientation=vertical", ""]:
                for q in real_footage_queries:
                    if not q:
                        continue
                    url = (
                        f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}"
                        f"&q={q}&video_type=film{orientation_param}&per_page=25&safesearch=true"
                    )
                    r = requests.get(url, timeout=20)
                    raw_hits = r.json().get("hits", []) if r.status_code == 200 else []
                    real_hits = [h for h in raw_hits if is_real_camera_footage(h)]
                    if real_hits:
                        random.shuffle(real_hits)
                        for chosen in real_hits[:5]:
                            videos_dict = chosen.get("videos", {})
                            video_url = (
                                videos_dict.get("large", {}).get("url")
                                or videos_dict.get("medium", {}).get("url")
                                or videos_dict.get("small", {}).get("url")
                            )
                            if video_url:
                                vid_data = requests.get(video_url, timeout=60).content
                                if len(vid_data) > 50_000:
                                    with open("raw_video.mp4", "wb") as f:
                                        f.write(vid_data)
                                    print(f"Downloaded real Pixabay footage (query='{q}').")
                                    return
        except Exception as e:
            print(f"Pixabay search warning: {e}")

    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=#0d1b2a:s=1080x1920:r=30:d={target_duration:.2f}",
            "-vf", "noise=alls=8:allf=t+u",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "raw_video.mp4"
        ],
        check=True
    )


# ============================================================================
# 16. ASMR & PIANO AUDIO
# ============================================================================

def fetch_asmr_audio(matched_key, target_duration):
    if FREESOUND_API_KEY and ASMR_VOLUME > 0:
        try:
            query = urllib.parse.quote(ASMR_QUERY_MAP.get(matched_key, f"{search_keyword} ambient"))
            url = (
                f"https://freesound.org/apiv2/search/text/"
                f"?query={query}&filter=duration:[15 TO 180]&fields=id,name,previews"
                f"&page_size=8&token={FREESOUND_API_KEY}"
            )
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    chosen_sound = random.choice(results)
                    mp3_url = chosen_sound["previews"]["preview-hq-mp3"]
                    audio_bytes = requests.get(mp3_url, timeout=20).content
                    if len(audio_bytes) > 5000:
                        with open("asmr.mp3", "wb") as f:
                            f.write(audio_bytes)
                        print("Downloaded Freesound ASMR.")
                        return
        except Exception as e:
            print(f"Freesound ASMR warning: {e}")

    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"anoisesrc=d={target_duration:.2f}:c=pink:r=44100:a=0.10",
            "-af", "bandpass=f=900:width_type=h:w=700,tremolo=f=0.4:d=0.35,extrastereo=m=2.0",
            "asmr.mp3"
        ],
        check=True
    )


def fetch_relaxing_piano(target_duration):
    for filename in ["piano.mp3", "bgm.mp3", "audio/piano.mp3", "audio/default.mp3"]:
        if os.path.exists(filename) and os.path.getsize(filename) > 10_000:
            print(f"Using custom piano: {filename}")
            return filename

    excluded = {
        "asmr.mp3", "voice.mp3", "voice_raw.mp3", "voice_edge.mp3",
        "seed_ref.mp3", "cloud_piano.mp3", "synth_piano.mp3"
    } | {os.path.basename(c) for c in REFERENCE_CANDIDATES}

    custom_tracks = [
        f for f in (glob.glob("*.mp3") + glob.glob("music/*.mp3") + glob.glob("audio/*.mp3"))
        if os.path.basename(f) not in excluded and os.path.getsize(f) > 10_000
    ]
    if custom_tracks:
        chosen_custom = random.choice(custom_tracks)
        print(f"Using uploaded music: {chosen_custom}")
        return chosen_custom

    if FREESOUND_API_KEY:
        try:
            query = urllib.parse.quote("soft relaxing piano calm ambient instrumental")
            url = (
                f"https://freesound.org/apiv2/search/text/"
                f"?query={query}&filter=duration:[20 TO 240]&fields=id,name,previews"
                f"&page_size=10&token={FREESOUND_API_KEY}"
            )
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    chosen_piano = random.choice(results)
                    mp3_url = chosen_piano["previews"]["preview-hq-mp3"]
                    audio_bytes = requests.get(mp3_url, timeout=20).content
                    if len(audio_bytes) > 5000:
                        with open("cloud_piano.mp3", "wb") as f:
                            f.write(audio_bytes)
                        return "cloud_piano.mp3"
        except Exception as e:
            print(f"Freesound piano warning: {e}")

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"sine=frequency=261.63:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=329.63:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=392.00:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=493.88:duration={target_duration:.2f}",
            "-filter_complex",
            "[0:a]tremolo=f=0.25:d=0.6[a0];"
            "[1:a]tremolo=f=0.33:d=0.6[a1];"
            "[2:a]tremolo=f=0.20:d=0.6[a2];"
            "[3:a]tremolo=f=0.15:d=0.7[a3];"
            "[a0][a1][a2][a3]amix=inputs=4:duration=first,"
            "lowpass=f=650,aecho=0.8:0.88:120|240:0.4|0.3,volume=0.18",
            "synth_piano.mp3"
        ],
        check=True
    )
    return "synth_piano.mp3"


# ============================================================================
# 17. FINAL VIDEO RENDERING (YELLOW TITLE + PIANO CLARITY POCKET + 0.35S LOOP)
# ============================================================================

def render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times):
    line_items, total_height = prepare_words_of_world_layout(
        title, overlay_text, sentence_start_times, subtitle_text=subtitle
    )

    audio_fade_start = max(total_duration - AUDIO_FADE_DURATION, total_duration - 2.0)
    video_fade_start = max(total_duration - VIDEO_FADE_DURATION, 1.0)
    text_fade_start = max(video_fade_start - 0.30, 4.0)
    text_fade_end = text_fade_start + 0.35

    raw_vid_duration = get_duration("raw_video.mp4")
    if 0.5 < raw_vid_duration < total_duration:
        pts_multiplier = (total_duration + 0.5) / raw_vid_duration
        print(f"Stretching video: {pts_multiplier:.3f}x")
    else:
        pts_multiplier = 1.0

    adelay_ms = int(VO_START_DELAY * 1000)

    piano_duration = get_duration(piano_file)
    piano_start = (
        random.uniform(0, piano_duration - total_duration - 1)
        if piano_duration > total_duration + 4 else 0
    )

    drawtext_chain = []
    for item in line_items:
        start_t = item["start_t"]
        if item.get("instant_hook", False):
            line_alpha = (
                f"if(lt(t,{text_fade_start:.2f}),1,"
                f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/0.35,0))"
            )
        else:
            fade_in_end = start_t + 0.70
            line_alpha = (
                f"if(lt(t,{start_t:.2f}),0,"
                f"if(lt(t,{fade_in_end:.2f}),(t-{start_t:.2f})/0.70,"
                f"if(lt(t,{text_fade_start:.2f}),1,"
                f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/0.35,0))))"
            )

        y_offset = f"(h-{total_height})/2-60+{item['rel_y']}"
        drawtext_chain.append(
            f"drawtext=fontfile={item['fontfile']}:"
            f"textfile={item['fname']}:"
            f"text_shaping=1:"
            f"fontcolor={item['fontcolor']}:"
            f"fontsize={item['fontsize']}:"
            f"x=76:"
            f"y={y_offset}:"
            f"shadowcolor=black@0.88:shadowx=2:shadowy=3:"
            f"enable='gte(t,{start_t:.2f})':"
            f"alpha='{line_alpha}'"
        )

    drawtext_filters_str = ",".join(drawtext_chain)

    v_filter = (
        f"[0:v]setpts={pts_multiplier:.4f}*(PTS-STARTPTS),"
        f"scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,setsar=1,fps=30,"
        f"eq=brightness=-0.05:contrast=1.08:saturation=0.82,"
        f"colorbalance=rs=-0.02:bs=0.03:rh=0.03:gh=0.01:bh=-0.02,"
        f"noise=alls=4:allf=t+u,"
        f"vignette=PI/4,"
        f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.52:t=fill,"
        f"{drawtext_filters_str},"
        f"fade=t=out:st={video_fade_start:.2f}:d={VIDEO_FADE_DURATION}[v]"
    )

    # Cleared piano vocal-clarity pocket (100Hz HPF, -5dB @ 2.4kHz, 3.2kHz LPF, 0.28 vol)
    a_filter = (
        f"[3:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"adelay={adelay_ms}|{adelay_ms},apad=whole_dur={total_duration:.2f},"
        f"asplit=2[voice_main][voice_sc];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"highpass=f=100,"
        f"equalizer=f=2400:width_type=o:w=1.8:g=-5.0,"
        f"lowpass=f=3200,"
        f"extrastereo=m=1.30,"
        f"volume=0.28[piano_eq];"
        f"[piano_eq][voice_sc]sidechaincompress=threshold=0.03:ratio=5:attack=35:release=600:makeup=1[piano_ducked];"
        f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"apulsator=mode=sine:hz=0.08:amount=0.25,"
        f"volume={ASMR_VOLUME:.2f}[asmr_soft];"
        f"[piano_ducked][asmr_soft][voice_main]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.95,"
        f"afade=t=in:st=0:d=0.35,"
        f"afade=t=out:st={audio_fade_start:.2f}:d={AUDIO_FADE_DURATION}[a]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", "raw_video.mp4",
        "-ss", f"{piano_start:.2f}", "-stream_loop", "-1", "-i", piano_file,
        "-stream_loop", "-1", "-i", "asmr.mp3",
        "-i", "voice.mp3",
        "-filter_complex", f"{v_filter};{a_filter}",
        "-map", "[v]", "-map", "[a]",
        "-t", f"{total_duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "final_output.mp4"
    ]

    print("\nRendering final Words of the World video...")
    subprocess.run(cmd, check=True)
    print("Video rendering completed.")


# ============================================================================
# 18. UPLOADERS (CLOUDINARY + GITHUB RELEASE + LITTERBOX + CATBOX)
# ============================================================================

def upload_to_cloudinary():
    if not raw_cloud_url:
        return None
    try:
        upload_result = cloudinary.uploader.upload(
            "final_output.mp4",
            resource_type="video",
            folder="words_of_the_world_videos"
        )
        video_url = upload_result["secure_url"]
        print(f"Cloudinary upload successful: {video_url}")
        return video_url
    except Exception as e:
        print(f"Cloudinary upload skipped: {e}")
        return None


def upload_to_github_release():
    """Uploads final_output.mp4 as a GitHub Release asset and returns its direct MP4 download URL."""
    if not GITHUB_TOKEN or not GITHUB_REPOSITORY:
        return None
    try:
        headers = {
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json"
        }
        tag_name = "rendered-videos"
        rel_url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/tags/{tag_name}"
        r = requests.get(rel_url, headers=headers, timeout=20)
        if r.status_code == 200:
            release_id = r.json()["id"]
        else:
            create_r = requests.post(
                f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases",
                headers=headers,
                json={
                    "tag_name": tag_name,
                    "name": "Rendered Videos",
                    "body": "Automated Words of the World MP4 renders",
                    "draft": False,
                    "prerelease": False
                },
                timeout=20
            )
            create_r.raise_for_status()
            release_id = create_r.json()["id"]

        safe_slug = re.sub(r'[^a-zA-Z0-9_-]+', '_', title.lower()).strip('_') or "video"
        asset_name = f"wow_row{row_id}_{safe_slug}_{int(time.time())}.mp4"
        upload_url = (
            f"https://uploads.github.com/repos/{GITHUB_REPOSITORY}/releases/"
            f"{release_id}/assets?name={urllib.parse.quote(asset_name)}"
        )
        with open("final_output.mp4", "rb") as f:
            up_r = requests.post(
                upload_url,
                headers={
                    "Authorization": f"Bearer {GITHUB_TOKEN}",
                    "Content-Type": "video/mp4"
                },
                data=f.read(),
                timeout=120
            )
            up_r.raise_for_status()
            dl_url = up_r.json().get("browser_download_url", "").strip()
            if dl_url:
                print(f"GitHub Release upload successful: {dl_url}")
                return dl_url
    except Exception as e:
        print(f"GitHub Release upload skipped: {e}")
    return None


def upload_video_with_fallback():
    if UPLOAD_PROVIDER == "github":
        order = [upload_to_github_release, upload_to_cloudinary]
    else:
        order = [upload_to_cloudinary, upload_to_github_release]

    for fn in order:
        url = fn()
        if url:
            return url

    # Litterbox backup
    try:
        with open("final_output.mp4", "rb") as f:
            r = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "72h"},
                files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
                timeout=60
            )
            if r.status_code == 200 and r.text.strip().startswith("http"):
                print("Uploaded to Litterbox.")
                return r.text.strip()
    except Exception as e:
        print(f"Litterbox upload failed: {e}")

    # Catbox final backup
    with open("final_output.mp4", "rb") as f:
        r = requests.post(
            "https://catbox.moe/user/api.php",
            data={"reqtype": "fileupload"},
            files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
            timeout=60
        )
        if r.status_code != 200 or not r.text.strip().startswith("http"):
            raise RuntimeError(f"Backup upload failed: {r.text[:300]}")
        print("Uploaded to Catbox.")
        return r.text.strip()


# ============================================================================
# 19. MAIN AUTOMATION
# ============================================================================

def main():
    print("=" * 65)
    print("WORDS OF THE WORLD — AUTOMATED VIDEO GENERATOR")
    print("=" * 65)
    print(f"Title: {title}")
    if subtitle:
        print(f"Subtitle: {subtitle}")
    print(f"Niche: {niche}")
    print(f"Voice model: {VOICE_MODEL} | speed: {VOICE_SPEED} | temp: {VOICE_TEMPERATURE}")
    print(f"Exaggeration: {VOICE_EXAGGERATION} | cfg_weight: {VOICE_CFG_WEIGHT}")

    # Step 1: Generate reference-matched voiceover (Title + Body Stanzas)
    print("\nSTEP 1: Generating reference-matched voiceover...")
    sentence_start_times = generate_chatterbox_voiceover(title, overlay_text)
    vo_duration = get_duration("voice.mp3")

    # Step 2: Dynamic video duration
    total_duration = max(12.0, round(VO_START_DELAY + vo_duration + EXTRA_TAIL_SECONDS, 2))
    print(f"Voiceover length: {vo_duration:.2f}s | Total video duration: {total_duration:.2f}s")

    # Step 3: Download real background footage
    print("\nSTEP 3: Downloading background footage...")
    matched_key = detect_niche_keyword()
    download_visual_background(total_duration)

    # Step 4: ASMR audio
    print("\nSTEP 4: Preparing ASMR audio...")
    fetch_asmr_audio(matched_key, total_duration)

    # Step 5: Piano music
    print("\nSTEP 5: Preparing background piano...")
    piano_file = fetch_relaxing_piano(total_duration)

    # Step 6: Render final video
    print("\nSTEP 6: Rendering final video...")
    render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times)

    # Step 7: Upload video
    print("\nSTEP 7: Uploading final video...")
    video_url = upload_video_with_fallback()
    if not video_url:
        raise RuntimeError("Video upload did not return a valid URL.")
    print(f"Final video URL: {video_url}")

    # Step 8: Make.com webhook
    if MAKE_WEBHOOK_URL and MAKE_WEBHOOK_URL.startswith("http"):
        resp = requests.post(
            MAKE_WEBHOOK_URL,
            json={
                "row_id": row_id,
                "title": title,
                "video_url": video_url,
                "caption": caption
            },
            timeout=30
        )
        resp.raise_for_status()
        print(f"Make.com webhook completed. HTTP status: {resp.status_code}")
    else:
        print("MAKE_WEBHOOK_URL is missing. Webhook skipped.")

    print("\n" + "=" * 65)
    print("WORDS OF THE WORLD AUTOMATION COMPLETED SUCCESSFULLY")
    print("=" * 65)


if __name__ == "__main__":
    main()
