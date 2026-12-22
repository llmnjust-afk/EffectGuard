"""Read fixed experiment inputs from a local Git clone or an exported snapshot."""

import io
import os
import subprocess
import tarfile
from pathlib import Path

SNAPSHOT = "bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e"


def inputs(folder: str, names: list[str]) -> dict[str, bytes]:
    """Read only the named data files. Never check out or execute archived code."""
    for part in (folder, *names):
        if Path(part).is_absolute() or ".." in Path(part).parts or part.startswith("-"):
            raise ValueError(f"Unexpected input path: {part}")
    if not names:
        return {}

    source = os.environ.get("EFFECTGUARD_DATA_ROOT")
    if source:
        base = (Path(source) / folder).resolve()
        result = {}
        for name in names:
            path = base / name
            if not path.resolve().is_relative_to(base) or path.is_symlink():
                raise ValueError(f"Unexpected data file: {name}")
            result[name] = path.read_bytes()
        return result

    root = Path(__file__).resolve().parents[2]
    try:
        raw = subprocess.check_output(
            ["git", "archive", "--format=tar", f"{SNAPSHOT}:{folder}", "--", *names],
            cwd=root, stderr=subprocess.PIPE,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1",
                 "GIT_TERMINAL_PROMPT": "0"},
        )
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise FileNotFoundError(
            f"Missing local data snapshot {SNAPSHOT}. Use a full Git clone or set "
            "EFFECTGUARD_DATA_ROOT to the root of the extracted snapshot. See README.md."
        ) from exc
    result = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for name in names:
            item = archive.getmember(name)
            if not item.isfile():
                raise ValueError(f"Expected a regular file: {name}")
            with archive.extractfile(item) as stream:
                result[name] = stream.read()
    return result
