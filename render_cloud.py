import os
import re
import sys
import glob
import json
import asyncio
import random
import urllib.parse
import textwrap
import requests
import subprocess

import soundfile as sf
import numpy as np

# 1. Auto-sanitize CLOUDINARY_URL BEFORE importing cloudinary
raw_cloud = os.environ.get("CLOUDINARY_URL", "").strip().strip('"').strip("'")
if raw_cloud.startswith("CLOUDINARY_URL="):
    raw_cloud = raw_cloud.split("CLOUDINARY_URL=", 1)[1].strip().strip('"').strip("'")
os.environ["CLOUDINARY_URL"] = raw_cloud

import cloudinary
import cloudinary.uploader

try:
    if raw_cloud.startswith("cloudinary://") and "@" in raw_cloud:
        creds, cloud_name = raw_cloud.replace("cloudinary://", "", 1).split("@", 1)
        api_key, api_secret = creds.split(":", 1)
        cloudinary.config(
            cloud_name=cloud_name.strip(),
            api_key=api_key.strip(),
            api_secret=api_secret.strip(),
            secure=True
        )
except Exception as e:
    print(f"Cloudinary URL parse warning: {e}")

# 2. Load payload sent from Google Sheets
raw_payload = os.environ.get("PAYLOAD_JSON", "{}")
try:
    payload = json.loads(raw_payload) if raw_payload else {}
except Exception:
    payload = {}

row_id = str(payload.get("row_id", "1")).strip()
title = str(payload.get("title", "Dépaysement")).strip()
niche = str(payload.get("niche", "soul searching")).strip()
overlay_text = str(payload.get(
    "overlay_text",
    "There's a word in French… Dépaysement. It's the dizzy feeling of being somewhere unfamiliar, far from everything that tells you who you are."
)).strip()
search_keyword = str(payload.get("search_keyword", "lone traveler")).strip()
fallback_keyword = str(payload.get("fallback_keyword", "rain")).strip()
caption = str(payload.get(
    "caption",
    "Dépaysement | French\nThe dizzy feeling of being far from everything familiar. #wordsoftheworld #reels"
)).strip()

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip().strip('"').strip("'")
FREESOUND_API_KEY = os.environ.get("FREESOUND_API_KEY", "").strip().strip('"').strip("'")

PRIMARY_MAKE_WEBHOOK = "https://hook.us2.make.com/ga5opcigaf8fw3keq4zh5x5uy2r6gs24"
raw_webhook = os.environ.get("MAKE_WEBHOOK_URL", "").strip().strip('"').strip("'")
if raw_webhook.startswith("MAKE_WEBHOOK_URL="):
    raw_webhook = raw_webhook.split("MAKE_WEBHOOK_URL=", 1)[1].strip().strip('"').strip("'")
MAKE_WEBHOOK_URL = raw_webhook if raw_webhook.startswith("http") else PRIMARY_MAKE_WEBHOOK

VO_START_DELAY = 0.6          # Fast-Hook: Voiceover starts at 0.6 seconds (600ms)
EXTRA_TAIL_SECONDS = 4.0      # Extra 4.0 seconds of calm ASMR + Piano after voiceover finishes
AUDIO_FADE_DURATION = 1.50    # Smooth 1.50s audio fade-out so piano & rain end softly
VIDEO_FADE_DURATION = 0.35    # 0.35s micro-dissolve for seamless infinite-looping (+1.15s reading time)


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
# CHATTERBOX STANDARD VOICE & CLARITY SETTINGS
# ============================================================================
VOICE_MODEL = os.environ.get("VOICE_MODEL", "standard").strip().lower()
VOICE_TEMPERATURE = _env_float("VOICE_TEMPERATURE", 0.72)
VOICE_EXAGGERATION = _env_float("VOICE_EXAGGERATION", 0.36)
VOICE_CFG_WEIGHT = _env_float("VOICE_CFG_WEIGHT", 0.45)

VOICE_CANDIDATES = max(1, _env_int("VOICE_CANDIDATES", 2))
VOICE_SEED = _env_int("VOICE_SEED", 1234)
ALLOW_VOICE_FALLBACK = os.environ.get("ALLOW_VOICE_FALLBACK", "0").strip() == "1"
DEFAULT_VOICE_GENDER = str(payload.get("voice_preset", "male")).strip().lower()
VOICE_REPORT = os.environ.get("VOICE_REPORT", "1").strip() != "0"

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

VOICE_SPEED = min(1.0, max(0.6, _env_float("VOICE_SPEED", 0.94)))
STANZA_PAUSE_SEC = _env_float("STANZA_PAUSE_SEC", 1.05)
FINAL_STANZA_PAUSE_SEC = _env_float("FINAL_PAUSE_SEC", 1.45)

SPECTRAL_MATCH_STRENGTH = _env_float("SPECTRAL_MATCH_STRENGTH", 0.35)
SPECTRAL_MATCH_MAX_DB = 2.5
VOICE_ROOM = max(0.0, min(0.3, _env_float("VOICE_ROOM", 0.0)))

# Strict filter to reject CGI, 3D renders, cartoons, AI, and abstract loops on Pixabay
BANNED_VISUAL_TAGS = {
    "animation", "animated", "cartoon", "anime", "3d", "cgi", "render",
    "illustration", "drawing", "sketch", "painting", "art", "abstract",
    "fractal", "vj", "neon", "cyberpunk", "sci-fi", "fantasy", "ai",
    "generated", "digital", "graphic", "motion graphics", "particles",
    "matrix", "tunnel", "kaleidoscope", "geometry", "game", "virtual"
}

NICHE_AUDIO_MAP = {
    "rain": "gentle rain falling window ambient asmr",
    "ocean": "calm ocean waves beach water ambient",
    "water": "gentle stream river flowing water nature",
    "forest": "forest wind birds leaves nature ambient",
    "fire": "cozy fireplace crackling wood fire asmr",
    "night": "night crickets calm wind ambient",
    "snow": "soft winter wind snow ambient",
    "soul searching": "gentle night wind rain window ambient asmr",
    "relationship": "cozy fireplace warm rain ambient asmr",
    "healing": "gentle stream forest birds nature ambient",
    "gratitude": "morning forest birds gentle breeze ambient",
    "longing": "gentle rain falling window dark night ambient",
    "motivation": "calm ocean waves wind nature ambient",
    "love": "soft fireplace crackling gentle rain ambient",
    "self-love": "gentle rain leaves forest breeze ambient",
    "hope": "morning birds gentle water stream ambient",
    "nostalgia": "vinyl crackle gentle rain window ambient",
    "solitude": "quiet night wind crickets calm ambient"
}

PARALINGUISTIC_TAG_RE = re.compile(
    r'\[(?:sigh|gasp|chuckle|laugh|cough|clear throat|groan|sniff|shush)\]',
    flags=re.IGNORECASE
)

# 1. Smooth Acoustic Phonetic Map for Voiceover (unbroken single-breath reading)
SMOOTH_SPOKEN_MAP = {
    # French (17)
    "Dépaysement": "daypaizmahn",
    "Retrouvailles": "ruhtroovigh",
    "Sillage": "seeyahzh",
    "L'esprit de l'escalier": "lespree duh leskahlyay",
    "Coup de foudre": "koo duh foodruh",
    "Lâcher prise": "lahshay preez",
    "Tu me manques": "too muh mahnk",
    "Épanouissement": "aypahnweesmahn",
    "Douceur de vivre": "doosur duh veevruh",
    "Chagrin": "shahgran",
    "Ennui": "ahnwee",
    "Apaisement": "ahpaizmahn",
    "Tendresse": "tahndress",
    "Souvenir": "soovuhneer",
    "Âme sœur": "ahm sur",
    "Éphémère": "ayfehmair",
    "Au revoir": "oh ruhvwar",

    # Spanish (17)
    "Sobremesa": "sohbreh mehsah",
    "Duende": "dwenday",
    "Querencia": "kehrenseeah",
    "Anhelo": "ahnehloh",
    "Desvelo": "desvehloh",
    "Ojalá": "oh hahlah",
    "Madrugada": "mahdroogahdah",
    "Alma gemela": "ahlmah hehmehlah",
    "Corazonada": "kohrahsohnahdah",
    "Desahogo": "desah ohgoh",
    "Aguante": "ahgwahntay",
    "Amanecer": "ahmahnehser",
    "Echar de menos": "ehchar day mehnohs",
    "Ilusión": "eeloosyohn",
    "Despedida": "despehdeedah",
    "Soledad": "sohlehdahd",
    "Empezar de cero": "empehsar day sehroh",

    # Italian (17 + inline words)
    "Dolce far niente": "dohlchay far nyentay",
    "Sprezzatura": "spretsahtoorah",
    "Ti voglio bene": "tee vohlyoh behnay",
    "Struggimento": "stroodjeementoh",
    "Meraviglia": "mehrahveelyah",
    "Rimpianto": "reempyahntoh",
    "Cogli l'attimo": "kohlyee lahteemoh",
    "Pazienza": "pahtsyentsah",
    "Rinascita": "reenahsheetah",
    "Smarrimento": "zmahreementoh",
    "Insieme": "eensyehmay",
    "Fidarsi": "feedarsee",
    "Coraggio": "kohrahdjoh",
    "cuore": "kwohray",
    "Disgelo": "deezjehloh",
    "Speranza": "spehrahntsah",
    "Incanto": "eenkahntoh",
    "Ritrovarsi": "reetrohvarsee",

    # Japanese (17)
    "木漏れ日": "komorebi",
    "一期一会": "icheego icheeay",
    "侘び寂び": "wahbee sahbee",
    "物の哀れ": "mohno no ahwahray",
    "生き甲斐": "eekeegigh",
    "懐かしい": "nahtsookahshee",
    "七転び八起き": "nahnah kohrobee yah ohkee",
    "切ない": "setsoonigh",
    "面影": "ohmohkahgay",
    "以心伝心": "eesheen densheen",
    "初心": "shohsheen",
    "儚い": "hahkahnigh",
    "余韻": "yoheen",
    "絆": "keezoonah",
    "見守る": "meemahmohroo",
    "遠回り": "tohmahwahree",
    "有り難う": "ahreegahtoh",

    # Portuguese (16 + inline words)
    "Saudade": "sowdahjee",
    "Cafuné": "kahfooneh",
    "Desabafar": "dehzahbahfar",
    "Aconchego": "ahkohnshaygoh",
    "Companheiro": "kohmpahnyayroh",
    "com pão": "kohm pown",
    "Amor próprio": "ahmor prohpreeoh",
    "Desenrascanço": "dezenrahskahnsoh",
    "Mágoa": "mahgwah",
    "Desassossego": "dehzahsohsaygoh",
    "Sossego": "sohsaygoh",
    "Dengo": "dengoh",
    "Fôlego": "fohlehgoh",
    "Gratidão": "grahcheedown",
    "Perdoar": "perdohar",
    "Adeus": "ahdayoos",
    "a Deus": "ah dayoos",
    "Lembrança": "lembrahnsah",
    "lembranças": "lembrahnsahs",

    # Hindi (16)
    "इंतज़ार": "intehzaar",
    "बिछोह": "beechoh",
    "सुकून": "sookoon",
    "तलाश": "tuhlaash",
    "हौसला": "hawslah",
    "अपनापन": "upnahpun",
    "सब्र": "subruh",
    "ठहराव": "tehraav",
    "फ़िक्र": "fikruh",
    "अधूरा": "uhdhoorah",
    "संजोना": "sunjohnah",
    "मरहम": "murhum",
    "निभाना": "nibhaanah",
    "कशिश": "kushish",
    "तन्हाई": "tunhaaee",
    "उम्मीद": "oomeed"
}

# 2. Clean Hyphenated Pronunciation Guide for On-Screen Editorial Subtitle
DISPLAY_PRONUNCIATION_MAP = {
    # French (17)
    "Dépaysement": "day-paiz-mahn",
    "Retrouvailles": "ruh-troo-vigh",
    "Sillage": "see-yahzh",
    "L'esprit de l'escalier": "les-pree duh les-kal-yay",
    "Coup de foudre": "koo duh food-ruh",
    "Lâcher prise": "lah-shay preez",
    "Tu me manques": "too muh mahnk",
    "Épanouissement": "ay-pah-nwees-mahn",
    "Douceur de vivre": "doo-sur duh vee-vruh",
    "Chagrin": "shah-gran",
    "Ennui": "ahn-wee",
    "Apaisement": "ah-paiz-mahn",
    "Tendresse": "tahn-dress",
    "Souvenir": "soo-vuh-neer",
    "Âme sœur": "ahm sur",
    "Éphémère": "ay-feh-mair",
    "Au revoir": "oh ruh-vwar",

    # Spanish (17)
    "Sobremesa": "soh-breh-meh-sah",
    "Duende": "dwen-day",
    "Querencia": "keh-ren-see-ah",
    "Anhelo": "ah-neh-loh",
    "Desvelo": "des-veh-loh",
    "Ojalá": "oh-hah-lah",
    "Madrugada": "mah-droo-gah-dah",
    "Alma gemela": "ahl-mah heh-meh-lah",
    "Corazonada": "koh-rah-soh-nah-dah",
    "Desahogo": "des-ah-oh-goh",
    "Aguante": "ah-gwan-tay",
    "Amanecer": "ah-mah-neh-ser",
    "Echar de menos": "eh-char day meh-nohs",
    "Ilusión": "ee-loo-syohn",
    "Despedida": "des-peh-dee-dah",
    "Soledad": "soh-leh-dahd",
    "Empezar de cero": "em-peh-sar day seh-roh",

    # Italian (17)
    "Dolce far niente": "dohl-chay far nyen-tay",
    "Sprezzatura": "spret-sah-too-rah",
    "Ti voglio bene": "tee vohl-yoh beh-nay",
    "Struggimento": "strood-jee-men-toh",
    "Meraviglia": "meh-rah-veel-yah",
    "Rimpianto": "reem-pyahn-toh",
    "Cogli l'attimo": "kohl-yee laht-tee-moh",
    "Pazienza": "pah-tsyen-tsah",
    "Rinascita": "ree-nah-shee-tah",
    "Smarrimento": "zmar-ree-men-toh",
    "Insieme": "een-syeh-may",
    "Fidarsi": "fee-dar-see",
    "Coraggio": "koh-rahd-joh",
    "Disgelo": "deez-jeh-loh",
    "Speranza": "speh-rahn-tsah",
    "Incanto": "een-kahn-toh",
    "Ritrovarsi": "ree-troh-var-see",

    # Japanese (17)
    "木漏れ日": "komorebi",
    "一期一会": "ichigo ichie",
    "侘び寂び": "wabi-sabi",
    "物の哀れ": "mono no aware",
    "生き甲斐": "ikigai",
    "懐かしい": "natsukashii",
    "七転び八起き": "nana korobi ya oki",
    "切ない": "setsunai",
    "面影": "omokage",
    "以心伝心": "ishin denshin",
    "初心": "shoshin",
    "儚い": "hakanai",
    "余韻": "yoin",
    "絆": "kizuna",
    "見守る": "mimamoru",
    "遠回り": "toomawari",
    "有り難う": "arigatou",

    # Portuguese (16)
    "Saudade": "sow-dah-jee",
    "Cafuné": "kah-foo-neh",
    "Desabafar": "deh-zah-bah-far",
    "Aconchego": "ah-kohn-shay-goh",
    "Companheiro": "kohm-pah-nyay-roh",
    "Amor próprio": "ah-mor proh-pree-oh",
    "Desenrascanço": "deh-zen-rah-skahn-soh",
    "Mágoa": "mah-gwah",
    "Desassossego": "deh-zah-soh-say-goh",
    "Sossego": "soh-say-goh",
    "Dengo": "den-goh",
    "Fôlego": "foh-leh-goh",
    "Gratidão": "grah-chee-down",
    "Perdoar": "per-doh-ar",
    "Adeus": "ah-day-oos",
    "Lembrança": "lem-brahn-sah",

    # Hindi (16)
    "इंतज़ार": "intezaar",
    "बिछोह": "bichoh",
    "सुकून": "sukoon",
    "तलाश": "talaash",
    "हौसला": "hausla",
    "अपनापन": "apnapan",
    "सब्र": "sabr",
    "ठहराव": "thehrav",
    "फ़िक्र": "fikr",
    "अधूरा": "adhoora",
    "संजोना": "sanjona",
    "मरहम": "murhum",
    "निभाना": "nibhana",
    "कशिश": "kashish",
    "तन्हाई": "tanhai",
    "उम्मीद": "ummeed"
}


def ensure_assets():
    """Downloads Poetic Serif Font and builds Merged Hindi+Latin Serif Font."""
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
                    print(f"Downloaded poetic serif font successfully from {f_url}")
                    break
            except Exception as e:
                print(f"Font attempt skipped: {e}")

    if not os.path.exists("MergedHindiSerif.ttf"):
        try:
            from fontTools.merge import Merger
            latin_base = "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf"
            dev_base = "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Regular.ttf"
            if os.path.exists(latin_base) and os.path.exists(dev_base):
                merger = Merger()
                merged = merger.merge([latin_base, dev_base])
                merged.save("MergedHindiSerif.ttf")
                print("Created MergedHindiSerif.ttf (Latin + Devanagari) successfully.")
        except Exception as e:
            print(f"Merged Hindi font build skipped: {e}")


def get_font_for_text(line_text):
    """Selects the right serif font per line for Latin, Japanese Kanji/Kana, or Hindi Devanagari."""
    if re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', line_text):
        cjk_candidates = [
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"
        ]
        for p in cjk_candidates:
            if os.path.exists(p):
                return p

    if re.search(r'[\u0900-\u097f]', line_text):
        if os.path.exists("MergedHindiSerif.ttf"):
            return "MergedHindiSerif.ttf"
        dev_path = "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Regular.ttf"
        if os.path.exists(dev_path):
            return dev_path

    latin_candidates = [
        "PoetrySerif.ttf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Regular.ttf",
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    ]
    for p in latin_candidates:
        if os.path.exists(p) and os.path.getsize(p) > 20_000:
            return p
    return "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"


def build_editorial_subtitle(title_str, overlay_str, caption_str):
    """
    UPGRADE 2: Builds the editorial '[ Language  •  pronunciation ]' sub-header
    shown directly below the Yellow Title.
    """
    lang_label = ""
    first_line = caption_str.splitlines()[0] if caption_str else ""
    if "|" in first_line:
        lang_label = first_line.split("|")[-1].strip()

    if not lang_label:
        for l_name in ["French", "Spanish", "Italian", "Japanese", "Portuguese", "Hindi"]:
            if l_name.lower() in f"{overlay_str} {caption_str}".lower():
                lang_label = l_name
                break

    clean_t = (title_str or "").strip()
    pron = DISPLAY_PRONUNCIATION_MAP.get(clean_t, "")
    if not pron:
        m = re.search(r'\(([^)]+)\)', first_line)
        if m:
            pron = m.group(1).strip()

    if lang_label and pron:
        return f"[ {lang_label}  •  {pron} ]"
    elif lang_label:
        return f"[ {lang_label} ]"
    return ""


def split_body_stanzas(body_text):
    """Splits overlay_text consistently so spoken stanzas and visual stanzas stay 1-to-1 synced."""
    cleaned = (body_text or "").replace("\r\n", "\n").replace("\u2028", "\n").replace("\u2029", "\n").strip()
    if not cleaned:
        cleaned = "Peace comes from within.\nDo not seek it without."

    raw_lines = [l.strip() for l in cleaned.split("\n") if l.strip()]
    if len(raw_lines) == 1 and ". " in cleaned:
        return [s.strip() for s in re.split(r'(?<=[.!?])\s+', cleaned) if s.strip()]
    return [s.strip() for s in re.split(r'\n\s*\n', cleaned) if s.strip()]


def prepare_poetic_lines(title_text, body_text, caption_text, sentence_start_times=None):
    """
    UPGRADES 1, 2 & 4 + 0.6s Fast-Hook Layout:
      1) Yellow Title (#FFD700, fontsize=58) locked at 100% opacity on Frame 0 (t=0.00s) for IG/FB Grid Cover
      2) Editorial Sub-Header '[ Language • Pronunciation ]' (#E6C687, fontsize=32) locked at 100% opacity on Frame 0 (t=0.00s)
      3) Overlay_Text stanzas (#f5f5f3, fontsize=45) fade in line-by-line synced to each spoken sentence (starting at t=0.60s)
    """
    items = []
    current_y = 0
    file_idx = 0

    # --- 1. YELLOW TITLE BLOCK (UPGRADE 4: 100% visible at t=0.00s for IG/FB Thumbnail Cover) ---
    clean_title = (title_text or "").strip()
    if clean_title:
        title_wrapped = textwrap.wrap(clean_title, width=22) or [clean_title]
        title_line_height = 70

        for t_line in title_wrapped:
            fname = f"quote_line_{file_idx}.txt"
            with open(fname, "w", encoding="utf-8", newline="\n") as f:
                f.write(t_line)
            items.append({
                "fname": fname,
                "rel_y": current_y,
                "fontsize": 58,
                "fontcolor": "#FFD700",
                "fontfile": get_font_for_text(t_line),
                "start_t": 0.00,
                "instant_header": True
            })
            current_y += title_line_height
            file_idx += 1

        # --- 2. EDITORIAL SUB-HEADER '[ Language  •  Pronunciation ]' (UPGRADE 4: 100% visible at t=0.00s) ---
        subtitle_str = build_editorial_subtitle(title_text, body_text, caption_text)
        if subtitle_str:
            fname = f"quote_line_{file_idx}.txt"
            with open(fname, "w", encoding="utf-8", newline="\n") as f:
                f.write(subtitle_str)
            items.append({
                "fname": fname,
                "rel_y": current_y + 4,
                "fontsize": 32,
                "fontcolor": "#E6C687",   # Soft Champagne Gold
                "fontfile": get_font_for_text(subtitle_str),
                "start_t": 0.00,
                "instant_header": True
            })
            current_y += 44 + 42          # Subtitle height (44px) + gap before body text (42px)
            file_idx += 1
        else:
            current_y += 50

    # --- 3. OVERLAY_TEXT BLOCK (Each stanza synced to its voiceover sentence timestamp) ---
    stanzas = split_body_stanzas(body_text)

    line_height = 58
    stanza_gap = 34

    for s_idx, stanza in enumerate(stanzas):
        if sentence_start_times and s_idx < len(sentence_start_times):
            stanza_base_t = sentence_start_times[s_idx]
        elif sentence_start_times:
            stanza_base_t = sentence_start_times[-1] + ((s_idx - len(sentence_start_times) + 1) * 3.0)
        else:
            stanza_base_t = VO_START_DELAY + (s_idx * 3.2)

        line_in_stanza = 0
        for raw_line in stanza.split("\n"):
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            wrapped = textwrap.wrap(raw_line, width=30)
            for w_line in wrapped:
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="\n") as f:
                    f.write(w_line)
                items.append({
                    "fname": fname,
                    "rel_y": current_y,
                    "fontsize": 45,
                    "fontcolor": "#f5f5f3",
                    "fontfile": get_font_for_text(w_line),
                    "start_t": round(stanza_base_t + (line_in_stanza * 0.28), 2),
                    "instant_header": False
                })
                current_y += line_height
                file_idx += 1
                line_in_stanza += 1

        if s_idx < len(stanzas) - 1:
            current_y += stanza_gap

    total_height = max(current_y - line_height, 60)
    return items, total_height


def get_duration(filename):
    try:
        out = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", filename
        ], text=True).strip()
        return float(out)
    except Exception:
        return 10.0


def apply_edge_fade(samples, sr=24000, fade_ms=25):
    audio = np.asarray(samples, dtype=np.float32).copy()
    n = min(int(sr * fade_ms / 1000.0), len(audio) // 4)
    if n > 1:
        audio[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return audio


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
    Prepares the uploaded reference recording completely unprocessed
    (no silence removal, EQ, compression, or de-essing) as 24 kHz mono WAV.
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
                check=True,
                capture_output=True
            )
            dur = get_duration(out)
            if os.path.exists(out) and os.path.getsize(out) > 5000 and dur > 5.5:
                print(f"Reference ready: {out} ({dur:.2f}s)")
                return out
        except Exception as e:
            print(f"Reference preparation failed: {e}")

        raise RuntimeError(
            "Voice reference could not be prepared or is too short (<5.5s). "
            "Please check the reference MP3 file."
        )

    if not ALLOW_VOICE_FALLBACK:
        raise FileNotFoundError(
            "No voice reference found. Upload 'voice_ref - Copy (3).mp3' "
            "or rename it to 'voice_ref.mp3' in the repository root."
        )

    try:
        import edge_tts
        is_female = ("female" in DEFAULT_VOICE_GENDER)
        seed_voice = "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"
        seed_text = (
            "Sometimes the quietest moments in life carry the deepest meaning. "
            "Take a slow breath, let the noise fade away, and listen closely to "
            "what your heart has been trying to tell you."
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
    """Slows down audio without changing pitch using rubberband (transients=crisp) with atempo fallback."""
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
                    check=True,
                    capture_output=True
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


def prepare_spoken_script(title_str, overlay_str, caption_str):
    """
    Replaces foreign words in the spoken voiceover script ONLY (leaving on-screen visual text untouched)
    so Chatterbox Standard reads the entire quote smoothly without stumbling over foreign spellings.
    """
    spoken = PARALINGUISTIC_TAG_RE.sub("", overlay_str)
    spoken = spoken.replace("…", "...").replace("\u2014", ", ").replace("\u2013", ", ")

    for word, phonetic in sorted(SMOOTH_SPOKEN_MAP.items(), key=lambda x: len(x[0]), reverse=True):
        if word in spoken:
            spoken = spoken.replace(word, phonetic)

    clean_title = (title_str or "").strip()
    if clean_title and clean_title in spoken and clean_title not in SMOOTH_SPOKEN_MAP:
        first_line = caption_str.splitlines()[0] if caption_str else ""
        m = re.search(r'\(([^)]+)\)', first_line)
        if m:
            spoken = spoken.replace(clean_title, m.group(1).strip())

    return re.sub(r'\s+', ' ', spoken).strip()


def generate_chatterbox_voiceover(title_word, text, caption_text):
    """
    Generates reference-cloned Chatterbox Standard narration synced 1-to-1 with each visual stanza,
    using SMOOTH_SPOKEN_MAP for natural foreign-word pronunciation and Clarity EQ mastering.
    """
    raw_stanzas = split_body_stanzas(text)
    phrases = [
        prepare_spoken_script(title_word, s.replace("\n", " "), caption_text)
        for s in raw_stanzas
    ]
    phrases = [p for p in phrases if p]
    if not phrases:
        phrases = ["Peace comes from within."]

    ref_clip = prepare_reference_voice_clip()
    sentence_start_times = []
    raw_gen = False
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
        total_phrases = len(phrases)
        pause_rng = random.Random(VOICE_SEED)

        for i, phrase in enumerate(phrases):
            sent_start_sec = round(VO_START_DELAY + (cumulative_samples / float(sr)), 2)
            sentence_start_times.append(sent_start_sec)
            print(f"\nGenerating stanza {i + 1}/{total_phrases} (starts at {sent_start_sec:.2f}s): {phrase}")

            n_takes = VOICE_CANDIDATES if ref_emb is not None else 1
            takes = []

            for c in range(n_takes):
                if torch is not None:
                    torch.manual_seed(VOICE_SEED + i * 101 + c * 13)

                wav_tensor = tts_model.generate(phrase, **gen_kwargs)
                wav_np = wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)
                if wav_np.ndim > 1:
                    wav_np = wav_np.mean(axis=0)

                if len(wav_np) < int(sr * 0.25):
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

            if i < total_phrases - 1:
                next_is_final = (i + 1 == total_phrases - 1)
                pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
                pause_sec *= pause_rng.uniform(0.94, 1.06)
                pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
                segments.append(pause_samples)
                cumulative_samples += len(pause_samples)

        segments.append(np.zeros(int(sr * 0.50), dtype=np.float32))
        sf.write("voice_raw.wav", np.concatenate(segments), sr)

        if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
            print("\nChatterbox voice generation completed.")
            raw_gen = True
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
        print(f"Chatterbox error ({e}), falling back to Edge-TTS...")

    if not raw_gen and ALLOW_VOICE_FALLBACK:
        sentence_start_times = []
        try:
            import edge_tts
            is_female = ("female" in DEFAULT_VOICE_GENDER)
            fb_voice = "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"
            clean_fb = " ... ".join(phrases)
            print(f"Using Edge-TTS fallback: {fb_voice}")
            communicate = edge_tts.Communicate(clean_fb, voice=fb_voice, rate="-8%", pitch="-2Hz")
            asyncio.run(communicate.save("voice_edge.mp3"))
            subprocess.run(
                ["ffmpeg", "-y", "-i", "voice_edge.mp3", "-ar", "24000", "-ac", "1", "voice_raw.wav"],
                check=True
            )
            if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
                raw_gen = True
        except Exception as e2:
            print(f"Fallback TTS failed: {e2}")

    if raw_gen:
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
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_raw.wav",
                "-af", ",".join(chain),
                "-ar", "44100", "-ac", "2", "voice.mp3"
            ], check=True)
        except Exception as e:
            print(f"Mastering fallback: {e}")
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_raw.wav",
                "-af", "loudnorm=I=-14", "-ar", "44100", "-ac", "2", "voice.mp3"
            ], check=True)
    else:
        raise RuntimeError("No usable voiceover was generated.")

    if len(sentence_start_times) != len(phrases):
        vo_dur = get_duration("voice.mp3")
        total_chars = max(sum(len(p) for p in phrases), 1)
        elapsed = 0.0
        sentence_start_times = []
        for p in phrases:
            sentence_start_times.append(round(VO_START_DELAY + elapsed, 2))
            elapsed += (len(p) / total_chars) * vo_dur

    return sentence_start_times


def detect_niche_keyword():
    niche_lower = niche.lower().strip()
    if niche_lower in NICHE_AUDIO_MAP:
        return niche_lower
    combined = f"{niche} {search_keyword} {fallback_keyword}".lower()
    for key in NICHE_AUDIO_MAP:
        if key in combined:
            return key
    return "rain"


def is_real_camera_footage(hit):
    """
    MODIFICATION 1: Enforces 100% real camera footage by checking Pixabay hit type & tags
    against BANNED_VISUAL_TAGS (rejects 3D, CGI, animation, AI, cartoon, and abstract clips).
    """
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
    """
    MODIFICATION 1: Uses ONLY real camera footage (video_type=film + BANNED_VISUAL_TAGS filter).
    Never uses Pollinations AI or synthetic image generation.
    """
    if PIXABAY_API_KEY:
        try:
            real_footage_queries = [
                urllib.parse.quote(search_keyword),
                urllib.parse.quote(fallback_keyword),
                "calm+nature+rain",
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
                            vids = chosen.get("videos", {})
                            v_url = (
                                vids.get("large", {}).get("url")
                                or vids.get("medium", {}).get("url")
                                or vids.get("small", {}).get("url")
                            )
                            if v_url:
                                vid_data = requests.get(v_url, timeout=60).content
                                if len(vid_data) > 50_000:
                                    with open("raw_video.mp4", "wb") as f:
                                        f.write(vid_data)
                                    print(f"Downloaded verified REAL camera footage from Pixabay (query='{q}', tags='{chosen.get('tags', '')}').")
                                    return
        except Exception as e:
            print(f"Pixabay real footage search warning: {e}")

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"color=c=#0d1b2a:s=1080x1920:r=30:d={target_duration:.2f}",
        "-vf", "noise=alls=8:allf=t+u",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "raw_video.mp4"
    ], check=True)


def fetch_asmr_audio(matched_key, target_duration):
    if FREESOUND_API_KEY:
        try:
            q_str = NICHE_AUDIO_MAP.get(matched_key, f"{search_keyword} ambient")
            query = urllib.parse.quote(q_str)
            url = (
                f"https://freesound.org/apiv2/search/text/"
                f"?query={query}&filter=duration:[15 TO 180]&fields=id,name,previews"
                f"&page_size=8&token={FREESOUND_API_KEY}"
            )
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    chosen = random.choice(results)
                    mp3_url = chosen.get("previews", {}).get("preview-hq-mp3")
                    if mp3_url:
                        audio_data = requests.get(mp3_url, timeout=20).content
                        if len(audio_data) > 5000:
                            with open("asmr.mp3", "wb") as f:
                                f.write(audio_data)
                            return
        except Exception as e:
            print(f"Freesound ASMR fallback triggered: {e}")

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"anoisesrc=d={target_duration:.2f}:c=pink:r=44100:a=0.10",
        "-af", "bandpass=f=900:width_type=h:w=700,tremolo=f=0.4:d=0.35,extrastereo=m=2.0",
        "asmr.mp3"
    ], check=True)


def fetch_relaxing_piano(target_duration):
    """Automatically detects your uploaded custom piano.mp3 before falling back to Freesound."""
    for filename in ["piano.mp3", "bgm.mp3", "audio/piano.mp3", "audio/default.mp3"]:
        if os.path.exists(filename) and os.path.getsize(filename) > 10_000:
            print(f"Using custom uploaded track: {filename}")
            return filename

    excluded = {
        "asmr.mp3", "voice.mp3", "voice_raw.mp3", "voice_edge.mp3",
        "seed_ref.mp3", "cloud_piano.mp3", "synth_piano.mp3", "pause_gap.mp3"
    } | {os.path.basename(c) for c in REFERENCE_CANDIDATES}
    if VOICE_REFERENCE_FILE:
        excluded.add(os.path.basename(VOICE_REFERENCE_FILE))

    custom_candidates = []
    for pattern in ["*.mp3", "music/*.mp3", "audio/*.mp3"]:
        for f in glob.glob(pattern):
            if os.path.basename(f) not in excluded and os.path.getsize(f) > 10_000:
                custom_candidates.append(f)
    if custom_candidates:
        chosen_custom = random.choice(custom_candidates)
        print(f"Using custom uploaded music track: {chosen_custom}")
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
                    chosen = random.choice(results)
                    mp3_url = chosen.get("previews", {}).get("preview-hq-mp3")
                    if mp3_url:
                        audio_data = requests.get(mp3_url, timeout=20).content
                        if len(audio_data) > 5000:
                            with open("cloud_piano.mp3", "wb") as f:
                                f.write(audio_data)
                            return "cloud_piano.mp3"
        except Exception as e:
            print(f"Freesound Piano fallback triggered: {e}")

    subprocess.run([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"sine=frequency=261.63:duration={target_duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=329.63:duration={target_duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=392.00:duration={target_duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=493.88:duration={target_duration:.2f}",
        "-filter_complex", (
            "[0:a]tremolo=f=0.25:d=0.6[a0];"
            "[1:a]tremolo=f=0.33:d=0.6[a1];"
            "[2:a]tremolo=f=0.20:d=0.6[a2];"
            "[3:a]tremolo=f=0.15:d=0.7[a3];"
            "[a0][a1][a2][a3]amix=inputs=4:duration=first,"
            "lowpass=f=650,aecho=0.8:0.88:120|240:0.4|0.3,volume=0.18"
        ),
        "synth_piano.mp3"
    ], check=True)
    return "synth_piano.mp3"


def render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times):
    raw_vid_duration = get_duration("raw_video.mp4")
    if raw_vid_duration < total_duration and raw_vid_duration > 0.5:
        pts_multiplier = (total_duration + 0.5) / raw_vid_duration
        print(f"Video is {raw_vid_duration:.2f}s (< {total_duration:.2f}s). Stretching speed (setpts={pts_multiplier:.4f}*PTS).")
    else:
        pts_multiplier = 1.0

    piano_dur = get_duration(piano_file)
    max_offset = max(0.0, piano_dur - total_duration - 2.0)
    piano_start = random.uniform(0.0, max_offset) if max_offset > 4.0 else 0.0

    line_items, total_height = prepare_poetic_lines(title, overlay_text, caption, sentence_start_times)

    # MODIFICATION 2: Separate 1.50s Audio Fade-Out from 0.35s Visual Micro-Dissolve (+1.15s extra reading time)
    audio_fade_start = max(total_duration - AUDIO_FADE_DURATION, total_duration - 2.0)
    video_fade_start = max(total_duration - VIDEO_FADE_DURATION, 1.0)
    text_fade_start = max(video_fade_start - 0.30, 4.0)
    text_fade_end = text_fade_start + 0.35

    base_y = int((1920 - total_height) / 2 - 70)
    bar_y = max(base_y - 6, 120)
    bar_h = total_height + 56

    drawtext_filters = []
    for item in line_items:
        start_t = item["start_t"]
        if item.get("instant_header", False):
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
        y_pos = base_y + item["rel_y"]
        drawtext_filters.append(
            f"drawtext=fontfile={item['fontfile']}:"
            f"textfile={item['fname']}:"
            f"fontcolor={item['fontcolor']}:"
            f"fontsize={item['fontsize']}:"
            f"x=76:"
            f"y={y_pos}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=3:"
            f"enable='gte(t,{start_t:.2f})':"
            f"alpha='{line_alpha}'"
        )

    drawtext_filters_str = ",".join(drawtext_filters)
    vo_start = VO_START_DELAY
    vo_end = VO_START_DELAY + vo_duration
    adelay_ms = int(VO_START_DELAY * 1000)

    # UPGRADE 3: Smooth 0.45s Pre-Voice Ducking Ramp & 1.20s Post-Voice Swell Ramp
    duck_ramp = 0.45
    swell_ramp = 1.20
    duck_start = max(0.0, round(vo_start - duck_ramp, 2))
    swell_end = round(vo_end + swell_ramp, 2)

    piano_vol_expr = (
        f"if(lt(t,{duck_start:.2f}),0.35,"
        f"if(lt(t,{vo_start:.2f}),0.35-0.19*((t-{duck_start:.2f})/{duck_ramp:.2f}),"
        f"if(lt(t,{vo_end:.2f}),0.16,"
        f"if(lt(t,{swell_end:.2f}),0.16+0.19*((t-{vo_end:.2f})/{swell_ramp:.2f}),0.35))))"
    )
    asmr_vol_expr = (
        f"if(lt(t,{duck_start:.2f}),0.42,"
        f"if(lt(t,{vo_start:.2f}),0.42-0.22*((t-{duck_start:.2f})/{duck_ramp:.2f}),"
        f"if(lt(t,{vo_end:.2f}),0.20,"
        f"if(lt(t,{swell_end:.2f}),0.20+0.22*((t-{vo_end:.2f})/{swell_ramp:.2f}),0.42))))"
    )

    v_filter = (
        f"[0:v]setpts={pts_multiplier:.4f}*PTS,"
        f"scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,setsar=1,fps=30,"
        f"eq=brightness=-0.05:contrast=1.08:saturation=0.82,"
        f"colorbalance=rs=-0.02:bs=0.03:rh=0.03:gh=0.01:bh=-0.02,"
        f"noise=alls=4:allf=t+u,"
        f"vignette=PI/4,"
        f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.46:t=fill,"
        f"drawbox=x=50:y={bar_y}:w=3:h={bar_h}:color=#FFD700@0.65:t=fill:enable='between(t,0.00,{text_fade_end:.2f})',"
        f"{drawtext_filters_str},"
        f"fade=t=out:st={video_fade_start:.2f}:d={VIDEO_FADE_DURATION}[v]"
    )

    a_filter = (
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"highpass=f=100,equalizer=f=2400:width_type=o:w=1.8:g=-5.0,"
        f"lowpass=f=3200,volume='{piano_vol_expr}':eval=frame[piano];"
        f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"apulsator=mode=sine:hz=0.08:amount=0.25,"
        f"volume='{asmr_vol_expr}':eval=frame[asmr];"
        f"[3:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"adelay={adelay_ms}|{adelay_ms},apad=whole_dur={total_duration:.2f}[voice];"
        f"[piano][asmr][voice]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.95,"
        f"afade=t=in:st=0:d=0.6,"
        f"afade=t=out:st={audio_fade_start:.2f}:d={AUDIO_FADE_DURATION}[a]"
    )

    filter_complex = f"{v_filter};{a_filter}"
    subprocess.run([
        "ffmpeg", "-y",
        "-i", "raw_video.mp4",
        "-ss", f"{piano_start:.2f}", "-stream_loop", "-1", "-i", piano_file,
        "-stream_loop", "-1", "-i", "asmr.mp3",
        "-i", "voice.mp3",
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "[a]",
        "-t", f"{total_duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "final_output.mp4"
    ], check=True)


def verify_url_accessible(url):
    """Confirms the MP4 link is publicly downloadable over HTTPS before sending to Make.com."""
    if not url or not url.startswith("https://"):
        return False
    try:
        r = requests.get(url, stream=True, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        ok = r.status_code in (200, 206)
        r.close()
        return ok
    except Exception as e:
        print(f"URL verification failed for {url}: {e}")
        return False


def upload_to_github_release(filepath):
    """Uses GITHUB_TOKEN to host final_output.mp4 directly on GitHub Releases CDN."""
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    gh_repo = os.environ.get("GITHUB_REPOSITORY", "maaaaaaaahiuddin-code/cloud-video-engine").strip()
    if not gh_token:
        return ""

    headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json"
    }
    tag_name = "rendered-videos"
    api_base = f"https://api.github.com/repos/{gh_repo}"

    r = requests.get(f"{api_base}/releases/tags/{tag_name}", headers=headers, timeout=20)
    if r.status_code == 200:
        release_data = r.json()
    else:
        r_create = requests.post(
            f"{api_base}/releases",
            headers=headers,
            json={
                "tag_name": tag_name,
                "name": "Automated Cloud Videos",
                "body": "Hosted MP4 assets for Make.com social publishing.",
                "draft": False,
                "prerelease": False
            },
            timeout=20
        )
        if r_create.status_code not in (200, 201):
            print(f"GitHub Release creation warning: {r_create.status_code} {r_create.text}")
            return ""
        release_data = r_create.json()

    release_id = release_data.get("id")
    asset_name = f"video_row_{row_id}_{random.randint(1000, 9999)}.mp4"

    upload_url = f"https://uploads.github.com/repos/{gh_repo}/releases/{release_id}/assets?name={asset_name}"
    upload_headers = {
        "Authorization": f"Bearer {gh_token}",
        "Content-Type": "video/mp4",
        "Accept": "application/vnd.github+json"
    }
    with open(filepath, "rb") as f:
        r_up = requests.post(upload_url, headers=upload_headers, data=f, timeout=120)

    if r_up.status_code in (200, 201):
        dl_url = r_up.json().get("browser_download_url", "")
        if verify_url_accessible(dl_url):
            print(f"Uploaded to GitHub Releases CDN successfully: {dl_url}")
            return dl_url
    else:
        print(f"GitHub Release asset upload warning: {r_up.status_code} {r_up.text}")
    return ""


def upload_video_with_fallback():
    if os.environ.get("CLOUDINARY_URL", "").startswith("cloudinary://"):
        try:
            res = cloudinary.uploader.upload(
                "final_output.mp4",
                resource_type="video",
                folder="auto_relaxing_videos",
                timeout=120
            )
            video_url = res.get("secure_url", "")
            if verify_url_accessible(video_url):
                print(f"Uploaded to Cloudinary successfully: {video_url}")
                return video_url
        except Exception as e:
            print(f"Cloudinary upload skipped ({e}). Trying GitHub Release CDN...")

    try:
        gh_url = upload_to_github_release("final_output.mp4")
        if gh_url:
            return gh_url
    except Exception as e_gh:
        print(f"GitHub Release upload skipped: {e_gh}")

    try:
        with open("final_output.mp4", "rb") as f:
            r = requests.post(
                "https://tmpfiles.org/api/v1/upload",
                files={"file": ("final_output.mp4", f, "video/mp4")},
                timeout=60
            )
        if r.status_code == 200:
            raw_url = r.json().get("data", {}).get("url", "")
            if raw_url:
                direct_url = raw_url.replace("http://", "https://", 1).replace("tmpfiles.org/", "tmpfiles.org/dl/", 1)
                if verify_url_accessible(direct_url):
                    print(f"Uploaded to tmpfiles.org (HTTPS) successfully: {direct_url}")
                    return direct_url
    except Exception as e_tmp:
        print(f"tmpfiles backup failed: {e_tmp}")

    try:
        with open("final_output.mp4", "rb") as f:
            r = requests.post(
                "https://0x0.st",
                files={"file": ("final_output.mp4", f, "video/mp4")},
                headers={"User-Agent": "CloudVideoRenderer/1.0"},
                timeout=60
            )
        if r.status_code == 200 and r.text.strip().startswith("https://"):
            url = r.text.strip()
            if verify_url_accessible(url):
                print(f"Uploaded to 0x0.st successfully: {url}")
                return url
    except Exception as e_0x0:
        print(f"0x0.st backup failed: {e_0x0}")

    try:
        with open("final_output.mp4", "rb") as f:
            r = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "72h"},
                files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
                timeout=60
            )
        if r.status_code == 200 and r.text.strip().startswith("https://"):
            url = r.text.strip()
            print(f"Uploaded to Litterbox successfully: {url}")
            return url
    except Exception as e_lit:
        print(f"Litterbox backup failed: {e_lit}")

    return ""


def main():
    ensure_assets()

    # Step 1: Generate Chatterbox Standard Voiceover FIRST & capture exact stanza timestamps
    sentence_start_times = generate_chatterbox_voiceover(title, overlay_text, caption)
    vo_duration = get_duration("voice.mp3")

    # Step 2: Calculate Dynamic Total Video Duration = 0.6s fast-hook intro + full voiceover + 4.0s extra tail
    total_duration = max(12.0, round(VO_START_DELAY + vo_duration + EXTRA_TAIL_SECONDS, 2))
    print(f"Voiceover length: {vo_duration:.2f}s -> Dynamic Total Video Duration set to: {total_duration:.2f}s (0.6s intro + 4.0s tail)")

    # Step 3: Download verified real camera footage & audio tracks matched to total_duration
    matched_niche = detect_niche_keyword()
    download_visual_background(total_duration)
    fetch_asmr_audio(matched_niche, total_duration)
    piano_file = fetch_relaxing_piano(total_duration)

    # Step 4: Render final video with 0.35s loop micro-dissolve & 3D binaural ASMR drift
    render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times)
    video_url = upload_video_with_fallback()
    print(f"Final Hosted Video URL: {video_url}")

    if not video_url or not video_url.startswith("http"):
        raise RuntimeError("Video upload failed across all hosts; no valid video_url to send to Make.com!")

    webhook_payload = {
        "row_id": row_id,
        "title": title,
        "video_url": video_url,
        "caption": caption
    }

    target_webhooks = [PRIMARY_MAKE_WEBHOOK]
    if MAKE_WEBHOOK_URL.startswith("http") and MAKE_WEBHOOK_URL != PRIMARY_MAKE_WEBHOOK:
        target_webhooks.append(MAKE_WEBHOOK_URL)

    for wh_url in target_webhooks:
        resp = requests.post(
            wh_url,
            json=webhook_payload,
            headers={"Content-Type": "application/json"},
            timeout=30
        )
        print(f"Sent webhook to {wh_url} -> Status: {resp.status_code} | Response: {resp.text}")


if __name__ == "__main__":
    main()
