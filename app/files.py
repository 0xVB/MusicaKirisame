# Utility for classifying files
import re
from pathlib import Path
from metadata import isProcessed, isProcessedBy

# File extensions supported by metadata.py
MUSIC_EXTENSIONS = {
    ".mp3",
    ".flac",
    ".m4a",
    ".mp4"
}


def sanitizeFilename(value: str, fallback: str = "Untitled") -> str:
    try:
        name = str(value or "").strip()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
        name = re.sub(r"[.\s]+$", "", name)
        name = name.strip()
        if not name or name.casefold() in {
            "con", "prn", "aux", "nul",
            *(f"com{i}" for i in range(1, 10)),
            *(f"lpt{i}" for i in range(1, 10)),
        }:
            name = fallback
        return name[:255]
    except Exception:
        return fallback


def renameAudioToTitle(filepath: str, title: str) -> str:
    try:
        source = Path(filepath).expanduser()
        cleaned_title = sanitizeFilename(title)
        if not source.is_file():
            raise FileNotFoundError(f"File not found: {source}")

        destination = source.with_name(f"{cleaned_title}{source.suffix.lower()}")
        if destination.resolve() == source.resolve():
            return str(source)

        candidate = destination
        suffix = 2
        while candidate.exists():
            candidate = source.with_name(
                f"{cleaned_title}_{suffix}{source.suffix.lower()}"
            )
            suffix += 1
        source.rename(candidate)
        return str(candidate.resolve())
    except Exception as error:
        raise RuntimeError(
            f"Could not rename the file using the title: {error}"
        ) from error

# Works for only files supported, not all music files
def isMusicFile(fileName: str) -> bool:
    filePath = Path(fileName)

    return (
        filePath.is_file()
        and filePath.suffix.lower() in MUSIC_EXTENSIONS
    )

def isValidFile(filepath: str, includeMarked: bool, processedFilter: str = "any"):
    if not isMusicFile(filepath):
        return False
    if (includeMarked):
        return True
    if processedFilter == "current":
        return not isProcessedBy(filepath)
    if processedFilter == "none":
        return True
    if processedFilter != "any":
        raise ValueError(f"Unsupported processed-file filter: {processedFilter}")
    return not isProcessed(filepath)

def getMusicFiles(
    folderPath: str,
    recursive: bool = False,
    includeMarked: bool = False,
    processedFilter: str = "any",
):
    path = Path(folderPath)

    # If the provided path is a file, return it
    if path.is_file():
        return [str(path)] if isMusicFile(path) else []

    # Return an empty list if the path doesn't exist
    if not path.is_dir():
        return []

    # Choose whether to search recursively
    searchPattern = "**/*" if recursive else "*"

    return [
        str(file)
        for file in path.glob(searchPattern)
        if isValidFile(str(file), includeMarked, processedFilter)
    ]