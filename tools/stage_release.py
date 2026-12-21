"""Create the generated release tree from repository source assets."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path


def stage_release(root: Path) -> Path:
    root = root.resolve()
    release = root / "release"
    portable = release / "portable"
    release_sounds = release / "sounds"
    portable_sounds = portable / "sounds"
    release_docs = release / "docs"
    portable_docs = portable / "docs"

    executable = root / "dist" / "VaristorPro.exe"
    if not executable.is_file() and (root / "dist" / "U1mATester.exe").is_file():
        executable = root / "dist" / "U1mATester.exe"
    required = (
        executable,
        root / "version.json",
        root / "docs" / "使用说明.md",
        root / "docs" / "release" / "README.md",
        root / "docs" / "release" / "ACCEPTANCE.md",
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing release input: " + ", ".join(missing))

    for directory in (release, portable, release_sounds, portable_sounds, release_docs, portable_docs, release / "output"):
        directory.mkdir(parents=True, exist_ok=True)

    shutil.copy2(executable, release / executable.name)
    shutil.copy2(executable, portable / executable.name)
    shutil.copy2(root / "version.json", release / "version.json")
    shutil.copy2(root / "version.json", portable / "version.json")

    for sound in sorted((root / "sounds").glob("*.wav")):
        shutil.copy2(sound, release_sounds / sound.name)
        shutil.copy2(sound, portable_sounds / sound.name)

    manual = root / "docs" / "使用说明.md"
    shutil.copy2(manual, release_docs / manual.name)
    shutil.copy2(manual, portable_docs / manual.name)
    shutil.copy2(root / "docs" / "release" / "README.md", release / "README.md")
    shutil.copy2(root / "docs" / "release" / "ACCEPTANCE.md", release / "ACCEPTANCE.md")
    (portable / "portable.flag").write_text("\n", encoding="ascii")
    return release


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    release = stage_release(args.root)
    print(f"Release staged: {release}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
