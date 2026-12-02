# Juno Console

The Juno Console is Group 7's version of the professor's Gigi web app ([gogordon-iu/gigi-app](https://github.com/gogordon-iu/gigi-app), Apache 2.0). It is built for the Juno medication companion demo.

Live site: https://sampreethkabadi.github.io/gigi-juno/ (Chrome or Edge on a computer)

## What changed from the professor's app

| Kept as is | Removed or hidden | Added |
| --- | --- | --- |
| Connect & Console (Bluetooth Web Serial, Wi-Fi WebSocket, logs) | Passcode lock screen and Log Out | **Juno Operator**: start/stop, "child said done/now/later", gestures, scripted lines, face and timing settings |
| Robot Activities | Lesson Planner (needed Azure OpenAI keys) | **Parent View**: today's doses, streak, private alert, confirmation setting, shared log |
| Motor Calibration (unchanged) | Interaction Designer, Manager Panel | **Gesture Test**: shuffled gesture order per tester, correct/incorrect/uncertain, per-gesture % against the 80% target, CSV export |

The new code lives in `src/components/Juno/`. `junoProtocol.ts` documents every message the console sends and expects.

## What works today vs. later

- **Works now:** connecting, calibration, activities, and the gesture buttons. Gestures use the daemon's existing `calib_test_gesture` command. The robot needs the `juno_*` gestures from `src/gigi/expression/gesture_definitions.py` on this branch.
- **Needs the Juno activity and daemon patch (build plan Days 2 and 3):** start routine, "child said…", say a line, caregiver alerts, and the live dose log. Until then, use "Load sample data" on the Parent View to preview it.

## Run locally

```bash
cd juno-app
npm ci
npx vite            # http://localhost:3000/gigi-juno/
```

Web Serial needs `https` or `localhost`. Opening `dist/index.html` straight from disk won't work.

## Deploy

Pushing changes under `juno-app/` to the `juno` or `main` branch runs `.github/workflows/juno-pages.yml`, which tests, builds and publishes the site. One-time setup: Settings → Pages → Source: **GitHub Actions**.
