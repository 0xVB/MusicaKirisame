
function exposeQueueData() {
    const queueItems = document.querySelectorAll(
        "ytmusic-player-queue-item"
    );

    console.log("[Musica Bridge] Processing", queueItems.length, "items");

    for (const item of queueItems) {
        const songId = item.data?.videoId;

        console.log("[Musica Bridge] Item data:", item.data);
        console.log("[Musica Bridge] Video ID:", songId);

        if (songId) {
            item.dataset.musicaVideoId = songId;
        }
    }
}

// Listen for requests from the isolated world
document.addEventListener(
    "musica:read-queue-data",
    exposeQueueData
);

// Announce that the bridge is ready
document.documentElement.dataset.musicaBridgeReady = "true";

document.dispatchEvent(
    new Event("musica:bridge-ready")
);

console.log("[Musica Bridge] Initialized");
