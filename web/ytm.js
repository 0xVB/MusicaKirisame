const downloadImage = chrome.runtime.getURL("assets/48.png");
function getSongId(url) {
	try {
		var parsedUrl = new URL(url, window.location.href);
		var songId = parsedUrl.searchParams.get("v");
		if (songId)
			return songId;
		var podcastId = parsedUrl.pathname.split("/podcast/")[1];
		return podcastId ? podcastId.split("/")[0] : "";
	} catch (error) {
		console.error("Could not read song link:", error);
		return "";
	}
}

function launchMusica(songId) {
	const iframe = document.createElement("iframe");
	iframe.style.display = "none";
	iframe.src = `Musica://download/youtube/${songId}`;

	document.body.appendChild(iframe);
	setTimeout(() => iframe.remove(), 1000);
}

function makeDownloadButton(parent, songId) {
		// Create a 36x36 download button with the icon
		var button = document.createElement("button");
		button.className = "musica-dl-button";
		button.style.width = "36px";
		button.style.height = "36px";
		button.style.padding = "0";
		button.style.border = "0";
		button.style.borderRadius = "50%";
		button.style.backgroundColor = "transparent";
		button.style.backgroundImage = `url("${downloadImage}")`;
		button.style.backgroundSize = "65%";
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
				launchMusica(songId);
			} catch (error) {
				console.error("Error sending download request:", error);
			}
		});
		return button;
}

function makeCardButtons() {
	var songTitles = document.getElementsByClassName("title style-scope ytmusic-responsive-list-item-renderer complex-string")
	for (var i = 0; i < songTitles.length; i++) { try {
		var songTitle = songTitles[i];
		var songLink = songTitle.querySelector("a[href]");
		if (!songLink) continue;
		var songId = getSongId(songLink.href);
		if (!songId) continue;
		var songCard = songTitle.closest("ytmusic-responsive-list-item-renderer");
		if (!songCard) continue;
		var actionButtons = songCard.querySelector("#top-level-buttons");
		if (!actionButtons) continue;
		var downloadButton = actionButtons.querySelector(".musica-dl-button");
		if (downloadButton && downloadButton.dataset.songId === songId) continue;
		if (downloadButton) downloadButton.remove();
		makeDownloadButton(actionButtons, songId);
	} catch (e) {
		var songTitle = songTitles[i];
		console.log("Failed to process song:", songTitle);
		console.log(e);
	}}
}

function makeQueueButtons() {
	if (document.documentElement.dataset.musicaBridgeReady !== "true")
		return;
	document.dispatchEvent(
		new Event("musica:read-queue-data")
	);

	var queueItems = document.querySelectorAll("ytmusic-player-queue-item");
	for (var i = 0; i < queueItems.length; i++) { try {
		var queueItem = queueItems[i];
		document.dispatchEvent(
			new Event("musica:read-queue-data")
		);

		var songId = queueItem.dataset.musicaVideoId;
		if (!songId) {
			var songLink = queueItem.querySelector('a[href*="/watch"], a[href*="/podcast/"]');
			if (songLink) songId = getSongId(songLink.href);
		}
		if (!songId) continue;
		var actionButtons = queueItem.querySelector("#menu");
		if (!actionButtons) {
			var menuRenderer = queueItem.querySelector("ytmusic-menu-renderer");
			actionButtons = menuRenderer ? menuRenderer.parentElement : queueItem;
		}
		var downloadButton = actionButtons.querySelector(".musica-dl-button");
		if (downloadButton && downloadButton.dataset.songId === songId) continue;
		if (downloadButton) downloadButton.remove();
		makeDownloadButton(actionButtons, songId);
	} catch (e) {
		var queueItem = queueItems[i];
		console.log("Failed to process queue item:", queueItem);
		console.log(e);
	}}
}

function makeControlButton() {
	const playerOptions = document.getElementsByClassName("right-controls-buttons style-scope ytmusic-player-bar")[0];
	if (!playerOptions) return;
	var currentLink = window.location.href;
	var songId = getSongId(currentLink);
	var previousButton = playerOptions.querySelector(".musica-dl-button");
	if (previousButton && previousButton.dataset.songId === songId) return;
	if (previousButton) previousButton.remove();
	if (!songId) return;
	makeDownloadButton(playerOptions, songId);
}

// Initial injections
makeCardButtons();
makeControlButton();

document.addEventListener("musica:bridge-ready", makeQueueButtons);
if (document.documentElement.dataset.musicaBridgeReady === "true")
	makeQueueButtons();

var lastControlUrl = window.location.href;
function updateControlButton() {
	var currentUrl = window.location.href;
	if (currentUrl === lastControlUrl) return;
	lastControlUrl = currentUrl;
	makeControlButton();
}

window.addEventListener("yt-navigate-finish", updateControlButton);
window.addEventListener("popstate", updateControlButton);
window.addEventListener("hashchange", updateControlButton);

function nodeMatchesOrContains(node, selector) {
	if (node.nodeType !== Node.ELEMENT_NODE) return false;
	return node.matches(selector) || node.querySelector(selector) !== null;
}

function mutationTouches(record, selector) {
	var target = record.target.nodeType === Node.ELEMENT_NODE
		? record.target
		: record.target.parentElement;
	if (target && target.closest(selector)) return true;
	for (var i = 0; i < record.addedNodes.length; i++) {
		if (nodeMatchesOrContains(record.addedNodes[i], selector)) return true;
	}
	return false;
}

var pageObserver = new MutationObserver((mutations) => {
	var cardsChanged = false;
	var queueChanged = false;
	var controlsChanged = false;
	for (var i = 0; i < mutations.length; i++) {
		var mutation = mutations[i];
		if (!cardsChanged && mutationTouches(mutation, "ytmusic-responsive-list-item-renderer"))
			cardsChanged = true;
		if (!queueChanged && mutationTouches(mutation, "ytmusic-player-queue-item"))
			queueChanged = true;
		if (!controlsChanged && mutationTouches(mutation, ".right-controls-buttons.style-scope.ytmusic-player-bar"))
			controlsChanged = true;
	}
	if (cardsChanged) makeCardButtons();
	if (queueChanged) makeQueueButtons();
	if (controlsChanged) makeControlButton();
	updateControlButton();
});

pageObserver.observe(document.documentElement, {
	childList: true,
	subtree: true,
	attributes: true,
	attributeFilter: ["href"]
});