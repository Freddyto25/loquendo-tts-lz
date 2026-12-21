# Loquendo TTS LZ

API de síntesis de voz (Text-to-Speech) construida con **FastAPI**, con **246 voces únicas** en **33 idiomas** (incluyendo motores Loquendo, Nuance Vocalizer, AT&T, NeoSpeech y voces neuronales).

- **Autor:** Freddy Lazo
- **Marca / Identificador:** `LZ`
- **Versión:** `2.0.0`

## Endpoints principales

- `GET /` — Información del servicio y rutas disponibles.
- `GET /health` — Verificación de estado del servidor.
- `GET /docs` — Documentación interactiva Swagger UI.
- `GET /voices` (o `/api/voices`) — Lista las 246 voces agrupadas por idioma. Soporta filtros:
  - `?lang=es` (código ISO del idioma)
  - `?engine=2` (`2` = Loquendo, `4` = Nuance Vocalizer, `7` = Oddcast Neural)
  - `?search=jorge` (búsqueda por nombre)
- `GET /voices_ordered` (o `/api/voices_ordered`) — Lista las voces como arreglo ordenado (soporta los mismos filtros).
- `GET /tts?voice=Jorge&text=Hola%20mundo` (alias: `/generate`, `/api/tts`) — Devuelve audio MP3 en streaming.
- `POST /api/tts` — Sintetiza texto mediante JSON (ideal para textos largos de hasta 3000 caracteres):
  ```json
  {
    "voice": "Jorge",
    "text": "Hola, bienvenidos a Loquendo TTS LZ de Freddy Lazo."
  }
  ```

## Ejecución local

```bash
pip install -r requirements.txt
python main.py
```

El servidor quedará disponible en `http://localhost:8000` (y documentación en `http://localhost:8000/docs`).

## Despliegue en Vercel

1. Sube este proyecto a tu propio repositorio en GitHub (por ejemplo `loquendo-tts-lz`).
2. En [Vercel](https://vercel.com), haz clic en **Add New Project** e importa tu repositorio.
3. (Opcional) Configura variables de entorno basadas en `.env.example` (como `LZ_API_KEY` si quieres restringir el uso privado).
4. Haz clic en **Deploy** y obtendrás tu URL propia (por ejemplo `https://loquendo-tts-lz.vercel.app`).
