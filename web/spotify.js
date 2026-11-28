const downloadImage = chrome.runtime.getURL("assets/48.png");

function getSpotifyTrackCards() {
	const trackCards = document.querySelectorAll('[data-testid="tracklist-row"]');
	return trackCards;
}

function getTrackId(trackCard) {
	var trackLink = trackCard.querySelector('[data-testid="internal-track-link"]');
	if (!trackLink) return "";
	var trackPath = new URL(trackLink.href).pathname.split("/track/")[1];
	return trackPath ? trackPath.split("/")[0] : "";
}

function getTrackName(trackCard) {
	var trackLink = trackCard.querySelector('[data-testid="internal-track-link"]');
	return trackLink ? trackLink.textContent.trim() : "";
}

function getTrackArtists(trackCard) {
	var artistLinks = trackCard.querySelectorAll('a[href^="/artist/"]');
	return Array.from(artistLinks, (artistLink) => artistLink.textContent.trim())
		.filter(Boolean)
		.join(", ");
}

// Manually search for the song on Youtube Music since spot-dl is slow
function manualSearch(trackCard) {
	const trackName = getTrackName(trackCard);
	if (!trackName) {
		const songId = getTrackId(trackCard);
		if (songId) {
			launchMusica(songId);
		} else {
			console.error("Could not read the Spotify track title.");
		}
		return;
	}
	const artists = getTrackArtists(trackCard);
	const query = [artists, trackName].filter(Boolean).join(" - ");
	const iframe = document.createElement("iframe");
	iframe.style.display = "none";
	iframe.src = `Musica://search/youtube/${encodeURIComponent(query)}`;

	document.body.appendChild(iframe);
	setTimeout(() => iframe.remove(), 1000);
}

function launchMusica(songId) {
	const iframe = document.createElement("iframe");
	iframe.style.display = "none";
	iframe.src = `Musica://download/spotify/${songId}`;

	document.body.appendChild(iframe);
	setTimeout(() => iframe.remove(), 1000);
}

function makeDownloadButton(parent, songId, trackCard) {
	var button = document.createElement("button");
	button.className = "musica-dl-button";
	button.style.height = "36px";
	button.style.width = "36px";
	button.style.borderRadius = "8px";
	button.style.border = "0";
	button.style.backgroundColor = "transparent";
	button.style.backgroundImage = `url("${downloadImage}")`;
	button.style.backgroundSize = "75%";
	button.style.backgroundPosition = "center";
	button.style.backgroundRepeat = "no-repeat";
	button.style.cursor = "pointer";
	button.style.transition = "background-color 120ms ease";
	button.dataset.songId = songId;
	button.addEventListener("mouseenter", () => {
		button.style.backgroundColor =
			"color-mix(in srgb, var(--ytmusic-text-primary, #fff) 12%, transparent)";
	});
	button.addEventListener("mouseleave", () => {
		button.style.backgroundColor = "transparent";
	});
	parent.appendChild(button);

	button.addEventListener("click", async () => {
		try {
			manualSearch(trackCard);
		} catch (error) {
			console.error("Error sending download request:", error);
		}
	});
	return button;
}

function addDownloadButtons() {
	var tracks = getSpotifyTrackCards();
	for (var track of tracks) { try {
		var songId = getTrackId(track);
		var parent = track.childNodes[1];
		if (!songId) continue;

		var existingButton = parent.querySelector(".musica-dl-button");
		if (existingButton) continue;
		makeDownloadButton(parent, songId, track);
	} catch (e) {
		console.error("Error adding download button: ", e);
		console.log(track);
	}}
}

// Initial injection
addDownloadButtons();

// Mutation injection
const observer = new MutationObserver(addDownloadButtons);
observer.observe(document.body, { childList: true, subtree: true });