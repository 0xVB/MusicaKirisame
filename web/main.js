chrome.runtime.onInstalled.addListener(
	async ({ reason }) => {
		if (reason !== "update" && reason !== "install") {
		return;
		}

		const tabs = await chrome.tabs.query({
			url: ["https://open.spotify.com/*"]
		});

		for (const tab of tabs) {
		if (!tab.id) continue;

		try {
			await chrome.scripting.executeScript({
			target: { tabId: tab.id },
			files: ["spotify.js"]
			});
		} catch (error) {
			console.warn(
			`Could not inject into tab ${tab.id}:`,
			error
			);
		}
		}
	}
);