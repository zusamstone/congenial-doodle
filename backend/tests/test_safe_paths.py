from pathlib import Path

import pytest

from hub.downloads import DownloadError, safe_target
from utils.safe_paths import inside


@pytest.mark.parametrize(
    "path",
    [
        "", ".", "..", "a/../../b", "/etc/passwd", "//server/share/x.gguf",
        "\\\\server\\share\\x.gguf", "C:/x.gguf", "C:x.gguf", "a/b.gguf:hidden", "a\\..\\..\\b",
    ],
)
def test_refuses_paths_outside_without_looking_at_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    def touched(*_: object) -> Path:
        raise AssertionError("On Windows, this could sign in to a server")

    monkeypatch.setattr(Path, "resolve", touched)
    assert inside(tmp_path, path) is None


def test_allows_paths_inside(tmp_path: Path) -> None:
    assert inside(tmp_path, "a/b c.gguf") == tmp_path.resolve() / "a" / "b c.gguf"


@pytest.mark.parametrize("name", ["\\\\server\\share\\x.gguf", "/x.gguf", "../../x.gguf"])
def test_downloads_stay_in_the_models_folder(tmp_path: Path, name: str) -> None:
    with pytest.raises(DownloadError):
        safe_target(tmp_path, "acme/model", name)
