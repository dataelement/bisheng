import pytest

from bisheng.knowledge.domain.upload_file_size import get_file_extension, is_media_filename


@pytest.mark.parametrize(
    ("filename", "expected_extension", "expected_media"),
    [
        ("song.MP3", "mp3", True),
        ("mp4", "", False),
        (None, "", False),
        ("clip.final.mp4", "mp4", True),
        ("clip.mp4.txt", "txt", False),
    ],
)
def test_upload_filename(filename, expected_extension, expected_media):
    assert get_file_extension(filename) == expected_extension
    assert is_media_filename(filename) is expected_media
