# Assigns the metadata to the music file
import requests

from io import BytesIO
from pathlib import Path

from PIL import Image

from mutagen import File, MutagenError
from mutagen.mp3 import MP3
from mutagen.id3 import APIC, ID3
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.id3 import TXXX

from queue import Queue
from threading import Thread

from search import searchYoutubeMusic

PROCESSED_TAG = "MUSICA_PROCESSED_VERSION"
DOWNLOADED_TAG = "MUSICA_DOWNLOADED_VERSION"
MUSICA_CURRENT_VERSION = "1.0.0"

# Shared queue containing files and their search results
metadataQueue = Queue()

def cropCoverArt(
	image: Image.Image,
	centerX: float | None = None,
	centerY: float | None = None,
	cropSize: float | None = None
) -> Image.Image:

	# Apply default values
	centerX = 0.5 if centerX is None else centerX
	centerY = 0.5 if centerY is None else centerY
	cropSize = 1.0 if cropSize is None else cropSize

	# Validate parameters
	if not 0.0 <= centerX <= 1.0:
		raise ValueError("centerX must be between 0.0 and 1.0")

	if not 0.0 <= centerY <= 1.0:
		raise ValueError("centerY must be between 0.0 and 1.0")

	if not 0.0 < cropSize <= 1.0:
		raise ValueError("cropSize must be greater than 0 and at most 1")

	width, height = image.size

	# Base crop dimensions on the shortest image dimension
	minDimension = min(width, height)
	side = max(1, round(minDimension * cropSize))

	# Determine the requested crop center
	x = centerX * width
	y = centerY * height

	# Calculate crop boundaries
	left = round(x - side / 2)
	top = round(y - side / 2)

	# Keep the crop entirely inside the image
	left = max(0, min(left, width - side))
	top = max(0, min(top, height - side))

	right = left + side
	bottom = top + side

	return image.crop((left, top, right, bottom))

def writeMetadata(
	filepath: str,
	metadata: dict,
	crop: dict | None = None,
	coverImage: Image.Image | None = None,
):
	filepath = Path(filepath)

	if not filepath.exists():
		print(f"File not found: {filepath}")
		return False

	# Extract metadata
	title = metadata.get("Title")
	artists = metadata.get("Artists")
	album = metadata.get("Album")
	coverArt = metadata.get("CoverArt")

	# Open audio file
	audio = File(filepath, easy=True)

	if audio is None:
		print(f"Unsupported audio format: {filepath}")
		return False

	# Write text metadata
	if title and title != "Unknown":
		audio["title"] = [title]

	if artists and artists != "Unknown":
		audio["artist"] = [artists]

	if album and album != "Unknown":
		audio["album"] = [album]

	audio.save()

	# Embed cover artwork
	if not coverArt and coverImage is None:
		print("No cover artwork provided.")
		return True

	try:
		if coverImage is None:
			response = requests.get(coverArt, timeout=20)
			response.raise_for_status()
			image = Image.open(BytesIO(response.content))
		else:
			image = coverImage.copy()

		# Crop artwork to a square
		image = cropCoverArt(
			image,
			centerX=(crop or {}).get("centerX"),
			centerY=(crop or {}).get("centerY"),
			cropSize=(crop or {}).get("cropSize")
		)
		# Convert to JPEG-compatible RGB
		image = image.convert("RGB")

		imageBuffer = BytesIO()
		image.save(imageBuffer, format="JPEG", quality=95)

		imageData = imageBuffer.getvalue()

	except Exception as e:
		print(f"Could not download/process artwork: {e}")
		return False

	# Embed artwork according to file format
	extension = filepath.suffix.lower()

	try:
		if extension == ".mp3":
			audio = MP3(filepath, ID3=ID3)

			if audio.tags is None:
				audio.add_tags()

			# Remove existing cover artwork
			audio.tags.delall("APIC")

			# Add new cover artwork
			audio.tags.add(
				APIC(
					encoding=3,
					mime="image/jpeg",
					type=3,
					desc="Cover",
					data=imageData
				)
			)

			# Save using ID3v2.3 for broader player compatibility
			audio.save(v2_version=3)

			# Verify that the artwork was actually written
			check = MP3(filepath)
			covers = check.tags.getall("APIC") if check.tags else []

			print(f"Embedded artwork frames: {len(covers)}")
		elif extension == ".flac":
			audio = FLAC(filepath)
			picture = Picture()
			picture.data = imageData
			picture.type = 3
			picture.mime = "image/jpeg"
			picture.desc = "Cover"

			audio.clear_pictures()
			audio.add_picture(picture)
			audio.save()

		elif extension in (".m4a", ".mp4"):
			audio = MP4(filepath)
			audio["covr"] = [
				MP4Cover(
					imageData,
					imageformat=MP4Cover.FORMAT_JPEG
				)
			]
			audio.save()

		else:
			print(f"Artwork embedding not implemented for {extension}")
			return True

	except Exception as e:
		print(f"Could not embed artwork: {e}")
		return False

	print(f"Successfully tagged: {filepath.name}")
	return True

def readMetadata(filepath: str) -> dict:
	audio = File(filepath, easy=True)
	if audio is None:
		return {}
	return {
		field: ", ".join(str(value) for value in audio.get(tag, []))
		for field, tag in (
			("Title", "title"),
			("Artists", "artist"),
			("Album", "album"),
		)
	}

def readCoverArt(filepath: str) -> Image.Image | None:
	try:
		audio = File(filepath, easy=False)
	except (MutagenError, OSError):
		return None
	if audio is None:
		return None

	image_data = None
	if filepath.lower().endswith(".mp3") and audio.tags:
		covers = audio.tags.getall("APIC")
		image_data = covers[0].data if covers else None
	elif filepath.lower().endswith(".flac"):
		pictures = getattr(audio, "pictures", [])
		image_data = pictures[0].data if pictures else None
	elif filepath.lower().endswith((".m4a", ".mp4")):
		covers = audio.get("covr", [])
		image_data = bytes(covers[0]) if covers else None

	if not image_data:
		return None
	try:
		return Image.open(BytesIO(image_data)).convert("RGB")
	except (OSError, ValueError):
		return None

def clearMetadata(filepath: str) -> None:
	"""Remove user metadata and embedded artwork while preserving audio data."""
	extension = filepath.lower().rsplit(".", 1)[-1]
	if extension == "mp3":
		audio = MP3(filepath, ID3=ID3)
		audio.delete()
	elif extension == "flac":
		audio = FLAC(filepath)
		audio.clear()
		audio.clear_pictures()
		audio.save()
	elif extension in ("m4a", "mp4"):
		audio = MP4(filepath)
		audio.clear()
		audio.save()
	else:
		raise ValueError(f"Unsupported audio format: {filepath}")

def markDownloaded(filepath: str) -> bool:
	try:
		audio = File(filepath, easy=False)
		if audio is None:
			return False

		if filepath.lower().endswith(".mp3"):
			if audio.tags is None:
				audio.add_tags()
			audio.tags.delall("TXXX:" + DOWNLOADED_TAG)
			audio.tags.add(TXXX(
				encoding=3,
				desc=DOWNLOADED_TAG,
				text=MUSICA_CURRENT_VERSION,
			))
			audio.save(v2_version=3)
		elif filepath.lower().endswith(".flac"):
			audio[DOWNLOADED_TAG] = MUSICA_CURRENT_VERSION
			audio.save()
		elif filepath.lower().endswith((".m4a", ".mp4")):
			audio[f"----:com.apple.iTunes:{DOWNLOADED_TAG}"] = [
				MUSICA_CURRENT_VERSION.encode()
			]
			audio.save()
		else:
			return False
		return True
	except Exception as error:
		print(f"Failed to mark {filepath} as downloaded: {error}")
		return False

# Checks if it was processed at all (by any version)
def isProcessed(filepath: str) -> bool:
	try:
		audio = File(filepath, easy=False)

		if audio is None:
			return False

		# MP3: ID3 custom text frame
		if filepath.lower().endswith(".mp3"):
			return any(
				frame.desc == PROCESSED_TAG and any(frame.text)
				for frame in audio.tags.getall("TXXX")
			) if audio.tags else False

		# FLAC: Vorbis comment
		elif filepath.lower().endswith(".flac"):
			return audio.get(PROCESSED_TAG, [""])[0] != ""

		# M4A / MP4: custom freeform atom
		elif filepath.lower().endswith((".m4a", ".mp4")):
			marker = audio.get(f"----:com.apple.iTunes:{PROCESSED_TAG}")
			return marker is not None

	except Exception:
		return False

	return False

def isProcessedBy(filepath: str, version: str = MUSICA_CURRENT_VERSION) -> bool:
	try:
		audio = File(filepath, easy=False)

		if audio is None:
			return False

		# MP3: ID3 custom text frame
		if filepath.lower().endswith(".mp3"):
			return any(
				frame.desc == PROCESSED_TAG and version in frame.text
				for frame in audio.tags.getall("TXXX")
			) if audio.tags else False

		# FLAC: Vorbis comment
		elif filepath.lower().endswith(".flac"):
			return audio.get(PROCESSED_TAG, [""])[0] == version

		# M4A / MP4: custom freeform atom
		elif filepath.lower().endswith((".m4a", ".mp4")):
			marker = audio.get(f"----:com.apple.iTunes:{PROCESSED_TAG}")
			return marker is not None and version.encode() in marker

	except Exception:
		return False

	return False

def markProcessed(filepath: str) -> bool:
	try:
		audio = File(filepath, easy=False)

		if audio is None:
			return False

		# MP3
		if filepath.lower().endswith(".mp3"):
			if audio.tags is None:
				audio.add_tags()

			audio.tags.delall("TXXX:" + PROCESSED_TAG)
			audio.tags.add(
				TXXX(
					encoding=3,
					desc=PROCESSED_TAG,
					text=MUSICA_CURRENT_VERSION
				)
			)
			audio.save(v2_version=3)

		# FLAC
		elif filepath.lower().endswith(".flac"):
			audio[PROCESSED_TAG] = MUSICA_CURRENT_VERSION
			audio.save()

		# M4A / MP4
		elif filepath.lower().endswith((".m4a", ".mp4")):
			audio[f"----:com.apple.iTunes:{PROCESSED_TAG}"] = [MUSICA_CURRENT_VERSION.encode()]
			audio.save()

		else:
			return False

		return True

	except Exception as error:
		print(f"Failed to mark {filepath} as processed: {error}")
		return False

def prepareMetadataQueue(filePaths: list[str]) -> Thread:
	"""
	{
		"filepath": str,
		"results": list[dict],
		"error": str | None
	}
	"""

	def worker():
		for filepath in filePaths:
			try:
				# Use the filename, without its extension, as the query
				query = Path(filepath).stem

				results = searchYoutubeMusic(query)

				metadataQueue.put({
					"filepath": str(filepath),
					"results": results or [],
					"error": None
				})

			except Exception as e:
				metadataQueue.put({
					"filepath": str(filepath),
					"results": [],
					"error": str(e)
				})

	thread = Thread(target=worker, daemon=True)
	thread.start()

	return thread