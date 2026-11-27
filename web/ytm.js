// Fetches all the cards and creates an accompanying download button.
// This can run several times, so it must check if the button already
// exists before creating a new one.
var DEBUG_MODE = true;

function makeCardButton() {
	var songTitles = document.getElementsByClassName("title style-scope ytmusic-responsive-list-item-renderer complex-string")
	for (var i = 0; i < songTitles.length; i++) { try {
		var songTitle = songTitles[i];
		var songLink = songTitle.childNodes[0].href;
		var songId = songLink.split("v=")[1].split("&")[0];
		var songCard = songTitle.parentElement.parentElement.parentElement;
		var actionButtons = songCard.querySelector("#top-level-buttons");
		var downloadButton = actionButtons.querySelector(".musica-dl-button");
		if (downloadButton)
			if (DEBUG_MODE) downloadButton.remove();
		else
			continue;

		// Create a 36x36 download button with the icon
		// Assets/IcoMono/64.png
		var button = document.createElement("button");
		button.className = "musica-dl-button";
		button.style.width = "36px";
		button.style.height = "36px";
		button.style.backgroundImage = "url('Assets/IcoMono/64.png')";
		button.style.backgroundSize = "cover";
		actionButtons.appendChild(button);
	} catch (e) { if (DEBUG_MODE) console.log(e); }
	}
}
makeCardButton();