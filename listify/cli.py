"""
Listify command-line interface.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

import typer

from .logging_conf import set_correlation_id
from .models.listing import Listing
from .services.ai import generate_description
from .utils.io import load_listing

app = typer.Typer(help="Generate AI descriptions and validate listing data.")


@app.command("new")
def new_listing(from_path: Path = typer.Option(..., "--from", help="Path to listing YAML/JSON")) -> None:
    """
    Create a validated listing JSON from an input file.
    """
    set_correlation_id()
    try:
        listing = load_listing(from_path)
        typer.echo(json.dumps(listing.model_dump(), indent=2))
    except Exception as exc:  # pragma: no cover - CLI safety
        typer.secho(f"Error: {exc}", err=True, fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc


@app.command()
def validate(in_path: Path = typer.Option(..., "--in", help="Listing YAML/JSON file")) -> None:
    set_correlation_id()
    try:
        listing = load_listing(in_path)
        typer.echo("Listing validation succeeded.")
    except Exception as exc:
        typer.secho(f"Validation failed: {exc}", err=True, fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc


@app.command()
def describe(
    title: str = typer.Option(..., "--title", help="Title to guide the description"),
    image: Optional[Path] = typer.Option(None, "--image", help="Path to a local image file"),
    image_url: Optional[str] = typer.Option(None, "--image-url", help="URL to an image"),
    brand: Optional[str] = typer.Option(None, "--brand", help="Brand name (optional)"),
    condition: Optional[str] = typer.Option(None, "--condition", help="Condition (optional)"),
    material: Optional[str] = typer.Option(None, "--material", help="Material (optional)"),
    tags: List[str] = typer.Option([], "--tag", "-t", help="Repeatable tag values"),
) -> None:
    """
    Generate a description using ChatGPT. Provide either a local image or an image URL.
    """
    set_correlation_id()
    if not image and not image_url:
        typer.secho("Provide either --image or --image-url", err=True, fg=typer.colors.RED)
        raise typer.Exit(code=1)

    image_bytes = None
    if image:
        if not image.exists():
            typer.secho(f"Image not found: {image}", err=True, fg=typer.colors.RED)
            raise typer.Exit(code=1)
        image_bytes = image.read_bytes()

    try:
        text = generate_description(
            title=title,
            brand=brand,
            condition=condition,
            material=material,
            tags=tags,
            image_bytes=image_bytes,
            image_url=image_url,
        )
        typer.echo(text)
    except Exception as exc:
        typer.secho(f"Description generation failed: {exc}", err=True, fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":  # pragma: no cover
    app()
