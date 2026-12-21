"""
Loquendo TTS LZ — API de síntesis de voz (TTS)
Autor: Freddy Lazo (LZ)
"""

from collections import OrderedDict
from contextlib import asynccontextmanager
from io import BytesIO
import os
import re
from typing import Optional

from fastapi import FastAPI, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
import httpx
from pydantic import BaseModel, Field

from voices import ENGINE_NAMES, FLAT_VOICES, LANG_NAMES, VOICES_BY_LANG, resolve_voice

# Configuración general (personalizable mediante variables de entorno)
APP_NAME = os.getenv("LZ_APP_NAME", "Loquendo TTS LZ")
APP_VERSION = "2.0.0"
APP_AUTHOR = "Freddy Lazo"
APP_BRAND = "LZ"

ODDCAST_TTS_URL = os.getenv("LZ_ODDCAST_URL", "https://cache-a.oddcast.com/tts/genB.php")
ODDCAST_ACCOUNT_ID = os.getenv("LZ_ODDCAST_ACCOUNT_ID", "9066743")
CHUNK_MAX_CHARS = int(os.getenv("LZ_CHUNK_MAX_CHARS", "400"))
MAX_TOTAL_CHARS = int(os.getenv("LZ_MAX_TOTAL_CHARS", "3000"))
REQUEST_TIMEOUT = float(os.getenv("LZ_REQUEST_TIMEOUT", "30.0"))
API_KEY = os.getenv("LZ_API_KEY", "").strip()
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("LZ_CORS_ORIGINS", "*").split(",")
    if origin.strip()
]

_http_client: Optional[httpx.AsyncClient] = None


def _build_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(REQUEST_TIMEOUT),
        follow_redirects=True,
        headers={
            "User-Agent": "Loquendo-TTS-LZ/2.0 (by Freddy Lazo)",
            "Accept": "audio/mpeg, audio/*;q=0.9, */*;q=0.1",
        },
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _http_client
    _http_client = _build_http_client()
    try:
        yield
    finally:
        if _http_client is not None:
            await _http_client.aclose()
            _http_client = None


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description=f"API de síntesis de voz desarrollada por {APP_AUTHOR} ({APP_BRAND}).",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class TTSRequest(BaseModel):
    voice: str = Field(..., min_length=1, description="ID de la voz (ej. Jorge, Carmen, Paulina)")
    text: str = Field(..., min_length=1, description="Texto a sintetizar")
    fx_type: Optional[str] = Field(default=None, description="Tipo de efecto opcional de Oddcast")
    fx_level: Optional[str] = Field(default=None, description="Nivel de efecto opcional de Oddcast")


def _check_api_key(header_key: Optional[str], query_key: Optional[str]) -> bool:
    """Si LZ_API_KEY está configurada, valida el acceso mediante header o query param."""
    if not API_KEY:
        return True
    provided = (header_key or query_key or "").strip()
    return provided == API_KEY


def split_text_chunks(text: str, max_chars: int = CHUNK_MAX_CHARS) -> list[str]:
    """
    Divide textos largos en fragmentos <= max_chars respetando oraciones y palabras.
    Permite sintetizar más de 600 caracteres sin cortar palabras a la mitad.
    """
    normalized = re.sub(r"\s+", " ", text).strip()
    if len(normalized) <= max_chars:
        return [normalized]

    # Dividir primero por límites de oración
    sentences = re.split(r"(?<=[.!?¡¿;:])\s+", normalized)
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        if len(sentence) <= max_chars:
            candidate = f"{current} {sentence}".strip() if current else sentence
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = sentence
        else:
            # Oración demasiado larga: dividir por palabras
            if current:
                chunks.append(current)
                current = ""
            words = sentence.split(" ")
            for word in words:
                if len(word) > max_chars:
                    if current:
                        chunks.append(current)
                        current = ""
                    for i in range(0, len(word), max_chars):
                        chunks.append(word[i : i + max_chars])
                else:
                    candidate = f"{current} {word}".strip() if current else word
                    if len(candidate) <= max_chars:
                        current = candidate
                    else:
                        chunks.append(current)
                        current = word

    if current:
        chunks.append(current)
    return chunks


def _strip_mp3_tags(mp3_bytes: bytes) -> bytes:
    """Elimina cabeceras ID3v2 y etiquetas finales ID3v1 para obtener un flujo MP3 limpio."""
    data = mp3_bytes
    if len(data) >= 10 and data[:3] == b"ID3":
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        header_end = 10 + size
        if header_end < len(data):
            data = data[header_end:]
    if len(data) >= 128 and data[-128:-125] == b"TAG":
        data = data[:-128]
    return data


async def _fetch_chunk_audio(
    client: httpx.AsyncClient,
    text: str,
    voice_config: dict,
    fx_type: Optional[str] = None,
    fx_level: Optional[str] = None,
) -> bytes:
    params = {
        "EID": voice_config["engine"],
        "LID": voice_config["lang"],
        "VID": voice_config["voice"],
        "TXT": text,
        "EXT": "mp3",
        "ACC": ODDCAST_ACCOUNT_ID,
        "HTTP_ERR": "0",
    }
    if fx_type:
        params["FX_TYPE"] = fx_type
    if fx_level:
        params["FX_LEVEL"] = fx_level

    response = await client.get(ODDCAST_TTS_URL, params=params)
    if response.status_code != 200:
        raise RuntimeError(f"Upstream TTS devolvió estado HTTP {response.status_code}")

    content_type = response.headers.get("content-type", "").lower()
    if "text/html" in content_type or len(response.content) < 128:
        raise RuntimeError("El proveedor TTS no devolvió un audio MP3 válido")

    return response.content


async def generate_tts_audio(
    text: str,
    voice_config: dict,
    fx_type: Optional[str] = None,
    fx_level: Optional[str] = None,
) -> bytes:
    """Genera audio MP3, soportando fragmentación automática para textos largos."""
    chunks = split_text_chunks(text, CHUNK_MAX_CHARS)

    if _http_client is not None:
        parts = [
            await _fetch_chunk_audio(_http_client, chunk, voice_config, fx_type, fx_level)
            for chunk in chunks
        ]
    else:
        async with _build_http_client() as temp_client:
            parts = [
                await _fetch_chunk_audio(temp_client, chunk, voice_config, fx_type, fx_level)
                for chunk in chunks
            ]

    cleaned_parts = [_strip_mp3_tags(part) for part in parts]
    if len(cleaned_parts) == 1:
        return cleaned_parts[0]
    return b"".join(cleaned_parts)


async def _handle_tts(
    voice: str,
    text: str,
    fx_type: Optional[str] = None,
    fx_level: Optional[str] = None,
):
    cleaned_text = (text or "").strip()
    if not voice or not cleaned_text:
        return JSONResponse(
            content={"success": False, "message": "Los parámetros 'voice' y 'text' son obligatorios."},
            status_code=400,
        )

    if len(cleaned_text) > MAX_TOTAL_CHARS:
        return JSONResponse(
            content={
                "success": False,
                "message": f"El texto supera el límite máximo de {MAX_TOTAL_CHARS} caracteres.",
            },
            status_code=400,
        )

    voice_config = resolve_voice(voice)
    if not voice_config:
        return JSONResponse(
            content={"success": False, "message": f"Voz '{voice}' no encontrada. Consulta /voices."},
            status_code=404,
        )

    try:
        audio_data = await generate_tts_audio(
            cleaned_text,
            voice_config,
            fx_type=fx_type,
            fx_level=fx_level,
        )
        safe_filename = re.sub(r"[^a-zA-Z0-9_-]", "_", voice_config["id"])
        return StreamingResponse(
            BytesIO(audio_data),
            media_type="audio/mpeg",
            headers={
                "Content-Disposition": f"inline; filename=lz_{safe_filename}.mp3",
                "Cache-Control": "public, max-age=86400",
                "X-Powered-By": f"{APP_NAME} ({APP_AUTHOR})",
            },
        )
    except httpx.TimeoutException:
        return JSONResponse(
            content={"success": False, "message": "Tiempo de espera agotado al conectar con el motor TTS."},
            status_code=504,
        )
    except Exception:
        return JSONResponse(
            content={"success": False, "message": "No se pudo generar el audio en este momento."},
            status_code=502,
        )


@app.get("/")
async def root():
    return {
        "success": True,
        "service": APP_NAME,
        "brand": APP_BRAND,
        "author": APP_AUTHOR,
        "version": APP_VERSION,
        "total_voices": len(FLAT_VOICES),
        "total_languages": len(VOICES_BY_LANG),
        "max_chars": MAX_TOTAL_CHARS,
        "endpoints": {
            "tts_get": "/tts?voice=Jorge&text=Hola%20mundo",
            "tts_post": "/api/tts",
            "voices": "/voices",
            "voices_ordered": "/voices_ordered",
            "health": "/health",
            "docs": "/docs",
        },
    }


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": APP_NAME,
        "brand": APP_BRAND,
        "voices_loaded": len(FLAT_VOICES),
    }


@app.get("/tts")
@app.get("/generate")
@app.get("/api/tts")
async def text_to_speech_get(
    voice: str = Query(default="", description="ID de la voz"),
    text: str = Query(default="", description="Texto a sintetizar"),
    fx_type: Optional[str] = Query(default=None, description="Efecto opcional"),
    fx_level: Optional[str] = Query(default=None, description="Nivel de efecto opcional"),
    api_key: Optional[str] = Query(default=None, description="API Key opcional si está activada"),
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    if not _check_api_key(x_api_key, api_key):
        return JSONResponse(content={"success": False, "message": "API Key inválida o ausente."}, status_code=401)
    return await _handle_tts(voice=voice, text=text, fx_type=fx_type, fx_level=fx_level)


@app.post("/tts")
@app.post("/generate")
@app.post("/api/tts")
async def text_to_speech_post(
    payload: TTSRequest,
    api_key: Optional[str] = Query(default=None),
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    if not _check_api_key(x_api_key, api_key):
        return JSONResponse(content={"success": False, "message": "API Key inválida o ausente."}, status_code=401)
    return await _handle_tts(
        voice=payload.voice,
        text=payload.text,
        fx_type=payload.fx_type,
        fx_level=payload.fx_level,
    )


def _filter_voices(
    voices: list[dict],
    engine: Optional[str] = None,
    search: Optional[str] = None,
) -> list[dict]:
    filtered = voices
    if engine:
        filtered = [v for v in filtered if v["engine"] == engine.strip()]
    if search:
        term = search.strip().lower()
        filtered = [
            v for v in filtered
            if term in v["id"].lower() or term in v["display"].lower()
        ]
    return filtered


@app.get("/voices")
@app.get("/api/voices")
async def list_voices(
    lang: Optional[str] = Query(default=None, description="Filtrar por código de idioma (ej. es, en)"),
    engine: Optional[str] = Query(default=None, description="Filtrar por motor (ej. 2=Loquendo, 4=Vocalizer)"),
    search: Optional[str] = Query(default=None, description="Buscar voz por nombre"),
):
    """Lista las 246 voces con prioridad Spanish y English, con filtros opcionales."""
    priority_codes = ["es", "en"]
    other_codes = sorted(
        [c for c in VOICES_BY_LANG.keys() if c not in priority_codes],
        key=lambda c: LANG_NAMES.get(c, c).lower(),
    )
    ordered_codes = priority_codes + other_codes

    if lang:
        lang_lower = lang.strip().lower()
        ordered_codes = [c for c in ordered_codes if c == lang_lower]

    result = OrderedDict()
    total_count = 0

    for code in ordered_codes:
        matched = _filter_voices(VOICES_BY_LANG[code], engine=engine, search=search)
        if not matched:
            continue
        lang_name = LANG_NAMES.get(code, code.upper())
        result[lang_name] = [
            {
                "id": v["id"],
                "name": v["display"],
                "engine": v["engine"],
                "engine_name": ENGINE_NAMES.get(v["engine"], "Unknown"),
            }
            for v in matched
        ]
        total_count += len(matched)

    return JSONResponse(
        content={
            "success": True,
            "service": APP_NAME,
            "total_voices": total_count,
            "total_languages": len(result),
            "engines": ENGINE_NAMES,
            "languages": result,
        },
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/voices_ordered")
@app.get("/api/voices_ordered")
async def get_voices_ordered(
    lang: Optional[str] = Query(default=None),
    engine: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
):
    priority_codes = ["es", "en"]
    other_codes = sorted(
        [c for c in VOICES_BY_LANG.keys() if c not in priority_codes],
        key=lambda c: LANG_NAMES.get(c, c).lower(),
    )
    ordered_codes = priority_codes + other_codes

    if lang:
        lang_lower = lang.strip().lower()
        ordered_codes = [c for c in ordered_codes if c == lang_lower]

    ordered_languages_list = []
    total_count = 0

    for code in ordered_codes:
        matched = _filter_voices(VOICES_BY_LANG[code], engine=engine, search=search)
        if not matched:
            continue
        ordered_languages_list.append({
            "code": code,
            "name": LANG_NAMES.get(code, code.upper()),
            "voices": [
                {
                    "id": v["id"],
                    "name": v["display"],
                    "engine": v["engine"],
                    "engine_name": ENGINE_NAMES.get(v["engine"], "Unknown"),
                }
                for v in matched
            ],
        })
        total_count += len(matched)

    return JSONResponse(
        content={
            "success": True,
            "service": APP_NAME,
            "total_voices": total_count,
            "total_languages": len(ordered_languages_list),
            "languages": ordered_languages_list,
        },
        headers={"Cache-Control": "public, max-age=3600"},
    )


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
