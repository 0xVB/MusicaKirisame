# Utility for classifying files
from pathlib import Path
from metadata import isProcessed, isProcessedBy

# File extensions supported by metadata.py
MUSIC_EXTENSIONS = {
    ".mp3",
    ".flac",
    ".m4a",
    ".mp4"
}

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