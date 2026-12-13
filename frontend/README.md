# SignalFind UI

Vite + React frontend for the SignalFind email finder.

## Setup

```bash
npm install
cp .env.example .env
npm run dev
```

Set `VITE_API_BASE` in `.env` to your Render API, e.g.:

```env
VITE_API_BASE=https://email-finder-au9a.onrender.com
```

Leave it empty to use the local Vite proxy (`backend` on port 8004).

## Notes

- Hard-refresh after changing `.env` (`Ctrl+Shift+R`)
- First Render request may be slow while the free service wakes up
