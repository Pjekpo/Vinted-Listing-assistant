from types import SimpleNamespace

import pytest

from listify.services.ai import _build_prompt, _generate_with_responses, generate_description_stub


def test_build_prompt_targets_vinted_listing_details():
    prompt = _build_prompt(
        "black tee",
        brand="Wolf Collective",
        condition="very good",
        material=None,
        tags=["graphic", "streetwear"],
    )

    assert "Vinted" in prompt
    assert "Filename/title hint: black tee" in prompt
    assert "Printed text/logo:" in prompt
    assert "Description:" in prompt
    assert "graphic, streetwear" in prompt


def test_description_stub_is_copy_paste_ready():
    output = generate_description_stub(
        "black tee",
        brand="Unknown",
        condition="Unknown",
        material=None,
        tags=["graphic"],
    )

    assert "Title: black tee" in output
    assert "Category: Unknown" in output
    assert "Visible details: AI image analysis is unavailable" in output
    assert "Keywords: graphic" in output
    assert "Description:" in output


def test_generate_with_responses_returns_output_text():
    response = SimpleNamespace(output_text="Title: Black tee", incomplete_details=None)
    client = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **kwargs: response),
    )

    output = _generate_with_responses(
        client=client,
        model="gpt-5-nano",
        prompt="prompt",
        image_bytes=None,
        image_url="https://example.com/image.jpg",
    )

    assert output == "Title: Black tee"


@pytest.mark.parametrize(
    ("model", "expects_verbosity"),
    [("gpt-4o-mini", False), ("gpt-4o", False), ("gpt-5-mini", True)],
)
def test_verbosity_is_only_sent_to_gpt5_models(model, expects_verbosity):
    sent = {}
    response = SimpleNamespace(output_text="Title: Black tee", incomplete_details=None)

    def create(**kwargs):
        sent.update(kwargs)
        return response

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    _generate_with_responses(client=client, model=model, prompt="prompt", image_bytes=None, image_url="https://example.com/a.jpg")

    assert ("text" in sent) is expects_verbosity


def test_generate_with_responses_raises_on_empty_output():
    response = SimpleNamespace(
        output_text="",
        incomplete_details=SimpleNamespace(reason="max_output_tokens"),
    )
    client = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **kwargs: response),
    )

    with pytest.raises(RuntimeError, match="max_output_tokens"):
        _generate_with_responses(
            client=client,
            model="gpt-5-nano",
            prompt="prompt",
            image_bytes=None,
            image_url="https://example.com/image.jpg",
        )
