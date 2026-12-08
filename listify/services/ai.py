"""
AI description generation helpers.
"""
from __future__ import annotations

import base64
import os
from io import BytesIO
from pathlib import Path
from typing import Iterable

from dotenv import load_dotenv
from PIL import Image

from openai import OpenAI

DEFAULT_MODEL = "gpt-4o-mini"
SYSTEM_PROMPT = (
    "You create accurate, copy-paste-ready Vinted listing details from product photos. "
    "Stay factual, concise, and label unknown values as Unknown."
)


def _build_prompt(
    title: str,
    brand: str | None,
    condition: str | None,
    material: str | None,
    tags: Iterable[str] | None,
) -> str:
    title_hint = title.strip() if title.strip() else "No filename/title hint provided"
    lines = [
        "Analyze the uploaded product image for a Vinted listing.",
        "Base every detail on visible evidence in the photo and the user hints below.",
        "If a detail is not clearly visible, write Unknown.",
        "Do not invent brand, size, material, authenticity, measurements, or defects.",
        "Return plain text only in the exact format below.",
        f"Filename/title hint: {title_hint}",
    ]
    if brand:
        lines.append(f"User-supplied brand hint: {brand}")
    if condition:
        lines.append(f"User-supplied condition hint: {condition}")
    if material:
        lines.append(f"User-supplied material hint: {material}")
    if tags:
        lines.append(f"User-supplied tags: {', '.join(tags)}")
    lines.extend(
        [
            "Format:",
            "Title: <short Vinted-ready title, max 60 characters>",
            "Category: <best-fit category>",
            "Item type: <specific garment or item type>",
            "Brand: <brand or Unknown>",
            "Colour: <main visible colours>",
            "Condition: <visible condition only>",
            "Material: <material or Unknown>",
            "Printed text/logo: <visible text, logo, or Unknown>",
            "Visible details: <cut, graphics, closures, pattern, front/back views, standout details>",
            "Flaws visible: <visible wear or None visible>",
            "Keywords: <comma-separated search terms>",
            "Description: <2-4 short sentences, factual, easy to paste into Vinted>",
        ]
    )
    return "\n".join(lines)


def _get_model() -> str:
    load_dotenv(dotenv_path=Path(".env"))
    return os.getenv("OPENAI_MODEL", DEFAULT_MODEL)


def _build_image_data_url(image_bytes: bytes) -> str:
    mime = "image/jpeg"
    try:
        img = Image.open(BytesIO(image_bytes))
        if img.format:
            mime = f"image/{img.format.lower()}"
    except Exception:
        pass
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def _generate_with_responses(
    client: OpenAI,
    model: str,
    prompt: str,
    image_bytes: bytes | None,
    image_url: str | None,
) -> str:
    content: list[dict] = [{"type": "input_text", "text": prompt}]
    if image_bytes:
        content.append({"type": "input_image", "image_url": _build_image_data_url(image_bytes)})
    elif image_url:
        content.append({"type": "input_image", "image_url": image_url})

    request_args: dict = {
        "model": model,
        "instructions": SYSTEM_PROMPT,
        "input": [{"role": "user", "content": content}],
        "max_output_tokens": 500,
    }
    if model.startswith("gpt-5") or model.startswith("o"):
        request_args["reasoning"] = {"effort": "minimal"}
    if model.startswith("gpt-5"):
        # Verbosity is a GPT-5 setting; older models such as gpt-4o-mini reject "low".
        request_args["text"] = {"verbosity": "low"}

    response = client.responses.create(**request_args)
    text = response.output_text.strip()
    if text:
        return text

    incomplete_reason = None
    if getattr(response, "incomplete_details", None):
        incomplete_reason = response.incomplete_details.reason
    if incomplete_reason:
        raise RuntimeError(f"OpenAI returned no visible text (reason: {incomplete_reason}).")
    raise RuntimeError("OpenAI returned no visible text.")


def _generate_with_chat_completions(
    client: OpenAI,
    model: str,
    prompt: str,
    image_bytes: bytes | None,
    image_url: str | None,
) -> str:
    content: list[dict] = [{"type": "text", "text": prompt}]
    if image_bytes:
        content.append({"type": "image_url", "image_url": {"url": _build_image_data_url(image_bytes)}})
    elif image_url:
        content.append({"type": "image_url", "image_url": {"url": image_url}})

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
        max_completion_tokens=500,
    )
    message_content = response.choices[0].message.content
    if isinstance(message_content, str) and message_content.strip():
        return message_content
    if hasattr(message_content, "text"):
        text_val = getattr(message_content, "text", "")
        if text_val:
            return text_val
    if isinstance(message_content, list):
        text_parts: list[str] = []
        for item in message_content:
            if isinstance(item, str):
                text_parts.append(item)
            elif isinstance(item, dict):
                maybe_text = item.get("text")
                if maybe_text:
                    text_parts.append(maybe_text)
            elif hasattr(item, "text"):
                maybe_text = getattr(item, "text", "")
                if maybe_text:
                    text_parts.append(maybe_text)
        combined = "\n".join(part for part in text_parts if part).strip()
        if combined:
            return combined
    raise RuntimeError("OpenAI returned no visible text.")


def generate_description(
    title: str,
    brand: str | None = None,
    condition: str | None = None,
    material: str | None = None,
    tags: Iterable[str] | None = None,
    image_bytes: bytes | None = None,
    image_url: str | None = None,
) -> str:
    """
    Generate a description via OpenAI if API key is present, else fall back to a stub.
    """
    load_dotenv(dotenv_path=Path(".env"))
    api_key = os.getenv("OPENAI_API_KEY")
    prompt = _build_prompt(title, brand, condition, material, tags)
    if not api_key:
        return generate_description_stub(title, brand, condition, material, tags)

    # Keep the client timeout below the Lambda timeout so failures are reported
    # cleanly instead of the function being killed mid-request.
    client = OpenAI(
        api_key=api_key,
        timeout=float(os.getenv("OPENAI_TIMEOUT_SECONDS", "25")),
        max_retries=int(os.getenv("OPENAI_MAX_RETRIES", "1")),
    )
    model = _get_model()
    if hasattr(client, "responses"):
        return _generate_with_responses(client, model, prompt, image_bytes, image_url)
    return _generate_with_chat_completions(client, model, prompt, image_bytes, image_url)


def generate_description_stub(
    title: str,
    brand: str | None = None,
    condition: str | None = None,
    material: str | None = None,
    tags: Iterable[str] | None = None,
) -> str:
    """
    Deterministic fallback when API-based image analysis is unavailable.
    """
    keyword_text = ", ".join(tags) if tags else "Unknown"
    title_text = title.strip() if title.strip() else "Listing item"
    return "\n".join(
        [
            f"Title: {title_text}",
            "Category: Unknown",
            "Item type: Unknown",
            f"Brand: {brand or 'Unknown'}",
            "Colour: Unknown",
            f"Condition: {condition or 'Unknown'}",
            f"Material: {material or 'Unknown'}",
            "Printed text/logo: Unknown",
            "Visible details: AI image analysis is unavailable, so review the photo manually.",
            "Flaws visible: Unknown",
            f"Keywords: {keyword_text}",
            "Description: Add a short factual description based only on what is clearly visible in the image.",
        ]
    )
