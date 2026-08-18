import pytest

from app.providers import YouTubeAdapter


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtu.be/dQw4w9WgXcQ",
])
def test_youtube_canonicalizes(url):
    media = YouTubeAdapter().parse_url(url)
    assert media.external_id == "dQw4w9WgXcQ"
    assert media.canonical_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_youtube_ignores_radio_context_and_tracking_parameters():
    media = YouTubeAdapter().parse_url(
        "https://www.youtube.com/watch?v=VJk2etK8I1w&list=RDVJk2etK8I1w&start_radio=1"
    )
    assert media.external_id == "VJk2etK8I1w"
    assert media.canonical_url == "https://www.youtube.com/watch?v=VJk2etK8I1w"


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/playlist?list=abc",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&foo=bar",
    "https://www.youtube.com/live/dQw4w9WgXcQ",
    "https://example.com/watch?v=dQw4w9WgXcQ",
    "https://youtu.be/not-valid",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ#fragment",
])
def test_youtube_rejects_unsafe_urls(url):
    with pytest.raises(ValueError):
        YouTubeAdapter().parse_url(url)
