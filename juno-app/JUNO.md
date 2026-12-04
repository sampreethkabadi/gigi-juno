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

## Live Mic tab

Shows everything the robot's microphone hears, live, so you can tell whether a miss was the mic, the word, or the confidence check.

- **Conversation:** green ✓ lines are words Juno acted on; orange `?` lines were Juno words it wasn't sure enough about (with the confidence scores); grey lines are everything else the mic picked up (a rough free transcript) and Juno's own lines.
- **Robot mic tools:** live level meter, software gain (1× to 24×), "How sure" threshold, hum filter, the USB mic's hardware (ALSA) volume, and **Record 3 s**, which plays back exactly what the recognizer heard. Settings are saved on the robot.
- **Laptop or AirPods mic:** a second ear. Chrome/Edge speech recognition on the laptop (needs internet); Juno words are sent to the robot as `heard_remote` and count like the robot's own mic, including the echo guard. It keeps running on every tab, and the Operator tab has an on/off switch. For AirPods, connect them to the laptop and choose them as the input device.

Live events only flow while the tab is open, so the Bluetooth link stays quiet during the demo. Needs the updated `juno.py` and `common/listener.py` on the robot (see `juno-robot/README.md`, "Quick update").

## What needs what

- **Works with the professor's code as is:** connecting, calibration, activities.
- **Needs Juno installed on the robot** (see `juno-robot/README.md`; Bluetooth-safe): start/stop, gestures, "child said…", say a line, caregiver alerts, photos, the live dose log. Juno's 6 gestures live inside `juno.py`, so they play only while Juno is running. Until then, use "Load sample data" on the Parent View to preview it.

## Run locally

```bash
cd juno-app
npm ci
npx vite            # http://localhost:3000/gigi-juno/
```

Web Serial needs `https` or `localhost`. Opening `dist/index.html` straight from disk won't work.

## Deploy

Pushing changes under `juno-app/` to the `juno` or `main` branch runs `.github/workflows/juno-pages.yml`, which tests, builds and publishes the site. One-time setup: Settings → Pages → Source: **GitHub Actions**.
