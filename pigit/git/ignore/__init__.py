from __future__ import annotations

from functools import lru_cache
from shutil import get_terminal_size
from pathlib import Path

__all__ = ("get_ignore_source", "create_gitignore")


@lru_cache(maxsize=1)
def _ignore_template() -> dict[str, str]:
    """Load the static gitignore template dict on first use.

    The template is a ~43KB / 2811-line source module that most ``pigit`` / ``g``
    commands never read, so it must not be imported when this package is.
    """
    from .template import IGNORE_TEMPLATE

    return IGNORE_TEMPLATE


def get_ignore_source(t: str) -> str | None:
    """Get gitignore source follow type."""

    return _ignore_template().get(t)


def create_gitignore(
    t: str,
    file_name: str = ".gitignore",
    dir_path: str | None = None,
    writing: bool = True,
) -> tuple[int, str]:
    """Try to create a gitignore file.

    Args:
        t (str): project type.
        file_name (str, optional): file name. Defaults to ".gitignore".
        dir_path (Optional[str], optional): dir path. Defaults to None.
        writing (bool, optional): whether writing. Defaults to True.

    Returns:
        tuple[int, str]: (code, message)
            code:
                0: successful
                1: don't write
                2: not supported
    """

    template = _ignore_template()
    source = template.get(t.lower())
    path = Path(dir_path or ".").joinpath(file_name)

    if source is None:

        return 2, (
            f"Unsupported type: {t}\n"
            f'Supported type: [{" ".join(template)}]. Case insensitive.'
        )

    if not (writing and path.parent.is_dir()):
        width, _ = get_terminal_size()
        return 1, "{sep}{source}{sep}".format(sep="=" * width, source=source)

    with path.open(mode="w+") as f:
        f.write(source)

    return 0, f"Write gitignore file successful. Path: {path}"
