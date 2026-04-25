from typer.testing import CliRunner

from listify import cli

runner = CliRunner()


def test_cli_validate_example():
    result = runner.invoke(cli.app, ["validate", "--in", "examples/example_listing.yaml"])
    assert result.exit_code == 0, result.output


def test_cli_describe_with_image_url():
    original_generate_description = cli.generate_description
    cli.generate_description = lambda **kwargs: f"Title: {kwargs['title']}"
    try:
        result = runner.invoke(
            cli.app,
            [
                "describe",
                "--title",
                "Sample title",
                "--image-url",
                "https://example.com/image.jpg",
                "--brand",
                "TestBrand",
                "--tag",
                "one",
                "--tag",
                "two",
            ],
        )
    finally:
        cli.generate_description = original_generate_description
    assert result.exit_code == 0, result.output
    assert "Sample title" in result.output
