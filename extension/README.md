# Email Finder Chrome Extension

Manifest V3 popup that calls your Email Finder API (Render or local).

## Load in Chrome

1. Open `chrome://extensions`
2. Enable **Developer mode**
3. Click **Load unpacked** (or the refresh icon if already loaded)
4. Select this folder: `E:\Projects\Email-Finder\extension`

## Setup

Default API:

`https://email-finder-au9a.onrender.com`

Change it under **Settings** in the popup if needed.

If the API uses `API_ACCESS_KEY`, paste the same value in the extension **API key** field.

## Use

1. Open LinkedIn profile (optional) → click the extension
2. Confirm person name + company domain
3. Optional: CEO / HR names
4. **Find contacts**

First Render request can take ~30–60s while the free service wakes up.

## Permissions

- `storage` — save API URL / key
- `activeTab` + `scripting` — prefill from LinkedIn
- Host access to your API + LinkedIn
