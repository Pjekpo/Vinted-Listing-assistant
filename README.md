# listify

Image-first helper that uses ChatGPT to generate concise, policy-safe product descriptions from your photos. Includes a lightweight CLI and FastAPI endpoint for uploads and text generation, plus optional listing validation utilities.

## Features
- AI description generation with optional brand/material/condition/tags context.
- Works with either an uploaded image or remote image URL.
- CLI command for quick one-off descriptions.
- FastAPI endpoint with a simple browser UI for uploads.
- Media handling with deduplication, max-dimension enforcement, EXIF stripping, and safer filename handling.
- Optional `Listing` schema validation if you still need structured listing data.

## Installation
```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -e ".[dev]"
```

## Configuration
Copy `.env.example` to `.env` and fill in the values you need:

```dotenv
LISTIFY_MEDIA_DIR=./media
DEFAULT_CURRENCY=USD
LOG_LEVEL=INFO

OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini

LISTIFY_ALLOWED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000
LISTIFY_ALLOWED_HOSTS=127.0.0.1,localhost
LISTIFY_API_TOKEN=
LISTIFY_ENABLE_DOCS=false
```

Important defaults:
- If `OPENAI_API_KEY` is missing, description generation falls back to deterministic stub text.
- Remote access is denied unless `LISTIFY_API_TOKEN` is configured.
- CORS and trusted hosts default to localhost only.
- Upload size, upload count, and per-IP rate limits are enforced.

## Usage
- Generate a description from a local image:
  `listify describe --title "Black puffer jacket" --image ./jacket.jpg --brand Uniqlo --condition excellent --tag winter --tag insulated`
- Generate using an image URL:
  `listify describe --title "Vintage denim" --image-url https://example.com/denim.jpg`
- Validate an existing listing file:
  `listify validate --in examples/example_listing.yaml`
- Create validated JSON from YAML:
  `listify new --from examples/example_listing.yaml`

Commands exit non-zero on validation or API errors.

## Web API
Run the FastAPI wrapper for uploads and AI description generation:

```bash
uvicorn listify.webapp.app:app --reload
```

Endpoints:
- `GET /` serves the browser UI.
- `GET /health` returns a health payload.
- `POST /upload` stores validated image uploads in `LISTIFY_MEDIA_DIR`.
- `POST /generate-description` accepts a single image upload or an `image_url` and returns generated listing text.

Production notes:
- Set `LISTIFY_API_TOKEN` before exposing the app off localhost.
- Only add explicit public origins to `LISTIFY_ALLOWED_ORIGINS`.
- Keep `LISTIFY_ENABLE_DOCS=false` unless the environment is trusted.

## Testing
```bash
python -m pytest
```

## Security and TOS
- Respect each platform's Terms of Service; avoid scraping or automation that mimics user login.
- Secrets belong in `.env` or a real secret manager, not in source control.
- Rotate any API key that has ever been stored in the project tree.

## Examples
- `examples/example_listing.yaml`: Example listing payload if you want to keep structured data around.

## API tests

Postman collection and Newman runner in [`postman/`](postman/README.md), run by GitHub Actions on every push and pull request.
